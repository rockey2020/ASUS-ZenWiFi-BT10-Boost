/*
	nvram list:
	nvram name				default value	comment
	sh_algo_type			2				1: static anchor link, 2: dynamic anchor link, 0: disable smarthaul
	sh_algo_txop_hi			60
	sh_algo_txop_lo			40
	sh_algo_anchor_band		0				link index(0~2), not band(2/5/6)
	sh_algo_cycle_ms		3000
	sh_algo_min_cnt			0				minimum cycle in a row to change tidmap
	sh_algo_disable_band	N/A				valuse: 2/5/6, froced to set tidmap of specific band as 0x00
	sh_algo_stop			N/A				1: pause algorithm in next cycle and reset tidmap
	sh_algo_tx_sum			20				only allow high retry link be added back when sum of all link's tx and inbss above this value
	sh_algo_obss			N/A				the function of this nvram is replaced by the two nvram below
	sh_algo_obss_6G			3				the obss multiplier of 6G band (on BQ16 pro, this default value is 6)
	sh_algo_obss_5G			3				the obss multiplier of 5G and 2G band
	sh_algo_retry			0				if the retry of 2G link above this threshold, remove it and mark as high retry link
	smarthaul_msglevel		0x01			set to 0xff to enable all smarthaul debug log
 */
#include <stdio.h>
#include <stdlib.h>
#include <ethernet.h>
#include <sys/time.h>
struct sh_mbh;
#include "smarthaul.h"
#include <rc.h>
#include <json.h>
#include <sys/un.h>
#include <sys/socket.h>
#include <errno.h>
#include <pthread.h>
#include <signal.h>

int sh_ipc_send_event(const char *ipc_path, char *data);
int sh_algo_run(void);


#define SH_ROUNDUP(x, y)		((((x) + ((y) - 1)) / (y)) * (y))
#define MAP_MAX_AGENT_COUNT 6u
#define ETHER_ADDR_STR_LEN	18
#define NBBY    8
#define SH_IDX_MASK_LEN	(SH_ROUNDUP(MAP_MAX_AGENT_COUNT, NBBY) / NBBY)
#define SETBIT(a, i)    (((uint8 *)a)[(i) / NBBY] |= 1 << ((i) % NBBY))
#define CLRBIT(a, i)    (((uint8 *)a)[(i) / NBBY] &= ~(1 << ((i) % NBBY)))
#define ISSET(a, i)     (((const uint8 *)a)[(i) / NBBY] & (1 << ((i) % NBBY)))
#define ISCLR(a, i)     ((((const uint8 *)a)[(i) / NBBY] & (1 << ((i) % NBBY))) == 0)

#define SH_STATS_FLAG_CHANIM (1 << 0)
#define SH_STATS_FLAG_SCB (1 << 1)

uint8 sh_idx_bitvec[SH_IDX_MASK_LEN];

sh_repeater_node_t	*active_bh;
smarthaul_t			g_smarthaul;

static int thread_term = 0;

static bool timer_running = FALSE;
static bool sh_stopped = FALSE;
sh_algo_info_t *algo_info;

static struct sh_algo g_algo;

#ifdef BT10
/* BT10 platform functions provided by prebuild/broadcom.o. */
extern int sh_mlo_support(void);
extern int sh_mlo_link_info_collect(uint8 *, uint8 *, uint8 *, struct ether_addr *, int);
extern int sh_get_chanim_stats(uint8 *, uint8 *, uint8 *, uint8 *, uint8 *, uint8 *, uint8);
extern int sh_get_mlo_scb_stats(uint32 *, uint32 *, int *, const struct ether_addr *, uint8);
extern int sh_set_cap_tidmap(int, int, uint8 *, struct ether_addr *);
#include "bt10_mlo_latency.h"
static pthread_mutex_t sh_lock = PTHREAD_MUTEX_INITIALIZER;
static int sh_bt10_apply(sh_mbh_t *bh, uint8 links);
#endif

/* forward function declaration for algo type 1 */
static int sh_ls_prep_1(struct sh_mbh *mbh);
static int sh_ls_expand_score_1(struct sh_mbh *mbh, uint8 link_id);
static int sh_ls_reduce_score_1(struct sh_mbh *mbh, uint8 link_id);

/* forward function declaration for algo type 2 */
static int sh_ls_prep_2(struct sh_mbh *mbh);
static int sh_ls_expand_score_2(struct sh_mbh *mbh, uint8 link_id);
static int sh_ls_reduce_score_2(struct sh_mbh *mbh, uint8 link_id);

const static struct sh_ls_algo g_sh_ls_algo[] = {
	{1, sh_ls_prep_1, sh_ls_expand_score_1, sh_ls_reduce_score_1},
	{2, sh_ls_prep_2, sh_ls_expand_score_2, sh_ls_reduce_score_2},
	{0, NULL, },
};

struct eventHandler
{
    int event_id;
    int (*func)(void *arg, char *data);
};

struct eventHandler SH_CFG_EVENTS[] = {
	{ EID_SH_STA_ADD, sh_sta_add },
    { EID_SH_STA_UPD, sh_sta_upd },
    { EID_SH_STA_DEL, sh_sta_del },
    { 0, NULL }
};

void sh_ipc_socket_thread(smarthaul_t *smarthaul)
{
    pthread_t thread;
    pthread_attr_t attr;

    SMARTHAUL_TRACE("Start ipc socket thread.\n");

    pthread_attr_init(&attr);
    pthread_attr_setdetachstate(&attr, PTHREAD_CREATE_DETACHED);
    pthread_create(&thread, NULL, (void *)&sh_start_ipc_socket, (void*)smarthaul);
    pthread_attr_destroy(&attr);
}

int sh_start_ipc_socket(void* arg)
{

    smarthaul_t *smarthaul = (smarthaul_t *)arg;

    struct sockaddr_un addr;
    int sockfd, newsockfd;

    if ( (sockfd = socket(AF_UNIX, SOCK_STREAM, 0)) == -1) {
	SMARTHAUL_ERROR("ipc create socket error!\n");
        exit(-1);
    }

    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    strncpy(addr.sun_path, SH_IPC_SOCKET_PATH, sizeof(addr.sun_path)-1);

    unlink(SH_IPC_SOCKET_PATH);

    if (bind(sockfd, (struct sockaddr*)&addr, sizeof(addr)) == -1) {
        SMARTHAUL_ERROR("ipc bind socket error!\n");
		exit(-1);
    }

    if (listen(sockfd, SH_IPC_MAX_CONNECTION) == -1) {
        SMARTHAUL_ERROR("ipc listen socket error!\n");
		exit(-1);
    }

    while (!thread_term) {
	    SMARTHAUL_TRACE("smarthaul ipc accept socket...\n");
        if ( (newsockfd = accept(sockfd, NULL, NULL)) == -1) {
		    SMARTHAUL_ERROR("ipc accept socket error!\n");
            continue;
        }

        sh_ipc_receive(smarthaul, newsockfd);
        close(newsockfd);

	}

	return 0;
}

void sh_ipc_receive(void* arg, int sockfd)
{
    smarthaul_t *smarthaul = (smarthaul_t *)arg;

	int length = 0;
	char buf[2048];
	memset(buf, 0, sizeof(buf));
#ifdef BT10
	/* cfgmnt uses a stream. A single event may span more than one read.
	 * Stop at the end of the JSON object without waiting for a close. */
	struct timeval timeout = { .tv_sec = 1 };
	if (setsockopt(sockfd, SOL_SOCKET, SO_RCVTIMEO, &timeout, sizeof(timeout)))
		return;
	struct json_tokener *tok = json_tokener_new();
	if (!tok)
		return;
	json_object *rootObj = NULL;
	while ((size_t)length < sizeof(buf) - 1) {
		ssize_t n = read(sockfd, buf + length, sizeof(buf) - 1 - length);
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			break;
		rootObj = json_tokener_parse_ex(tok, buf + length, n);
		length += n;
		if (json_tokener_get_error(tok) != json_tokener_continue)
			break;
	}
	json_tokener_free(tok);
	if (!rootObj)
		return;
#else
	if ((length = read(sockfd, buf, sizeof(buf) - 1)) <= 0)
	{
		SMARTHAUL_ERROR("ipc read socket error!\n");
		return;
	}

	SMARTHAUL_TRACE("IPC Receive: %s <<< RCV EVENT >>>\n", buf);

	json_object *rootObj = json_tokener_parse(buf);
#endif
	json_object *cfgObj = NULL;
	json_object *eidObj = NULL;
	json_object_object_get_ex(rootObj, "CFG", &cfgObj);
	json_object_object_get_ex(cfgObj, "eid", &eidObj);

	int EID = 0;
	struct eventHandler *handler = NULL;

	if(eidObj) {
		EID = safe_atoi(json_object_get_string(eidObj));
		for(handler = &SH_CFG_EVENTS[0]; handler->event_id > 0; handler++)
		{
			if (handler->event_id == EID)
			break;
		}

		if (!handler->func)
			SMARTHAUL_TRACE("no corresponding function pointer(%d)", EID);
		else
		{
			SMARTHAUL_TRACE("process event (%d)\n", EID);
#ifdef BT10
			pthread_mutex_lock(&sh_lock);
#endif
			if (!handler->func(smarthaul, buf)) {
				SMARTHAUL_ERROR("fail to process event(%d)\n", EID);
			}
#ifdef BT10
			pthread_mutex_unlock(&sh_lock);
#endif
		}
	}

	json_object_put(rootObj);
}

int sh_send_tidmap2re(sh_repeater_node_t *dev_info, sh_tidmap_t *tm)
{
    int i,j;
    char re_mac[18], wlc_unitStr[4], json_data[256];

    json_object *root = json_object_new_object();
    json_object *shObj = json_object_new_object();
    json_object *mapObj = json_object_new_object();

    for(i = 0; i < dev_info->mlo_info.mlo_num_links; i++){
        for(j = 0; j < dev_info->mlo_info.mlo_num_links; j++){
            if(dev_info->mlo_info.mlo_link_info[j].link_id == i){
                snprintf(wlc_unitStr, sizeof(wlc_unitStr), "%d", dev_info->mlo_info.mlo_link_info[j].wlc_unit);
                if(tm->tids[j] == 0xff)
                    json_object_object_add(mapObj, wlc_unitStr, json_object_new_int(256));
                else   
                    json_object_object_add(mapObj, wlc_unitStr, json_object_new_int(192));
            }
        }
        
        snprintf(wlc_unitStr, sizeof(wlc_unitStr), "%d", dev_info->mlo_info.mlo_link_info[i].wlc_unit);
        if(tm->tids[i] == 0xff)
            json_object_object_add(mapObj, wlc_unitStr, json_object_new_int(256));
        else   
            json_object_object_add(mapObj, wlc_unitStr, json_object_new_int(192));
    }
    ether_etoa(dev_info->self_mac.octet,re_mac);

    json_object_object_add(shObj, "eid", json_object_new_int(4));
    json_object_object_add(shObj, "re_mac", json_object_new_string(re_mac));
    json_object_object_add(shObj, "tidmap_info", mapObj);
    json_object_object_add(root, "SMARTHAUL", shObj);    

    memset(json_data, 0, sizeof(json_data));
	snprintf(json_data, sizeof(json_data), "%s", json_object_to_json_string(root));
	json_object_put(root);

    return sh_ipc_send_event(CFGMNT_IPC_SOCKET_PATH, &json_data[0]);
}

int sh_ipc_send_event(const char *ipc_path, char *data)
{
    int fd, length;
	int ret = -1;
	struct sockaddr_un addr_un;

	if ((fd = socket(AF_UNIX, SOCK_STREAM, 0)) < 0) {
		SMARTHAUL_ERROR("ipc socket error!\n");
		goto error;
	}

	memset(&addr_un, 0, sizeof(addr_un));
	addr_un.sun_family = AF_UNIX;
	snprintf(addr_un.sun_path, sizeof(addr_un.sun_path), "%s", ipc_path);
#ifdef BT10
	/* Do not block the timer/IPC mutex indefinitely on a busy cfgmnt. */
	struct timeval timeout = { .tv_sec = 1 };
	if (setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &timeout, sizeof(timeout)))
		goto error;
#endif
	if (connect(fd, (struct sockaddr *)&addr_un, sizeof(addr_un)) < 0) {
		SMARTHAUL_ERROR("ipc connect error\n");
		goto error;
	}

	SMARTHAUL_TRACE("IPC Send: %s  <<< SEND EVENT >>>\n", data);

	length = send(fd, data, strlen(data), MSG_NOSIGNAL);
	if (length < 0 || (size_t)length != strlen(data)) {
                SMARTHAUL_ERROR("[%s:(%d)] ERROR writing:%s.\n", __FUNCTION__, __LINE__, strerror(errno));
                goto error;
        }

	ret = SH_OK;

error:
        close(fd);
        return ret;
}

#ifdef BT10
static int sh_read_mac(json_object *obj, const char *key, struct ether_addr *addr)
{
	json_object *field;
	const char *mac;
	const struct ether_addr zero = {{0}};

	if (!json_object_object_get_ex(obj, key, &field) ||
	    !json_object_is_type(field, json_type_string))
		return 0;
	mac = json_object_get_string(field);
	if (!mac || strlen(mac) != 17)
		return 0;
	for (int i = 0; i < 17; ++i) {
		if (i % 3 == 2 ? mac[i] != ':' : !strchr("0123456789abcdefABCDEF", mac[i]))
			return 0;
	}
	return ether_atoe(mac, addr->octet) &&
	       !(addr->octet[0] & 1) && memcmp(addr, &zero, sizeof(zero));
}

/* Broadcom encodes consecutive link IDs starting at zero. Canonicalize by
 * the CAP BSSID, not the order of cfgmnt's JSON keys or the RE radio unit.
 * A peer may omit a trailing radio, but gaps cannot be encoded safely. */
static int sh_order_links(const sh_mlo_info_t *ap, sh_mlo_info_t *peer)
{
	sh_mlo_info_t ordered = {0};
	unsigned i, j;
	if (!peer->mlo_num_links || peer->mlo_num_links > ap->mlo_num_links)
		return 0;
	ordered.self_mld_addr = peer->self_mld_addr;
	ordered.mlo_num_links = peer->mlo_num_links;
	for (i = 0; i < peer->mlo_num_links; ++i) {
		const sh_mlo_link_info_t *local = &ap->mlo_link_info[i];
		for (j = 0; j < peer->mlo_num_links; ++j)
			if (!memcmp(&local->pap_bssid, &peer->mlo_link_info[j].pap_bssid, sizeof(local->pap_bssid)))
				break;
		if (j == peer->mlo_num_links || local->link_id != i ||
		    local->wlc_unit >= MAX_MLO_LINKS ||
		    (local->bandidx != 6 && local->bandidx != 5 && local->bandidx != 2))
			return 0;
		for (unsigned k = 0; k < i; ++k)
			if (ap->mlo_link_info[k].wlc_unit == local->wlc_unit ||
			    ordered.mlo_link_info[k].wlc_unit == peer->mlo_link_info[j].wlc_unit)
				return 0;
		ordered.mlo_link_info[i] = peer->mlo_link_info[j];
		ordered.mlo_link_info[i].link_id = i;
	}
	*peer = ordered;
	return 1;
}
#endif

int sh_sta_add(void *arg, char *data)
{
#ifdef BT10
	/* cfgmnt replays ADD events after reconnect. */
	return sh_sta_upd(arg, data);
#else
    smarthaul_t *smarthaul = (smarthaul_t *)arg;
    sh_dev_info_t *new_dev;
    new_dev = calloc(1, sizeof(sh_dev_info_t));

    if (!new_dev || !sh_process_ipc_data(new_dev, data)) {
        free(new_dev);
        return 0;
    }
	sh_add_dev2list(smarthaul, new_dev);

    free(new_dev);
    return 1;
#endif
}

static void sh_unlink_repeater(smarthaul_t *smarthaul, sh_repeater_node_t *node,
                               sh_repeater_node_t *previous)
{
    sh_root_info_t *root = (sh_root_info_t *)smarthaul->dev_info;
    if (previous)
        previous->next = node->next;
    else
        root->rpt_list = node->next;
    root->num_repeaters--;
    CLRBIT(sh_idx_bitvec, node->sh_idx);
    dump_sh(smarthaul);
    sh_deactivate_bh(smarthaul, node);
    free(node);
}

int sh_sta_upd(void *arg, char *data)
{ 
    smarthaul_t *smarthaul = (smarthaul_t *)arg;
    sh_repeater_node_t *curr;
    sh_root_info_t* root_info = (sh_root_info_t *)smarthaul->dev_info;
#ifdef BT10
    sh_dev_info_t dev = {0};
    if (!sh_process_ipc_data(&dev, data))
        return 0;
    /* A valid empty inventory revokes the old topology, but a delayed
     * withdrawal from a previous MLD must not evict its replacement. */
    if (!dev.mlo_info.mlo_num_links) {
        for (curr = root_info->rpt_list; curr; curr = curr->next)
            if (!memcmp(&curr->self_mac, &dev.self_mac, sizeof(dev.self_mac)) &&
                !memcmp(&curr->mlo_info.self_mld_addr, &dev.mlo_info.self_mld_addr,
                        sizeof(dev.mlo_info.self_mld_addr)))
                return sh_sta_del(arg, data);
        return 0;
    }
    int mapped = sh_order_links(&root_info->local_dev.mlo_info, &dev.mlo_info);
    sh_repeater_node_t *previous = NULL;
    for (curr = root_info->rpt_list; curr; previous = curr, curr = curr->next) {
        if (memcmp(&curr->self_mac, &dev.self_mac, sizeof(dev.self_mac)))
            continue;
        if (mapped && !memcmp(&curr->mlo_info, &dev.mlo_info, sizeof(dev.mlo_info)))
            return 1;
        /* A real topology change invalidates both algorithm snapshots.
         * Retire the old one even if a new mapping is not yet usable. */
        sh_unlink_repeater(smarthaul, curr, previous);
        break;
    }
    if (!mapped)
        return 0;
    sh_add_dev2list(smarthaul, &dev);
    return root_info->rpt_list && !memcmp(&root_info->rpt_list->self_mac, &dev.self_mac, sizeof(dev.self_mac));
#else
    sh_dev_info_t *new_dev;
    new_dev = calloc(1, sizeof(sh_dev_info_t));
    char new_mac[18], list_mac[18];
    if (!new_dev || !sh_process_ipc_data(new_dev, data)) {
        free(new_dev);
        return 0;
    }

    ether_etoa(new_dev->self_mac.octet, new_mac);
    curr = root_info->rpt_list;
    while(curr){
        ether_etoa(curr->self_mac.octet, list_mac);
        if(!strcmp(new_mac, list_mac)){
            SMARTHAUL_TRACE("Update mlo info of %s\n", new_mac);
            if(!memcmp(&curr->mlo_info, &new_dev->mlo_info, sizeof(sh_mlo_info_t))){
                SMARTHAUL_TRACE("No info of %s need to update\n", new_mac);
                free(new_dev);
                return 1;
            }
            if (curr == active_bh){
                sh_deactivate_bh(smarthaul, curr);
                memcpy(&curr->mlo_info, &new_dev->mlo_info, sizeof(sh_mlo_info_t));
                sh_activate_bh(smarthaul, curr, &root_info->local_dev);
            }
            else    
                memcpy(&curr->mlo_info, &new_dev->mlo_info, sizeof(sh_mlo_info_t));

            free(new_dev);
            return 1;
        }
        else{
            curr = curr->next;
        }    
    }

    SMARTHAUL_TRACE("No match node in rpt list, adding dev to list instead of updating\n");
    sh_add_dev2list(smarthaul, new_dev);

    free(new_dev);
    return 1;
#endif
}

int sh_sta_del(void *arg, char *data)
{
    smarthaul_t *smarthaul = (smarthaul_t *)arg;
    sh_root_info_t* root_info = (sh_root_info_t *)smarthaul->dev_info;
    sh_repeater_node_t *curr, *pre = NULL;
    char del_mac[18], list_mac[18];

    json_object *rootObj = json_tokener_parse(data);
    json_object *cfgObj = NULL;
#ifdef BT10
    struct ether_addr address, mld;
    json_object *device, *field;
    int has_device, has_mld;
#else
    json_object *re_macObj = NULL;
#endif

    if(rootObj == NULL){
        SMARTHAUL_ERROR("fail to parsing json");
        return 0;
    }

    json_object_object_get_ex(rootObj, "CFG", &cfgObj);
#ifdef BT10
    if (!sh_read_mac(cfgObj, "re_mac", &address)) {
        json_object_put(rootObj);
        return 0;
    }
    /* Older cfgmnt sends only re_mac. If supplied, the MLD must still
     * belong to this association, even if the repeater MAC is reused. */
    has_device = json_object_object_get_ex(cfgObj, "device_info", &device);
    if (has_device && !json_object_is_type(device, json_type_object)) {
        json_object_put(rootObj);
        return 0;
    }
    has_mld = has_device && json_object_object_get_ex(device, "mld_mac", &field);
    if (has_mld && !sh_read_mac(device, "mld_mac", &mld)) {
        json_object_put(rootObj);
        return 0;
    }
    ether_etoa(address.octet, del_mac);
#else
    json_object_object_get_ex(cfgObj, "re_mac", &re_macObj);
    snprintf(del_mac, sizeof(del_mac), "%s", json_object_get_string(re_macObj));
#endif
    json_object_put(rootObj);

    curr = root_info->rpt_list;
    while(curr){
        ether_etoa(curr->self_mac.octet, list_mac);
        if(!strcmp(del_mac, list_mac)){
#ifdef BT10
            if (has_mld && memcmp(&curr->mlo_info.self_mld_addr, &mld, sizeof(mld)))
                return 0;
#endif
            SMARTHAUL_TRACE("Delete all info of %s\n", del_mac);
            sh_unlink_repeater(smarthaul, curr, pre);
            return 1;
        }
        else{
            pre = curr;
            curr = curr->next;
        }    
    }
    SMARTHAUL_TRACE("%s not found. No RE be deleted\n", del_mac);
    return 0;
}

int sh_process_ipc_data(sh_dev_info_t *new_dev, char *data)
{
#ifdef BT10
	json_object *root = json_tokener_parse(data), *cfg, *dev, *links;
	sh_mlo_info_t *peer = &new_dev->mlo_info;
	unsigned count = 0;
	int result = 0;

	if (!root || !json_object_object_get_ex(root, "CFG", &cfg) ||
	    !sh_read_mac(cfg, "re_mac", &new_dev->self_mac) ||
	    !json_object_object_get_ex(cfg, "device_info", &dev) ||
	    !sh_read_mac(dev, "mld_mac", &peer->self_mld_addr) ||
	    !json_object_object_get_ex(dev, "mlo_link_info", &links) ||
	    !json_object_is_type(links, json_type_object))
		goto done;
	json_object_object_foreach(links, key, value) {
		if (count >= MAX_MLO_LINKS || !key[0] || key[1] ||
		    key[0] < '0' || key[0] >= '0' + MAX_MLO_LINKS)
			goto done;
		sh_mlo_link_info_t *link = &peer->mlo_link_info[count++];
		if (!sh_read_mac(value, "pap_bssid", &link->pap_bssid))
			goto done;
		link->wlc_unit = key[0] - '0';
	}
	peer->mlo_num_links = count;
	result = 1; /* Distinguish a valid empty object from a malformed report. */
done:
	json_object_put(root);
	return result;
#else
    int cnt = 0;
    char cap_bssid[18], mld_mac[18], re_mac[18]/*, wlc_unitStr[2]*/;

    json_object *rootObj = json_tokener_parse(data);
	json_object *cfgObj = NULL;
    json_object *re_macObj = NULL;
    json_object *dev_infoObj = NULL;
    json_object *mld_macObj = NULL;
    json_object *map_unitObj = NULL;
    json_object *mlo_link_infoObj = NULL;
    //json_object *wlc_unitObj = NULL;
    json_object *pap_bssidObj = NULL;

    if(rootObj == NULL){
        SMARTHAUL_ERROR("fail to parsing json");
        return 0;
    }

    json_object_object_get_ex(rootObj, "CFG", &cfgObj);
    json_object_object_get_ex(cfgObj, "re_mac", &re_macObj);
    json_object_object_get_ex(cfgObj, "device_info", &dev_infoObj);
    json_object_object_get_ex(dev_infoObj, "mld_mac", &mld_macObj);
    json_object_object_get_ex(dev_infoObj, "map_unit", &map_unitObj);
    json_object_object_get_ex(dev_infoObj, "mlo_link_info", &mlo_link_infoObj);

    snprintf(re_mac, sizeof(re_mac), json_object_get_string(re_macObj));
    ether_atoe(re_mac, new_dev->self_mac.octet);
    snprintf(mld_mac, sizeof(mld_mac), json_object_get_string(mld_macObj));
    ether_atoe(mld_mac, new_dev->mlo_info.self_mld_addr.octet);
    //char *map_wlc_unit = json_object_get_string(json_object_object_get(root, "map_unit"));
    //idk where it should be for now

    json_object_object_foreach(mlo_link_infoObj, key, value){
        if (cnt >= MAX_MLO_LINKS) {
            json_object_put(rootObj);
            return 0;
        }
        json_object_object_get_ex(value, "pap_bssid", &pap_bssidObj);
        SMARTHAUL_TRACE("pap :%s\n", json_object_to_json_string(pap_bssidObj));
        snprintf(cap_bssid, sizeof(cap_bssid), json_object_get_string(pap_bssidObj));
        ether_atoe(cap_bssid, new_dev->mlo_info.mlo_link_info[cnt].pap_bssid.octet);
        new_dev->mlo_info.mlo_link_info[cnt].wlc_unit = safe_atoi(key);
        new_dev->mlo_info.mlo_link_info[cnt].link_id = cnt; 
        cnt++;    
    }

    json_object_put(rootObj);
    new_dev->mlo_info.mlo_num_links = cnt;

    return cnt;
#endif
}

void sh_add_dev2list(smarthaul_t *smarthaul, sh_dev_info_t *new_dev)
{
	sh_root_info_t* root_info = (sh_root_info_t *)smarthaul->dev_info;
	sh_repeater_node_t *new_node;
	int i;

	SMARTHAUL_TRACE("New added device info\n");
	dump_sh_dev_info(new_dev);

	new_node = calloc(1, sizeof(sh_repeater_node_t));
	if (!new_node)
		return;
	memcpy(&new_node->mlo_info, &new_dev->mlo_info, sizeof(sh_mlo_info_t));
	new_node->self_mac = new_dev->self_mac;
#ifndef BT10
	int j;
	for(i = 0; i < root_info->local_dev.mlo_info.mlo_num_links; i++){
		for(j = 0; j < root_info->local_dev.mlo_info.mlo_num_links; j++){
			if(!eacmp(&root_info->local_dev.mlo_info.mlo_link_info[i].pap_bssid, &new_dev->mlo_info.mlo_link_info[j].pap_bssid)){
				memcpy(&new_node->mlo_info.mlo_link_info[i], &new_dev->mlo_info.mlo_link_info[j], sizeof(sh_mlo_link_info_t));
				new_node->mlo_info.mlo_link_info[i].link_id = i;
				continue;
			}
		}
	}
#endif
	for (i = 0; i < MAP_MAX_AGENT_COUNT; i++) {
		if (ISCLR(sh_idx_bitvec, i)) {
			new_node->sh_idx = i;
			SETBIT(sh_idx_bitvec, i);
			break;
		}
	}
	if (i >= MAP_MAX_AGENT_COUNT) {
		free(new_node);
		return;
	}

	if (root_info->rpt_list == NULL) {
        root_info->rpt_list = new_node;
    } else {
        new_node->next = root_info->rpt_list;
        root_info->rpt_list = new_node;
    }
    root_info->num_repeaters++;

    SMARTHAUL_TRACE("Dumping smarthaul info\n");
    dump_sh(smarthaul);

	// if (active_bh == NULL) {
		/* No active link. Record this one for optimization */
		SMARTHAUL_TRACE("Activate SH bSta with MLD: " MACF "\n",
            ETHER_TO_MACF(new_node->mlo_info.self_mld_addr));
		if (sh_activate_bh(smarthaul, new_node, &root_info->local_dev) != SH_OK) {
			root_info->rpt_list = new_node->next;
			root_info->num_repeaters--;
			CLRBIT(sh_idx_bitvec, new_node->sh_idx);
			free(new_node);
		}
	// } else {
		/* If new repeater is user preferred for SH link optimzation,
		*  evict current active one and add new one.
		*/
		/*if (!eacmp(&new_node->mlo_info.self_mld_addr, &sh_usr_cfg_mld)) {
			SMARTHAUL_TRACE("Deactive SH bSta with MLD: " MACF "\n",
				ETHER_TO_MACF(active_bh->mlo_info.self_mld_addr));
			sh_deactivate_bh(smarthaul, active_bh);

			SMARTHAUL_TRACE("Activate SH bSta with MLD: " MACF "\n",
				ETHER_TO_MACF(new_node->mlo_info.self_mld_addr));
			sh_activate_bh(smarthaul, new_node, &root_info->local_dev);
		}*/
	// }
}

int sh_activate_bh(smarthaul_t *smarthaul, sh_repeater_node_t *new_dev,
	sh_dev_info_t *local_dev)
{
	int ret = SH_OK;

	if (!sh_stopped) {
		//ASSERT(!timer_running);
		SMARTHAUL_SYSLOG("Add bSta: " MACF ", smart haul index : %d\n",
			ETHER_TO_MACF(new_dev->self_mac), new_dev->sh_idx);

#ifdef BT10
		/* Arm before sh_add_bh can change the three-link OEM default. */
		if (sh_add_timer((int)algo_info->cycle_ms) != SH_OK)
			return SH_ERROR;
		ret = sh_add_bh(new_dev->sh_idx, &local_dev->mlo_info, &new_dev->mlo_info);
		if (ret != SH_OK)
			sh_remove_timer();
#else
		ret = sh_add_bh(new_dev->sh_idx, &local_dev->mlo_info, &new_dev->mlo_info);
		if (ret != SH_OK)
			return ret;

		ret = sh_add_timer((int)algo_info->cycle_ms);

		if (ret != SH_OK) {
			sh_del_bh(new_dev->sh_idx);
			SMARTHAUL_ERROR("Can't set timer. SH feature is not working\n");
			ret = SH_ERROR;
		} else {
			// active_bh = new_dev;
			ret = SH_OK;
		}
#endif
	} else {  /* for stoping smarthual */
		// active_bh = new_dev;
		timer_running = FALSE;
		ret = SH_OK;
	}
	return ret;
}

void sh_deactivate_bh(smarthaul_t *smarthaul, sh_repeater_node_t *rpt_node)
{
	/* IMPORTNANT: set active bh to NULL before remove timer */
	int ret = SH_OK;
	// ASSERT(rpt_node == active_bh);
	if (!sh_stopped) {
		SMARTHAUL_SYSLOG("Del bSta: " MACF " smart haul index : %d\n",
			ETHER_TO_MACF(rpt_node->self_mac), rpt_node->sh_idx);
		sh_del_bh(rpt_node->sh_idx);
		active_bh = NULL; /* Reset active repeater */
		ret = sh_remove_timer();
		if (ret == SH_OK)
			timer_running = FALSE;
	}
}

static int sh_mbh_add_link(struct sh_mbh *mbh, int link_id, const sh_mlo_link_info_t *li)
{
	struct sh_link *sl = &mbh->link[link_id];

	//ASSERT(link_id < MAX_MLO_LINKS);
	if (sl->valid)
		return SH_ERROR;

	sl->link_id = link_id;
	sl->wlc_unit = li->wlc_unit;
	//sl->chspec = li->chspec;
	sl->band_ix = li->bandidx;
	sl->mbh = mbh;

	mbh->cfg_linkset |= (1 << link_id);
	mbh->link_cnt++;

	sl->valid = TRUE;
	SMARTHAUL_TRACE("mbh %d add link %u, wl %u, band_ix%u\n", mbh->ix, link_id,
			sl->wlc_unit, sl->band_ix);
	return SH_OK;
}

static int sh_bh_add_links(struct sh_mbh *mbh)
{
	const sh_mlo_info_t *mi = mbh->mlo_info;
	const sh_mlo_link_info_t *li;
	int i, err = SH_OK;

	//ASSERT(mi->mlo_num_links < MAX_MLO_LINKS);
	for (i = 0; i < mi->mlo_num_links; i++) {
		li = &mi->mlo_link_info[i];
		err = sh_mbh_add_link(mbh, i, li);
		if (err) {
			SMARTHAUL_ERROR("mbh %d failed to add link %u, err %d\n",
					mbh->ix, i, err);
			return err;
		}

	}

	mbh->cur_linkset = mbh->cfg_linkset;
	mbh->can_linkset = mbh->cfg_linkset;
	SMARTHAUL_INFO("mbh %d added %d links, linkset %x\n", mbh->ix,
			mbh->link_cnt, mbh->cfg_linkset);
	return SH_OK;
}

int sh_add_bh(uint32 sh_idx, const sh_mlo_info_t *bap, const sh_mlo_info_t *bsta)
{
	struct sh_algo *algo = &g_algo;
	struct sh_mbh *ap_bh =  NULL, *sta_bh = NULL;
	int err = SH_OK;

	SMARTHAUL_TRACE("sh_idx %d, bap %p, bsta %p\n", sh_idx, bap, bsta);

	/* sanity check, no duplicate sh bh is allowed */
	if (sh_algo_find_mbh_by_ix(sh_idx)) {
		SMARTHAUL_ERROR("duplicate sh_idx %d\n", sh_idx);
		return SH_ERROR;
	}

	//ASSERT(bap);
	ap_bh = calloc(1, sizeof(*ap_bh));
	if (!ap_bh)
		return SH_NOMEM;

	if (bsta) {
		sta_bh = calloc(1, sizeof(*sta_bh));
		if (!sta_bh) {
			free(ap_bh);
			return SH_NOMEM;
		}
	}

	ap_bh->algo = algo;
	ap_bh->ix = sh_idx;
	ap_bh->mlo_info = bap;
	ap_bh->is_bap = TRUE;
	ap_bh->exp_cnt = 0;
	ap_bh->red_cnt = 0;
	err = sh_bh_add_links(ap_bh);
	if (err)
		goto exit;

	if (sta_bh) {
		sta_bh->algo = algo;
		sta_bh->ix = sh_idx;
		sta_bh->mlo_info = bsta;
		sta_bh->is_bap = FALSE;
		err = sh_bh_add_links(sta_bh);
		if (err)
			goto exit;
	}
	ap_bh->bsta = sta_bh;
#ifdef BT10
	if (sta_bh && sta_bh->link_cnt < ap_bh->link_cnt) {
		/* Only the common prefix can be sent in the driver's TID map. */
		ap_bh->link_cnt = sta_bh->link_cnt;
		ap_bh->cfg_linkset = ap_bh->cur_linkset = ap_bh->can_linkset = sta_bh->cfg_linkset;
		for (int i = ap_bh->link_cnt; i < MAX_MLO_LINKS; ++i)
			ap_bh->link[i].valid = FALSE;
	}
#endif

	/* anchar initialization */
	if (algo->info.anchor_band)
		sh_mbh_fix_anchor_band(ap_bh, algo->info.anchor_band);

	/* set up the bap lists */
	ap_bh->next = algo->mbh;
	algo->mbh = ap_bh;
	algo->mbh_cnt++;
	SMARTHAUL_TRACE("mbh_cnt %d\n", algo->mbh_cnt);
	if (algo->mbh->link[2].valid && algo->mbh->link[2].band_ix == 2) { //if bh has 2G band, remove it as default
#ifdef BT10
		/* A new RE may arrive after the one-shot disable/reset. Do not
		 * restrict its 2.4 GHz link while the vendor algorithm is off
		 * or the operator has explicitly pinned that link as anchor. */
		if (ap_bh->anchor_link != 2 && nvram_get_int("smarthaul_enable") == 1 &&
		    !nvram_get_int("sh_algo_stop"))
			sh_bt10_apply(ap_bh, ap_bh->cur_linkset & ~(1 << 2));
#else
		sh_tidmap_t tm;
		algo->mbh->cur_linkset &= ~(1 << 2);
		SMARTHAUL_TRACE("mbh %d has 2G link, set linkset to %x\n", algo->mbh->ix, algo->mbh->cur_linkset);
		sh_mbh_get_tidmap(algo->mbh, algo->mbh->cur_linkset, &tm);
		sh_tidmap_set(&tm);
#endif
	}
	return SH_OK;

exit:
	if (ap_bh) {
		//ASSERT(!ap_bh->bsta);	/* no dbl free */
		sh_mbh_free(ap_bh);
	}

	if (sta_bh)
		sh_mbh_free(sta_bh);

	SMARTHAUL_ERROR("failed to add bh %d, err %d\n", sh_idx, err);
	return err;
}

static void sh_mbh_del_link(struct sh_mbh *mbh, int link_id)
{
	struct sh_link *sl = &mbh->link[link_id];
	//ASSERT(link_id < MAX_MLO_LINKS);
	mbh->cfg_linkset &= ~(1 << link_id);
	mbh->link_cnt--;
	sl->valid = FALSE;
	SMARTHAUL_TRACE("mbh %d del link %d\n", mbh->ix, link_id);
}

int sh_del_bh(uint32 sh_idx)
{
	struct sh_algo *algo = &g_algo;
	struct sh_mbh **link = &algo->mbh, *mbh;

	/* Preserve candidate order, which breaks ties in sh_algo_run. */
	while (*link && (*link)->ix != sh_idx)
		link = &(*link)->next;
	if (!*link)
		return SH_ERROR;
	mbh = *link;
	*link = mbh->next;
	mbh->next = NULL;

	for (int i = 0; i < MAX_MLO_LINKS; i++) {
		if (mbh->link[i].valid)
			sh_mbh_del_link(mbh, i);
	}
	sh_mbh_free(mbh);
	algo->mbh_cnt--;
#ifdef BT10
	/* Invalidate the aggregate without discarding other peers' cooldowns. */
	if (!algo->mbh_cnt)
		bt10_mlo_clear();
	else {
		if (sh_idx < MAP_MAX_AGENT_COUNT)
			memset(&bt10_history[sh_idx], 0, sizeof(bt10_history[sh_idx]));
		unlink(BT10_MLO_STATUS);
	}
#endif
	return SH_OK;
}

void sh_mbh_free(struct sh_mbh *mbh)
{
	char mld_str[ETHER_ADDR_STR_LEN];
	ether_etoa((uint8 *)&mbh->mlo_info->self_mld_addr, mld_str);
	SMARTHAUL_INFO("%p, ix=%d, mld=%s\n", mbh, mbh->ix, mld_str);

	if (mbh->bsta) {
		sh_mbh_free(mbh->bsta);
		mbh->bsta = NULL;
	}

	free(mbh);
}

static void sh_mbh_fix_anchor_band(struct sh_mbh *mbh, uint8 band)
{
	mbh->anchor_link = band;
}

static struct sh_mbh *sh_algo_find_mbh_by_ix(int mbh_ix)
{
	struct sh_algo *algo = &g_algo;
	struct sh_mbh *mbh = algo->mbh;

	while (mbh) {
		if (mbh->ix == mbh_ix)
			return mbh;
		mbh = mbh->next;
	}

	return NULL;
}

int sh_mbh_chanim_stats_upd(uint32 sh_idx)
{
	struct sh_mbh *mbh;
	int i, ret = SH_OK;
	uint8 txop, obss, inbss, tx;
	uint8 nocat, nopkt;

	mbh = sh_algo_find_mbh_by_ix(sh_idx);
	if (!mbh) {
		SMARTHAUL_ERROR("no bh for ix %d\n", sh_idx);
		return SH_ERROR;
	}

	for (i = 0; i < mbh->link_cnt; i++){
		mbh->link[i].stats.flags &= ~SH_STATS_FLAG_CHANIM;
		/* sysdeps */
#if defined (RTCONFIG_HND_ROUTER_BE_4916)
		ret = sh_get_chanim_stats(&txop, &obss, &inbss, &tx, &nocat, &nopkt, mbh->link[i].wlc_unit);
#else
		ret = sh_get_chanim_stats(&txop, &obss, &inbss, &tx, mbh->link[i].wlc_unit);
		nocat = 0;
		nopkt = 0;
#endif
		if (ret == SH_OK){
			mbh->link[i].stats.flags |= SH_STATS_FLAG_CHANIM;
			mbh->link[i].stats.txop = txop;
			mbh->link[i].stats.obss = obss;
			mbh->link[i].stats.inbss = inbss;
			mbh->link[i].stats.tx = tx;
			mbh->link[i].stats.nocat = nocat;
			mbh->link[i].stats.nopkt = nopkt;
			SMARTHAUL_INFO("mbh %d link%d wl%d %dG, txop %d, obss %d, tx%d, inbss %d, nocat %d, nopkt %d\n",
							sh_idx, i, mbh->link[i].wlc_unit, mbh->link[i].band_ix,
							mbh->link[i].stats.txop, mbh->link[i].stats.obss, mbh->link[i].stats.tx,
							mbh->link[i].stats.inbss, mbh->link[i].stats.nocat, mbh->link[i].stats.nopkt);
		}
	}
	return ret;
}

static void sh_dbg_dump_chanim(struct sh_mbh *mbh)
{
	struct sh_link *sl;
	int i;
	for (i = 0; i < mbh->link_cnt; i++) {
		sl = &mbh->link[i];
		SMARTHAUL_DBGLOG("mbh %d link%d wl%d %dG, txop %d, obss %d, tx%d, inbss %d, nocat %d, nopkt %d, retries %.1f%%\n",
			sl->mbh->ix, sl->link_id, sl->wlc_unit, sl->band_ix,
			sl->stats.txop, sl->stats.obss, sl->stats.tx, sl->stats.inbss, sl->stats.nocat, sl->stats.nopkt, sl->stats.retries);
	}
}

int sh_mbh_bs_data_upd(uint32 sh_idx)
{
#ifdef BT10
	struct sh_mbh *mbh = sh_algo_find_mbh_by_ix(sh_idx);
	if (!mbh)
		return SH_ERROR;
	bt10_mlo_sample(mbh);
#endif
	return SH_OK;
}

int sh_mbh_scb_upd(uint32 sh_idx)
{
	struct sh_mbh *mbh;
	struct sh_link *sl;
	int i;
	uint32 ntx[MAX_MLO_LINKS] = {0};
	uint32 nrx[MAX_MLO_LINKS] = {0};
	int rssi[MAX_MLO_LINKS] = {0};
	mbh = sh_algo_find_mbh_by_ix(sh_idx);
	if (!mbh) {
		SMARTHAUL_ERROR("no bh for ix %d\n", sh_idx);
		return SH_ERROR;
	}
#if defined (RTCONFIG_HND_ROUTER_BE_4916)
	if (!mbh->bsta || sh_get_mlo_scb_stats(ntx, nrx, rssi,
	                   &mbh->bsta->mlo_info->self_mld_addr, mbh->link[0].wlc_unit) != SH_OK)
		return SH_ERROR;
	for (i = 0; i < mbh->link_cnt; i++) {
		sl = &mbh->link[i];

		sl->stats.last_ntx = sl->stats.ntx;
		sl->stats.last_nrx = sl->stats.nrx;

		sl->stats.ntx = ntx[i];
		sl->stats.nrx = nrx[i];
		sl->stats.rssi = rssi[i];

		SMARTHAUL_INFO("mbh %d link%d wl%d %dG, ntx: %d, nrx: %d, rssi: %d\n",
						sh_idx, i, mbh->link[i].wlc_unit, mbh->link[i].band_ix, sl->stats.ntx, sl->stats.nrx, sl->stats.rssi);
		sl->stats.flags |= SH_STATS_FLAG_SCB;
	}
	return SH_OK;
#else
	/* collect throughput */
	return SH_OK;
#endif
}

static void sh_collect_stats(void)
{
	/* TBD: add a for loop to collect all mbh stats, such like mbh->next */
	struct sh_algo *algo = &g_algo;
	struct sh_mbh *mbh = algo->mbh;
	while (mbh) {
		/* chanim_stat collcting */
		/* txop obss inbss tx nocat nopkt*/
		sh_mbh_chanim_stats_upd(mbh->ix);

		/* bs_data collecting */
		/* retry */
#if defined (RTCONFIG_HND_ROUTER_BE_4916) && !defined(BT10)
		sh_mbh_bs_data_upd(mbh->ix);
#endif
		/* mlo_scb data collecting */
		/* ntx nrx last_ntx last_nrx*/
		sh_mbh_scb_upd(mbh->ix);
#ifdef BT10
		mbh->incomplete = FALSE;
		for (int i = 0; i < mbh->link_cnt; ++i) {
			const sh_link_stats_t *st = &mbh->link[i].stats;
			const unsigned required = SH_STATS_FLAG_CHANIM | SH_STATS_FLAG_SCB;
			if ((st->flags & required) != required || st->txop > 100 || st->obss > 100 ||
			    st->ntx < st->last_ntx || st->nrx < st->last_nrx)
				mbh->incomplete = TRUE;
		}
		/* Collect the optional sample only after the OEM station and
		 * radio counters for this tick have been validated. */
		sh_mbh_bs_data_upd(mbh->ix);
#endif
		mbh = mbh->next;
	}
	sh_algo_run();
}

/* Pass zero only to disarm the timer. */
static int sh_program_timer(int cycle_ms)
{
	struct itimerval timer = {0};

	timer.it_interval.tv_sec = cycle_ms / 1000;
#ifdef BT10
	timer.it_interval.tv_usec = (cycle_ms % 1000) * 1000;
#endif
	timer.it_value = timer.it_interval;
#ifdef BT10
	if (setitimer(ITIMER_REAL, &timer, NULL) < 0) {
		SMARTHAUL_ERROR("Cannot set stats timer to %d ms\n", cycle_ms);
		return SH_ERROR;
	}
#else
	setitimer(ITIMER_REAL, &timer, NULL);
#endif
	return SH_OK;
}

int sh_add_timer(int cycle_ms)
{
	struct sh_algo *algo = &g_algo;
	struct sh_mbh *mbh = algo->mbh;
#ifdef BT10
	/* A failed disarm can leave the old timer running after the last
	 * peer left. Reprogram it before accepting the first new peer. */
	if (!timer_running || !mbh) {
#else
	if (!timer_running) {
#endif
#ifdef BT10
		/* uptime() distinguishes only whole seconds. Avoid polling the
		 * driver more often than we can use the counter deltas. */
		if (cycle_ms < 1000)
			cycle_ms = 1000;
#endif
		SMARTHAUL_TRACE("Start stats collection timer at %d ms\n", cycle_ms);
		if (sh_program_timer(cycle_ms) != SH_OK)
			return SH_ERROR;
		timer_running = TRUE;
		return SH_OK;
	}
	else if (mbh) {
		SMARTHAUL_TRACE("Already have active backhaul and timer is running\n");
		return SH_OK;
	}
	else {
		SMARTHAUL_ERROR("No active backhaul but timer is running!\n");
		return SH_ERROR;
	}
}

int sh_remove_timer(void)
{
	struct sh_algo *algo = &g_algo;
	struct sh_mbh *mbh = algo->mbh;
	if (timer_running && !mbh) {
		SMARTHAUL_TRACE("No one using timer, stop it\n");
		if (sh_program_timer(0) != SH_OK)
			return SH_ERROR;
		timer_running = FALSE;
		return SH_OK;
	}
	else if (timer_running) {
		SMARTHAUL_TRACE("Still have active backahul using timer, keep it\n");
		return SH_ERROR;
	}	
	else {
		SMARTHAUL_ERROR("No timer is running\n");
		return SH_ERROR;
	}
}

/* Dump of remote device record in the root AP */
void dump_sh_rpt_list(sh_root_info_t *root_info)
{
	int i;
	sh_repeater_node_t *curr = root_info->rpt_list;

	SMARTHAUL_PRINT("Number of smart haul capable repeaters: %d\n", root_info->num_repeaters);

	while (curr) {
		SMARTHAUL_PRINT("Self  MLD address: " MACF " num links: %d\n",
			ETHER_TO_MACF(curr->mlo_info.self_mld_addr), curr->mlo_info.mlo_num_links);
		for (i = 0; i < curr->mlo_info.mlo_num_links; i++) {
			SMARTHAUL_PRINT("wlc_unit: %d, link %d, pap bssid: " MACF "\n",
				curr->mlo_info.mlo_link_info[i].wlc_unit, curr->mlo_info.mlo_link_info[i].link_id, ETHER_TO_MACF(curr->mlo_info.mlo_link_info[i].pap_bssid));
		}
		curr = curr->next;
	}
}

/* Dump device info */
void dump_sh_dev_info(sh_dev_info_t *dev)
{
	int i;

	SMARTHAUL_PRINT("Self MAC assress" MACF ", Self MLD address: " MACF " num links: %d\n",
		ETHER_TO_MACF(dev->self_mac),
		ETHER_TO_MACF(dev->mlo_info.self_mld_addr),
		dev->mlo_info.mlo_num_links);
	for (i = 0; i < dev->mlo_info.mlo_num_links; i++) {
		SMARTHAUL_PRINT("wlc_unit: %d, link %d, pap bssid: " MACF "\n",
			dev->mlo_info.mlo_link_info[i].wlc_unit, dev->mlo_info.mlo_link_info[i].link_id, ETHER_TO_MACF(dev->mlo_info.mlo_link_info[i].pap_bssid));
	}
}

/* Dump whole info */
void dump_sh(smarthaul_t *smarthaul)
{
	sh_dev_info_t *dev_info = NULL;
	sh_root_info_t *root_info = NULL;

	if (nvram_get_int("re_mode") != 1) {
		root_info = (sh_root_info_t *)smarthaul->dev_info;
		SMARTHAUL_PRINT("Root AP agent device dump: \n");
		//ASSERT(root_info);
		if (root_info) {
			dev_info = &root_info->local_dev;
		}
	} else {
		dev_info = (sh_dev_info_t *)smarthaul->dev_info;
		SMARTHAUL_PRINT("Repeater AP agent device dump: \n");
	}

	if (dev_info == NULL) {
		SMARTHAUL_PRINT("dev_info is NULL. Not a MLO device\n");
		return;
	}
	dump_sh_dev_info(dev_info);
	if (root_info) {
		dump_sh_rpt_list(root_info);
	}
}

int sh_init(smarthaul_t *smarthaul)
{
	int ret = SH_OK;
	sh_mlo_info_t* sh_mlo_info;
	sh_root_info_t* root_info;
	int i;

	/* Allocate memory */
	bzero(sh_idx_bitvec, sizeof(sh_idx_bitvec));
	active_bh = NULL;
	
	smarthaul->dev_info = calloc(1, sizeof(sh_root_info_t));
	if (smarthaul->dev_info == NULL) {
		return SH_NOMEM;
	}
	root_info = (sh_root_info_t *) smarthaul->dev_info;
	sh_mlo_info = &root_info->local_dev.mlo_info;
	
	/* MLO checking */
	/* sysdeps */
	ret = sh_mlo_support(); /* Return number of MLO link */
	if (ret <= 0 || ret > MAX_MLO_LINKS) {	/* MLO not supported */
		SMARTHAUL_ERROR("Not a MLO device. Smart Haul is disabled\n");
		smarthaul->enable_smart_haul = FALSE;
		free(smarthaul->dev_info);
		smarthaul->dev_info = NULL;
		return SH_ERROR;
	}
	/* seem like smarthaul now support with only two link, remove this limitation temporary
	else if (ret < 3) {
		SMARTHAUL_ERROR("Smart Haul not support dual band MLO\n");
		smarthaul->enable_smart_haul = FALSE;
		free(smarthaul->dev_info);
		smarthaul->dev_info = NULL;
		return SH_ERROR;
	}
	*/
	else
		sh_mlo_info->mlo_num_links = ret;

	/* Collection CAP's MLO info */ 
	/* TBD: Add some sanity check */
	SMARTHAUL_TRACE("Collecting mlo link info\n");
	uint8 link_id, wlc_unit, bandidx;
	for (i = 0; i < sh_mlo_info->mlo_num_links; i++){
		/* sysdeps */
#ifdef BT10
		/* The BT10 vendor function returns -1 even on success. Validate
		 * its outputs instead of reusing data from the previous link. */
		link_id = wlc_unit = bandidx = 0xff;
#endif
		sh_mlo_link_info_collect(&link_id, &wlc_unit, &bandidx, &sh_mlo_info->mlo_link_info[i].pap_bssid, i);
		sh_mlo_info->mlo_link_info[i].link_id = link_id;
		sh_mlo_info->mlo_link_info[i].wlc_unit = wlc_unit;
		sh_mlo_info->mlo_link_info[i].bandidx = bandidx;

		SMARTHAUL_TRACE("MLO link%d info: wl%d, %dG band, mac_addr" MACF "\n", 
			sh_mlo_info->mlo_link_info[i].link_id,
			sh_mlo_info->mlo_link_info[i].wlc_unit,
			sh_mlo_info->mlo_link_info[i].bandidx,
			ETHER_TO_MACF(sh_mlo_info->mlo_link_info[i].pap_bssid));
	}
	
	SMARTHAUL_TRACE("Calling Smart Haul algorithm initialization routine\n");
	ret = sh_algo_init((void *)smarthaul);
	if (ret != SH_OK) {
		SMARTHAUL_ERROR("Smart Haul algo init failed. Disable Smart Haul");
		smarthaul->enable_smart_haul = FALSE;
		free(smarthaul->dev_info);
		smarthaul->dev_info = NULL;
		return ret;
	}
	/* If nvram includes a user configured repeater MLD, record it */
	/*if ((nvram_val = nvram_get("sh_algo_mld"))) {
		if (!ether_atoe(nvram_val, sh_usr_cfg_mld.octet)) {
			SMARTHAUL_ERROR("Smart haul sh_algo_mld nvram format error\n");
		}
	}*/
	SMARTHAUL_TRACE("Starting to create ipc socket\n");
	algo_info = sh_algo_info_get();
	sh_ipc_socket_thread(smarthaul);
	
	SMARTHAUL_SYSLOG("Smart Haul initial done, waiting for MLO connection\n");
	return SH_OK;
}

int sh_algo_init(void *arg)/* no need callback I guess */
{
	struct sh_algo *algo = &g_algo;
	const static struct sh_ls_algo *ls_algo = &g_sh_ls_algo[0];
	char *nvram_str;
	uint8 def_anchor = 0;	/* link 0 */

	bzero(&g_algo, sizeof(g_algo));

	algo->arg = arg;

	/* read nvram into algo info */
	/* 1: static anchor link, 2: dynamic anchor link, default: 1 */
	nvram_str = nvram_get("sh_algo_type");
	algo->info.type = nvram_str ? strtoul(nvram_str, NULL, 0) : 2;
	if (!algo->info.type) {
		SMARTHAUL_INFO("Smarthaul algo type 0, disabled\n");
		return SH_ERROR;
	} else for (; ls_algo->type; ls_algo++) {
		if (ls_algo->type == algo->info.type) {
			algo->ls_algo = ls_algo;
			break;
		}
	}
	if (!algo->ls_algo) {
		SMARTHAUL_ERROR("bad algo type %u\n", algo->info.type);
		return SH_ERROR;
	}

	if (algo->info.type == 2) /* dynamoc anchor link */
		def_anchor = 0;

	nvram_str = nvram_get("sh_algo_txop_hi");
	algo->info.txop_hi = nvram_str ? strtoul(nvram_str, NULL, 0) : 60;

	nvram_str = nvram_get("sh_algo_txop_lo");
	algo->info.txop_lo = nvram_str ? strtoul(nvram_str, NULL, 0) : 40;

	nvram_str = nvram_get("sh_algo_anchor_band");
	algo->info.anchor_band = nvram_str ? strtoul(nvram_str, NULL, 0) : def_anchor;

	nvram_str = nvram_get("sh_algo_cycle_ms");
	algo->info.cycle_ms = nvram_str ? strtoul(nvram_str, NULL, 0) : 3000;

	nvram_str = nvram_get("sh_algo_min_cnt");
	algo->info.min_cnt = nvram_str ? strtoul(nvram_str, NULL, 0) : 0;

	/* TBD: add sanity check, 0 <= txop <= 100, anchor = 0/1/2/3 */
	/* Mayby we should rename "anchor band" to "anchor link" */

	SMARTHAUL_INFO("algo type %u, txop: hi %u lo %u, band %u, cycle_ms %d\n",
			algo->info.type, algo->info.txop_hi, algo->info.txop_lo,
			algo->info.anchor_band, algo->info.cycle_ms);
	return SH_OK;
}

#ifdef BT10
/* Retry failed peers independently. A join can also install a reduced map
 * between disabled ticks, even when the previous reset succeeded. */
static int sh_bt10_restore_links(int force)
{
	int result = SH_OK;
	for (sh_mbh_t *bh = g_algo.mbh; bh; bh = bh->next) {
		if (!force && !bh->reset_pending && !bh->restore_cap &&
		    bh->cur_linkset == bh->cfg_linkset)
			continue;
		bh->red_cnt = bh->exp_cnt = 0;
		if (sh_bt10_apply(bh, bh->cfg_linkset) != SH_OK) {
			bh->reset_pending = TRUE;
			result = SH_ERROR;
		}
	}
	return result;
}
#endif

int sh_algo_run(void)
{
	struct sh_algo *algo = &g_algo;
	struct sh_mbh *mbh = algo->mbh;
	struct sh_mbh *best_mbh = NULL;
	sh_tidmap_t tm;
	uint8 new_linkset UNUSED_VAR;
	int score, best_score = 0, err = SH_OK;
	bool cnt_reset_flg = TRUE;
	static int stop_flg = 0;

    if (nvram_get_int("sh_algo_stop") == 1) {
        SMARTHAUL_TRACE("sh_algo_stop == 1, skip\n");
#ifdef BT10
        sh_bt10_restore_links(!stop_flg);
        stop_flg = 1;
#else
        if (stop_flg == 0){
            SMARTHAUL_TRACE("first time stop, reset tidmap\n");
            stop_flg = sh_reset_tidmap() == SH_OK;
        }
#endif
        goto exit;
    }
    stop_flg = 0;

	/* Strict comparison keeps the first candidate on a tie in both passes. */
	while (mbh) {
#ifdef BT10
		if (mbh->incomplete || mbh->restore_cap) {
			mbh = mbh->next;
			continue;
		}
#endif
		err = sh_algo_prep(mbh);
		if (err) {
			SMARTHAUL_ERROR("mbh %d prep failed, err=%d\n", mbh->ix, err);
			goto exit;
		}

		score = sh_algo_expand_score(mbh);

		if (score > best_score) {
			SMARTHAUL_TRACE("mbh %d expand score %d beats %d\n", mbh->ix, score, best_score);
			best_score = score;
			best_mbh = mbh;
		}

		mbh = mbh->next;
	}

	if (best_mbh) {
		mbh = best_mbh;
		if (++(mbh->exp_cnt) < algo->info.min_cnt){
			//SMARTHAUL_TRACE("mbh%d expand conut: %d/%d\n", mbh->ix, mbh->exp_cnt, algo->info.min_cnt);
			mbh->red_cnt = 0;
			cnt_reset_flg = FALSE;
			goto exit;
		}
		//SMARTHAUL_TRACE("mbh%d expand conut: %d/%d\n", mbh->ix, mbh->exp_cnt, algo->info.min_cnt);
		new_linkset = sh_algo_expand_linkset(mbh);

		sh_mbh_get_tidmap(mbh, new_linkset, &tm);
		SMARTHAUL_SYSLOG("cycle %d: mbh %d linkset exp to %x, new tidmap %02x%02x%02x(L0L1L2)\n",
				algo->cycle, mbh->ix, new_linkset, tm.tids[0],
				tm.tids[1], tm.tids[2]);
		sh_dbg_dump_chanim(mbh);
#ifdef BT10
		err = sh_bt10_apply(mbh, new_linkset);
#else
		sh_tidmap_set(&tm);
		err = SH_OK;
#endif
		goto exit;
	}

	ASSERT(best_score == 0);
	mbh = algo->mbh;

	/* check if there could be a linkset reduction */
	while (mbh) {
#ifdef BT10
		if (mbh->incomplete || mbh->restore_cap) {
			mbh = mbh->next;
			continue;
		}
#endif
		score = sh_algo_reduce_score(mbh);
#ifdef BT10
		if (score > 0 && bt10_mlo_defer(mbh)) {
			mbh->red_cnt = 0;
			score = 0;
		}
#endif

		if (score > best_score) {
			SMARTHAUL_TRACE("mbh %d reduce score %d beats %d\n", mbh->ix, score, best_score);
			best_score = score;
			best_mbh = mbh;
		}

		mbh = mbh->next;
	}

	if (best_mbh) {
		mbh = best_mbh;
		if (++(mbh->red_cnt) < algo->info.min_cnt){
			//SMARTHAUL_TRACE("mbh%d reduce conut: %d/%d\n", mbh->ix, mbh->red_cnt, algo->info.min_cnt);
			mbh->exp_cnt = 0;
			cnt_reset_flg = FALSE;
			goto exit;
		}
		//SMARTHAUL_TRACE("mbh%d reduce conut: %d/%d\n", mbh->ix, mbh->red_cnt, algo->info.min_cnt);
		new_linkset = sh_algo_reduce_linkset(mbh);

		sh_mbh_get_tidmap(mbh, new_linkset, &tm);
		SMARTHAUL_SYSLOG("cycle %d: mbh %d linkset red to %x, new tidmap %02x%02x%02x(L0L1L2)\n",
				algo->cycle, mbh->ix, new_linkset, tm.tids[0],
				tm.tids[1], tm.tids[2]);
		sh_dbg_dump_chanim(mbh);
#ifdef BT10
		err = sh_bt10_apply(mbh, new_linkset);
#else
		sh_tidmap_set(&tm);
		err = SH_OK;
#endif
		goto exit;
	}

exit:
	/* move the cycle counter */
	algo->cycle++;
	SMARTHAUL_TRACE("next cycle is %d\n\n", algo->cycle);

	/* all stats have been used, mark it invalid for future cycles */
	mbh = algo->mbh;
	while (mbh) {
#ifdef BT10
		/* Only an uninterrupted run of wins for this peer counts. */
		if (cnt_reset_flg || mbh != best_mbh)
			mbh->red_cnt = mbh->exp_cnt = 0;
#endif
		sh_mbh_invalidate_stats(mbh);
		mbh = mbh->next;
	}
	return err;
}

static void sh_mbh_get_tidmap(struct sh_mbh *mbh, uint8 linkset, sh_tidmap_t *map)
{
	sh_link_t *sl;
	int dis_band = 0;
	dis_band = nvram_get_int("sh_algo_disable_band");
	map->sh_idx = mbh->ix;
	memset(map->tids, 0xF0, sizeof(map->tids));

	for (int i = 0; i < MAX_MLO_LINKS; i++) {
		sl = &mbh->link[i];
		//ASSERT(sl->valid);
		if (sl->band_ix == dis_band){
			map->tids[i] = 0x00;
			continue;
		}
		else if (sl->band_ix == 2 && !(linkset & (1 << i))) {
			map->tids[i] = 0x00;
			continue;
		}
		else if (!(linkset & (1 << i)))
			continue;

		map->tids[i] = 0xFF;
	}
}

int sh_tidmap_set(sh_tidmap_t *tm)
{
	int ret = SH_OK;
	smarthaul_t *smarthaul = &g_smarthaul;
	sh_root_info_t *root_info = (sh_root_info_t *)smarthaul->dev_info;
	sh_repeater_node_t *rpt_list = root_info->rpt_list;
	while(rpt_list){
		if(rpt_list->sh_idx == tm->sh_idx)
			break;
		rpt_list = rpt_list->next;
	}
	if (!rpt_list)
		return SH_ERROR;
	sh_mlo_info_t *mlo_info = &rpt_list->mlo_info;
	SMARTHAUL_TRACE("MLD: " MACF "\n",
            ETHER_TO_MACF(mlo_info->self_mld_addr));

	int num = mlo_info->mlo_num_links;

	/* sysdeps */
#ifdef BT10
	sh_mbh_t *bh = sh_algo_find_mbh_by_ix(tm->sh_idx);
	if (!bh || !num || num != bh->link_cnt || num > MAX_MLO_LINKS ||
	    !memchr(tm->tids, 0xff, num))
		return SH_ERROR;
	int unit = bh->link[0].wlc_unit;
	if (sh_set_cap_tidmap(num, unit, tm->tids, &mlo_info->self_mld_addr) != SH_OK) {
		SMARTHAUL_ERROR("Setting tidmap on CAP failed!\n");
		return SH_ERROR;
	}
	/* cfgmnt is one-way, so we can detect send failure but not RE apply
	 * failure. Restore the last accepted map on the CAP before retrying. */
	if (sh_send_tidmap2re(rpt_list, tm) != SH_OK) {
		if (!bh->have_map) {
			sh_tidmap_t old;
			sh_mbh_get_tidmap(bh, bh->cur_linkset, &old);
			memcpy(bh->applied, old.tids, sizeof(bh->applied));
		}
		bh->restore_cap = sh_set_cap_tidmap(num, unit, bh->applied,
		                                   &mlo_info->self_mld_addr) != SH_OK;
		SMARTHAUL_ERROR("cfgmnt send failed, CAP rollback pending=%d\n", bh->restore_cap);
		return SH_ERROR;
	}
	memcpy(bh->applied, tm->tids, sizeof(bh->applied));
	bh->have_map = TRUE;
	bh->restore_cap = FALSE;
#else
	ret = sh_set_cap_tidmap(num, mlo_info->mlo_link_info[0].wlc_unit, tm->tids, &mlo_info->self_mld_addr);
	if (ret != SH_OK){
		SMARTHAUL_ERROR("Setting tidmap on CAP failed!\n");
	}

	ret = sh_send_tidmap2re(rpt_list, tm);
	if (ret != SH_OK){
		SMARTHAUL_ERROR("Setting tidmap on Re failed!\n");
	}
#endif
	return ret;
}

#ifdef BT10
static int sh_bt10_apply(sh_mbh_t *bh, uint8 links)
{
	sh_tidmap_t tm;
	sh_mbh_get_tidmap(bh, links, &tm);
	if (sh_tidmap_set(&tm) != SH_OK)
		return SH_ERROR;
	bh->reset_pending = FALSE;
	bh->cur_linkset = links;
	bh->change_cycle = bh->algo->cycle;
	return SH_OK;
}
#endif

int sh_reset_tidmap(void)
{
#ifdef BT10
	return sh_bt10_restore_links(1);
#else
	for (sh_mbh_t *mbh = g_algo.mbh; mbh; mbh = mbh->next) {
		sh_tidmap_t tm;
		mbh->cur_linkset = mbh->cfg_linkset;
		sh_mbh_get_tidmap(mbh, mbh->cfg_linkset, &tm);
		sh_tidmap_set(&tm);
	}
	return SH_OK;
#endif
}

static void sh_mbh_invalidate_stats(struct sh_mbh *mbh)
{
	int i;
	sh_link_t *sl;

	for (i = 0; i < MAX_MLO_LINKS; i++) {
		sl = &mbh->link[i];
		sl->stats.flags = 0;
	}

	if (mbh->bsta)
		sh_mbh_invalidate_stats(mbh->bsta);
}

static int sh_algo_prep(struct sh_mbh *mbh)
{
	/* check stats, etc */
	SMARTHAUL_TRACE("mbh %d current anchor link %d, linkset %x\n",
			mbh->ix, mbh->anchor_link, mbh->cur_linkset);
	return g_algo.ls_algo->prep(mbh);
}

static uint8 sh_algo_expand_linkset(struct sh_mbh *mbh)
{
	ASSERT(mbh->can_linkset > mbh->cur_linkset);
#ifndef BT10
	mbh->cur_linkset = mbh->can_linkset;
	mbh->change_cycle = mbh->algo->cycle;
#endif
	return mbh->can_linkset;
}

static int sh_algo_expand_score(struct sh_mbh *mbh)
{
	struct sh_algo *algo = &g_algo;
	uint8 idle_linkset = mbh->cfg_linkset & (~mbh->cur_linkset);
	int tot_score = 0;

	/* do not expand if changed too soon */
	if (algo->cycle - mbh->change_cycle < algo->info.min_cycle)
		return 0;

	mbh->can_linkset = mbh->cur_linkset;
	for (int i = 0; i < MAX_MLO_LINKS; i++) {
		int score;
		uint8 b = 1 << i;

		if ((b & idle_linkset) == 0)
			continue;

		score = algo->ls_algo->expand_score(mbh, i);
		if (score > 0)
			mbh->can_linkset |= b;

		tot_score += score;

	}

	SMARTHAUL_TRACE("mbh %d expand score %d\n", mbh->ix, tot_score);
	return tot_score;
}

static uint8 sh_algo_reduce_linkset(struct sh_mbh *mbh)
{
	ASSERT(mbh->can_linkset < mbh->cur_linkset);
#ifndef BT10
	mbh->cur_linkset = mbh->can_linkset;
	mbh->change_cycle = mbh->algo->cycle;
#endif
	return mbh->can_linkset;
}

static int sh_algo_reduce_score(struct sh_mbh *mbh)
{
	struct sh_algo *algo = &g_algo;
	int tot_score = 0;
	uint8 busy_linkset = mbh->cur_linkset;

	/* debounce, mitigate ping pong */
	if (algo->cycle - mbh->change_cycle < algo->info.min_cycle)
		return 0;

	/* never exclude the anchor link */
#ifdef BT10
	if (mbh->anchor_link >= MAX_MLO_LINKS || !(busy_linkset & (1u << mbh->anchor_link)))
		return 0;
#endif
	busy_linkset &= ~(1 << mbh->anchor_link);

	mbh->can_linkset = mbh->cur_linkset;
	for (int i = 0; i < MAX_MLO_LINKS; i++) {
		uint8 b = 1 << i;
		if ((b & busy_linkset) == 0)
			continue;

		SMARTHAUL_TRACE("check link %d\n", i);
		int score = algo->ls_algo->reduce_score(mbh, i);
		if (score > 0)
			mbh->can_linkset &= ~b;

		tot_score += score;

	}

	SMARTHAUL_TRACE("mbh %d reduce score %d\n", mbh->ix, tot_score);
	return tot_score;
}

static int sh_ls_prep_1(struct sh_mbh *mbh)
{
	return SH_OK;
}

static int sh_ls_expand_score_1(struct sh_mbh *mbh, uint8 link_id)
{
	sh_algo_info_t *info = &mbh->algo->info;
	struct sh_link *sl = &mbh->link[link_id];
	int score = 0;

	uint8 tx_sum, sum;
	char *nvram_str;
	int i;
	/* expand if a link is idle enough */

	int rssi_threshold;
	rssi_threshold = nvram_get_int("sh_algo_rssi_lo") ? nvram_get_int("sh_algo_rssi_lo") : -82;

	if (sl->band_ix == 2
		&& mbh->link[0].stats.rssi > rssi_threshold
		&& mbh->link[1].stats.rssi > rssi_threshold) {
		SMARTHAUL_INFO("rssi of 6G(%d) & 5G(%d) are higher than %d, skip 2G expand score calculate\n",
				mbh->link[0].stats.rssi, mbh->link[1].stats.rssi, rssi_threshold);
		goto exit;
	}
	else if (nvram_get_int("sh_slgo_add_2g") == 1) {
		score = 100;
		goto exit;
	}

	if (sl->stats.txop > info->txop_hi)
		score = sl->stats.txop - info->txop_hi;

	if (sl->stats.retry_flag == TRUE){
		sum = 0;
		nvram_str = nvram_get("sh_algo_tx_sum");
		tx_sum = nvram_str ? strtoul(nvram_str, NULL, 0) : 20;

		for (i = 0; i < mbh->link_cnt ; i++){
			sum += mbh->link[i].stats.tx;
			sum += mbh->link[i].stats.inbss;
		}

		if (sum > tx_sum) {	/* still transfering data */
			score = 0;
			SMARTHAUL_TRACE("Transfring data, high retry link%d can't be added back\n", link_id);
		}
		else {
			sl->stats.retry_flag = FALSE;
			SMARTHAUL_TRACE("Stop transfring data, high retry link%d is added back\n", link_id);
		}					
	}

exit:
	SMARTHAUL_TRACE("mbh %d link %d, score %d\n", mbh->ix, link_id, score);
	return score;
}

static int sh_ls_reduce_score_1(struct sh_mbh *mbh, uint8 link_id)
{
	sh_algo_info_t *info = &mbh->algo->info;
	struct sh_link *sl = &mbh->link[link_id];
	int score = 0;
	uint32 obss_score;
	uint32 algo_obss;
	uint8 algo_retry;
	char *nvram_str;
	bool low_obss = FALSE;
	bool low_retry = FALSE;

#if defined(RTCONFIG_HND_ROUTER_BE_4916)
	nvram_str = nvram_get("sh_algo_obss");
	algo_obss = nvram_str ? strtoul(nvram_str, NULL, 0) : 0;
	nvram_str = nvram_get("sh_algo_retry");
	algo_retry = nvram_str ? strtoul(nvram_str, NULL, 0) : 0;
#else
	algo_obss = 0;
	algo_retry = 0;
#endif

	int rssi_threshold;
	rssi_threshold = nvram_get_int("sh_algo_rssi_hi") ? nvram_get_int("sh_algo_rssi_hi") : -77;

	if (sl->band_ix == 2
		&& mbh->link[0].stats.rssi > rssi_threshold
		&& mbh->link[1].stats.rssi > rssi_threshold) {
		SMARTHAUL_INFO("rssi of 6G(%d) & 5G(%d) are higher than %d, remove 2G instantly\n",
				mbh->link[0].stats.rssi, mbh->link[1].stats.rssi, rssi_threshold);
		score = 100;
		goto exit;
	}
	else if (nvram_get_int("sh_slgo_add_2g") == 1){
		goto exit;
	}
	/* obss checking */
	if (algo_obss == 0){ /* default mode */
		if (sl->band_ix == 6){
			nvram_str = nvram_get("sh_algo_obss_6G");
#if defined(BQ16_PRO) 
			algo_obss = nvram_str ? strtoul(nvram_str, NULL, 0) : 6;
#else
			algo_obss = nvram_str ? strtoul(nvram_str, NULL, 0) : 3;
#endif
			if (sl->stats.obss * algo_obss < sl->stats.tx + sl->stats.inbss){
				SMARTHAUL_TRACE("link %d obss is too low with multiplier %d\n", link_id, algo_obss);
				low_obss = TRUE;
			}
		}
		/* if obss is low, removing this link from BH will not help */
		else {
			nvram_str = nvram_get("sh_algo_obss_5G");
			algo_obss = nvram_str ? strtoul(nvram_str, NULL, 0) : 3;
			if (sl->stats.obss * algo_obss < sl->stats.tx + sl->stats.inbss){
				SMARTHAUL_TRACE("link %d obss is too low with multiplier %d\n", link_id, algo_obss);
				low_obss = TRUE;
			}
		}
	}
#if defined(RTCONFIG_HND_ROUTER_BE_4916)
	/* Only BRCM models support nocat mode and retry check */
	else { /* obss + nocat mode */
		obss_score = (sl->stats.obss + sl->stats.nocat) * algo_obss / 100;
		if (obss_score < sl->stats.tx + sl->stats.inbss){
			SMARTHAUL_TRACE("link %d obss+nocat is too low with multiplier %d%%\n", link_id, algo_obss);
			low_obss = TRUE;
		}
	}
	/* retry checking */
	if (algo_retry != 0 && link_id == 2){ /* Only check link 2 retry with non-zero algo_retry */
		if(sl->stats.retries < algo_retry){
			SMARTHAUL_TRACE("link %d have low retry\n", link_id);
        	low_retry = TRUE;
		}

		if (low_obss == TRUE && low_retry == TRUE && link_id == 2){
			SMARTHAUL_TRACE("link %d have low retry & low obss, skip txop checking\n", link_id);
			goto exit;
		}
	}
	else {
		if (low_obss == TRUE){
			SMARTHAUL_TRACE("link %d have low obss, skip txop checking\n", link_id);
			goto exit;
		}
	}

#endif
	if (sl->stats.txop < info->txop_lo){
		score = info->txop_lo - sl->stats.txop;
		if (algo_retry != 0 && sl->stats.retries > algo_retry && link_id == 2){
			SMARTHAUL_TRACE("link%d is marked as high retry link\n", link_id);
			sl->stats.retry_flag = TRUE;
		}
		else 
			sl->stats.retry_flag = FALSE;
	}

exit:
	SMARTHAUL_TRACE("mbh %d link %d, score %d\n", mbh->ix, link_id, score);
	return score;
}

static uint8 sh_ls_next_anchor_link(struct sh_mbh *mbh)
{
	uint i, best_score = 0;
	uint8 best_link = 0;

	ASSERT(mbh->is_bap);

#if defined (RTCONFIG_HND_ROUTER_BE_4916)
	/* if no stats update, keep the last anchor */
	/*if (algo->cycle != mbh->stats_cycle) {
		SMARTHAUL_TRACE("mbh %x stats not updated, %d vs %d\n", mbh->ix,
				mbh->stats_cycle, algo->cycle);
		return mbh->anchor_link;
	}*/

	/* get the link with the highest score, here just use total traffic */
	for (i = 0; i < MAX_MLO_LINKS; i++) {
		sh_link_t *sl = &mbh->link[i];
		uint score;

		if (!sl->valid)
			continue;
#ifdef BT10
		if (!(mbh->cur_linkset & (1u << i)))
			continue;
#endif

		if (!(sl->stats.flags & SH_STATS_FLAG_SCB)) {
			SMARTHAUL_TRACE("mbh %x link %d scb stats not updated\n", mbh->ix, i);
			goto exit;
		}

		if ((sl->stats.ntx < sl->stats.last_ntx) || (sl->stats.nrx < sl->stats.last_nrx)) {
			SMARTHAUL_TRACE("mbh %x link %d scb stats overflow\n", mbh->ix, i);
			goto exit;
		}

		/* find the highest utilized link */
		score = sl->stats.ntx - sl->stats.last_ntx + sl->stats.nrx - sl->stats.last_nrx;
		SMARTHAUL_TRACE("mbh %x link %d scb score is %d (%d - %d + %d - %d)\n", mbh->ix, i, score,
						sl->stats.ntx, sl->stats.last_ntx, sl->stats.nrx, sl->stats.last_nrx);
		if (score > best_score) {
			best_score = score;
			best_link = i;
		}
	}

	SMARTHAUL_TRACE("mbh %x best_link=%d best_score=%d\n", mbh->ix, best_link, best_score);
	if (best_score && (best_link != mbh->anchor_link)) {
		SMARTHAUL_INFO("switch anchor_link from %d to %d\n", mbh->anchor_link, best_link);
		mbh->anchor_link = best_link;
	}
#else
	/* select the best link depends on models */
	mbh->anchor_link = best_link;
#endif
exit:
	return mbh->anchor_link;
}

static int sh_ls_prep_2(struct sh_mbh *mbh)
{
	struct sh_algo *algo = &g_algo;

	/* if anchor_band is not fixed, find the best link to be the next anchor */
	if (algo->info.anchor_band) {
		SMARTHAUL_TRACE("nvram fixed anchor_band %d, skip dynamic selection\n",
				algo->info.anchor_band);
		return SH_OK;
	}

	(void)sh_ls_next_anchor_link(mbh);
	return SH_OK;
}

static int sh_ls_expand_score_2(struct sh_mbh *mbh, uint8 link_id)
{
	return sh_ls_expand_score_1(mbh, link_id);
}

static int sh_ls_reduce_score_2(struct sh_mbh *mbh, uint8 link_id)
{
	int score = sh_ls_reduce_score_1(mbh, link_id);

	if (score) {
		/* TBD: add more filters */

		/* if the rest of linkset cannot support the ntx+nrx of this link, set score to 0 */

		/* maybe check obss of the bsta stats? */
	}
	//SMARTHAUL_TRACE("mbh %d link %d, score %d\n", mbh->ix, link_id, score);
	return score;
}

void sigtermHandler(int sig)
{
	sh_reset_tidmap();
	exit(0);
}

void timerHandler(int sig){
	static int disabled = 0;
	int oem = nvram_get_int("smarthaul_enable") == 1;
#ifdef BT10
	bt10_mlo_begin(oem);
	for (sh_mbh_t *bh = g_algo.mbh; bh; bh = bh->next) {
		if (!bh->restore_cap || !bh->bsta)
			continue;
		struct ether_addr peer = bh->bsta->mlo_info->self_mld_addr;
		if (sh_set_cap_tidmap(bh->link_cnt, bh->link[0].wlc_unit,
		                      bh->applied, &peer) == SH_OK)
			bh->restore_cap = FALSE;
	}
	if (bt10_tick.mode && !oem) {
		/* Read-only diagnostics without starting the vendor algorithm. */
		for (sh_mbh_t *bh = g_algo.mbh; bh; bh = bh->next) {
			sh_mbh_chanim_stats_upd(bh->ix);
			sh_mbh_bs_data_upd(bh->ix);
		}
	}
#endif
	if (oem) {
		sh_collect_stats();
		disabled = 0;
	}
#ifdef BT10
	else {
		sh_bt10_restore_links(!disabled);
		disabled = 1;
	}
#else
	else if (disabled == 0) {
		SMARTHAUL_SYSLOG("Smarthaul algorithm not enable\n");
		disabled = sh_reset_tidmap() == SH_OK;
	}
#endif
#ifdef BT10
	bt10_mlo_publish();
#endif
}

int smarthaul_main(void)
{
	smarthaul_t *smarthaul = &g_smarthaul;
	int ret;
	char *nvram_val;

	sleep(15); /* sleep for a while, wait for mlo init */

#ifdef BT10
	/* Block before creating the IPC thread. Driver reads, file updates
	 * and topology changes must run serially, outside signal handlers. */
	sigset_t ticks;
	int sig;
	bt10_mlo_clear();
	sigemptyset(&ticks);
	sigaddset(&ticks, SIGALRM);
	sigaddset(&ticks, SIGTERM);
	if (pthread_sigmask(SIG_BLOCK, &ticks, NULL))
		return SH_ERROR;
#else
	signal(SIGALRM, timerHandler);
	signal(SIGTERM, sigtermHandler);
#endif

	/* set debug log level */
	if ((nvram_val = nvram_get("smarthaul_msglevel"))) {
		smarthaul_debug_level = (uint)strtoul(nvram_val, NULL, 0);
		smarthaul_debug_level |= SMARTHAUL_DEFAULT_LEVEL;
		SMARTHAUL_INFO("smarthaul debug level %x\n", smarthaul_debug_level);
	}

	/* Check if this device is CAP or not */
	if(nvram_get_int("re_mode") == 1){
		SMARTHAUL_ERROR("Smart Haul only work on CAP!\n");
		return 0;
	}

	SMARTHAUL_TRACE("Start initializing smarthaul\n");
	ret = sh_init(smarthaul);
	
	if (ret != SH_OK)
		exit(0);

#ifdef BT10
	while (sigwait(&ticks, &sig) == 0) {
		pthread_mutex_lock(&sh_lock);
		if (sig == SIGTERM) {
			bt10_mlo_clear();
			sh_reset_tidmap();
			pthread_mutex_unlock(&sh_lock);
			break;
		}
		timerHandler(sig);
		pthread_mutex_unlock(&sh_lock);
	}
#else
	while (1)
	{
		pause();
	}
#endif
	return 0;
}

sh_algo_info_t *sh_algo_info_get(void)
{
	return &g_algo.info;
}
