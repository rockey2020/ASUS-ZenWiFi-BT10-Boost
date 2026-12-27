/* Exercise the actual daemon in a private test directory. No router, network,
 * NVRAM, prebuilt objects or live driver are used. */
#include <assert.h>
#include <string.h>
#include <sys/wait.h>
#define SH_STATUS "observations.json"
#define SH_BH_STATUS "daemon.status"
#define BH_SYS_NET "sysnet"
static unsigned sh_drvinfo_calls[3], sh_mlo_info_calls[3], sh_cca_calls[3];
static char *sh_wl_radio[3], *sh_wl_bss[3];
static int test_sh_drvinfo_ok(const char *dev)
{
	if (dev && !strncmp(dev, "wl", 2) && dev[2] >= '0' && dev[2] <= '2')
		sh_drvinfo_calls[dev[2] - '0']++;
	return 1;
}
#define bt10_wl_drvinfo_ok test_sh_drvinfo_ok
static long long fake_ms;
#define SH_SAMPLE_TIME() fake_ms
#define SH_SOCKET "local.sock"
#define SH_CFG_SOCKET "cfg.sock"
#include "../asuswrt/release/src/router/rc/smarthaul.c"

#define U0 "\"0\":{\"pap_bssid\":\"02:00:00:00:aa:10\"}"
#define U1 "\"1\":{\"pap_bssid\":\"02:00:00:00:AA:11\"}"
#define U2 "\"2\":{\"pap_bssid\":\"02:00:00:00:AA:12\"}"
#define BOTH U0 "," U1
#define ALL BOTH "," U2
#define FIRST "02:00:00:00:BB:af"
#define MLD "02:00:00:00:cc:22"

static union { uint64 align; char buf[16384]; } fixture;
static wl_mlo_info_v1_t *info = (void *)&fixture;
static wl_scb_mlo_stats_v2_t stats;
static sta_info_t stations[SH_LINKS];
static wl_chanim_stats_t cca[SH_LINKS];
static int fail_cap, fail_rollback, fail_sta, fail_scb, calls, last, cfgfd;
static char *enable, *pause_algo, *disable_band, *mode, *primary;
static char *legacy, *cycle_ms;
static int balanced, secondary_info, by_link, wrong_scb;
static unsigned extra_reads, address_reads;

static int triage, peer_read, peer_calls, scb_case;
static int pair_rows, last_count, auth_rows, auth_third, auth_calls[SH_LINKS], aux_pair;
static int real_impl103, real_scb_id[SH_LINKS], real_aux_dup;
static unsigned real_aux_scb_calls;
static int async_reopen_delay, async_pending_ticks, async_pending_count;
static uint8 async_pending_mask[SH_LINKS];

static void flush_async_msi(void)
{
	if (async_pending_ticks > 0 && --async_pending_ticks == 0) {
		for (int k = 0; k < async_pending_count; k++)
			memset(info->msi[info->num_links - 1 - k].ttlm, async_pending_mask[k], 2);
	}
}

/* Independent impl103 v1 response, out of order. Missing MSI on links 1
 * and 2 must never become an implicit FF. The wl binary uses a 38-byte
 * XTLV payload and raw [link ID, UL, DL] records. */
static int peer_map(const uint8 *q, int size, uint8 *out, int space)
{
	assert(size==44 && space>=23 && q[0]==1 && !q[1] && q[2]==38 && !q[3]);
	assert(q[4]==1 && !q[5] && q[6]==14 && !q[7] && !q[8] && q[9]==8);
	assert(!memcmp(q+12,&stats.mld_addr,6));
	for (int i=18; i<size; i++) assert(!q[i]);
	peer_calls++;
	if (!peer_read) return -1;
	int rows=pair_rows && peer_read!=13 ? 2 : 3;
	out[0]=1; out[2]=14+3*rows; out[4]=4+8*rows; out[5]=8;
	memcpy(out+8,&stats.mld_addr,6);
	for(int i=0;i<rows;i++){
		int id=rows-1-i;
		out[14+3*i]=id;
		memcpy(out+15+3*i,info->msi[info->num_links-1-id].ttlm,2);
	}
	switch(peer_read){
	case 2: out[5]=0; break;                /* global */
	case 3: out[4]=24; break;               /* UL only */
	case 4: out[8]^=2; break;               /* other peer */
	case 5: out[2]--; break;
	case 6: out[14]=0; break;
	case 7: out[14]=3; break;
	case 8: out[4]|=1; break;               /* default */
	case 9: out[15]=SH_LIMIT; break;         /* unequal cap directions */
	case 10: out[12+3*rows]=out[13+3*rows]=SH_LIMIT; break;/* disagrees with MSI */
	case 11: out[0]=2; break;
	case 12: out[4]-=8; break;              /* incomplete */
	}
	return 0;
}

static int scb_reply(int id, const uint8 *key, wl_scb_mlo_stats_v2_t *v)
{
	int ea;
	for(ea=0; ea<3; ea++)
		if(!memcmp(key,&stations[ea].ea,6)) break;
	assert(ea < 3 && (!id || !ea || !memcmp(key,&stations[id].ea,6)));
	*v=stats;
	memset(&v->mld_addr,0,6);
	if (scb_case==8 && (id || ea)) return -1;
	if (scb_case==2 && !id && ea==2) v->mld_addr=stats.mld_addr;
	if (scb_case==3) {
		v->mld_addr=stats.mld_addr;
		if (!id && !ea) v->mld_addr.octet[4]++;
	}
	if (scb_case==4 || scb_case==5) {
		v->mld_addr=stations[1].ea;
		if(scb_case==5 && id==2) v->active_link_bmp=3;
	}
	if (scb_case==6) v->mld_addr=info->self_mld_addr;
	if (scb_case==7) {
		if (!id) v->ver=1;
		else if (id==1) v->mld_addr=stats.mld_addr;
		else return -1;
	}
	return 0;
}

static int scan;
int wl_ioctl(char *dev, int cmd, void *list, int len)
{
	assert(cmd == WLC_GET_ASSOCLIST);
	if (len < 3076) { errno = E2BIG; return -1; }
	int u=dev[2]-'0';
	assert(*(uint32 *)list >= 512);
	if ((u!=1 && !(triage && u==2)) || !scan) return -1;
	*(uint32 *)list = scan < 0 ? 0 : scan;
	memcpy((char *)list+4, &stations[u].ea, 6);
	memcpy((char *)list+10, &stations[u].ea, 6);
	return 0;
}

char *nvram_get(const char *name)
{
	if (!strcmp(name,"smarthaul_enable")) return enable;
	if (!strcmp(name,"smart_haul_enable")) return legacy;
	if (!strcmp(name,"sh_algo_stop")) return pause_algo;
	if (!strcmp(name,"sh_algo_disable_band")) return disable_band;
	if (!strcmp(name,"sh_algo_type")) return mode;
	if (!strcmp(name,"sh_algo_cycle_ms")) return cycle_ms;
	if (!strcmp(name,"mld_enable")) return "1";
	if (!strcmp(name,"mld0_ifnames")) return "wl0 wl1";
	if (!strcmp(name,"mld0_numlinks")) return info->num_links == 2 ? "2" : "3";
	if (!strcmp(name,"mlo_map")) return primary;
	if (!strcmp(name,"wl0_radio")) return sh_wl_radio[0];
	if (!strcmp(name,"wl1_radio")) return sh_wl_radio[1];
	if (!strcmp(name,"wl2_radio")) return sh_wl_radio[2];
	if (!strcmp(name,"wl0_bss_enabled")) return sh_wl_bss[0];
	if (!strcmp(name,"wl1_bss_enabled")) return sh_wl_bss[1];
	if (!strcmp(name,"wl2_bss_enabled")) return sh_wl_bss[2];
	return NULL;
}

int wl_iovar_getbuf(char *iface, char *op, void *in, int size, void *out, int space)
{
	int id = iface[2] - '0';
	assert(id >= 0 && id < info->num_links);
	if (!strcmp(op,"mlo")) {
		uint16 hdr[2];
		memcpy(hdr, in, sizeof(hdr));
		if (hdr[0] == WL_MLO_CMD_TID_MAP) {
			assert((triage || pair_rows==1) && id==0);
			return peer_map(in,size,out,space);
		}
		if (hdr[0] == WL_MLO_CMD_INFO) {
			wl_mlo_info_v1_t *response = out;
			sh_mlo_info_calls[id]++;
			assert(size == 8 && hdr[1] == 4 && space >= info->len);
			if (real_impl103) {
				memcpy(out, info, info->len);
				response->no_of_mlo_scb = 1;
				response->msi[0] = info->msi[info->num_links - 1 - id];
				response->msi[0].scb_link_id = real_scb_id[id];
				if (real_aux_dup && id == 1) {
					response->no_of_mlo_scb = 2;
					response->msi[1] = response->msi[0];
					response->msi[1].ea.octet[5] ^= 0x55;
				}
				response->len = offsetof(wl_mlo_info_v1_t, msi) +
					response->no_of_mlo_scb * sizeof(*response->msi);
				return 0;
			}
			if (strcmp(iface, primary)) {
				extra_reads++;
				if ((!secondary_info || id != 1) && (!aux_pair || id != 2)) return -1;
			}
			memcpy(out, info, info->len);
			if (pair_rows) {
				response->no_of_mlo_scb=pair_rows;
				response->len=offsetof(wl_mlo_info_v1_t,msi)+pair_rows*sizeof(*response->msi);
				for (int i=0;i<pair_rows;i++)
					response->msi[i]=info->msi[info->num_links-1-i];
			}
			if (id==2 && aux_pair) {
				if (aux_pair==2) response->msi[1].ttlm[0]=SH_LIMIT;
				if (aux_pair==3) response->msi[0].active_link_map=7;
				if (aux_pair==4) response->msi[1].peer_mld_addr.octet[5]++;
				if (aux_pair==5 || aux_pair==6) {
					/* CAP_AP_ZOMBIE_ROW_FAIL_CLOSED: Report C teardown_inactive stub on CAP AP wl2 */
					response->no_of_mlo_scb=1;
					memset(&response->msi[0],0,sizeof(response->msi[0]));
					response->msi[0].ea=(aux_pair==5)?stats.mld_addr:stations[1].ea;
					response->msi[0].aid=0x022c;
					response->msi[0].amt_idx=27;
					response->len=offsetof(wl_mlo_info_v1_t,msi)+sizeof(*response->msi);
				}
			}
			if (triage) {
				response->no_of_mlo_scb=1;
				response->msi[0]=info->msi[2];
			}
			if (secondary_info) {
				response->no_of_mlo_scb = 1;
				response->msi[0] = info->msi[id ? 0 : 1];
				if (id && (secondary_info==9 || secondary_info==10)) {
					response->no_of_mlo_scb=2;
					response->msi[1]=response->msi[0];
					response->msi[secondary_info-9].peer_mld_addr.octet[5]++;
				}
				if (secondary_info >= 5 && secondary_info <= 8 && (id || secondary_info >= 6)) {
					response->num_links = 1;
					response->mli[0] = info->mli[id];
					if (id && secondary_info == 7) response->mli[0].link_id = 0;
					if (id && secondary_info == 8) response->self_mld_addr.octet[5]++;
				}
				if (id && secondary_info == 2) response->self_mld_addr.octet[5]++;
				if (id && secondary_info == 3) response->mli[1].bsscfg_unit++;
				if (id && secondary_info == 4) response->msi[0].peer_mld_addr.octet[5]++;
			}
		} else {
			assert(hdr[0] == WL_MLO_CMD_SCB_STATS && size == 12 && hdr[1] == 6);
			if (real_impl103) {
				if (id != 0) {
					real_aux_scb_calls++;
					errno = EOPNOTSUPP;
					return -EOPNOTSUPP;
				}
				if (memcmp((char *)in + 4, &stats.mld_addr, 6)) {
					errno = EFAULT;
					return -EFAULT;
				}
				wl_scb_mlo_stats_v2_t *v = out;
				*v = stats;
				memset(&v->mld_addr, 0, 6);
				v->active_link_bmp = 0;
				return 0;
			}
			if (scb_case) {
				assert(!((uint8 *)in)[10] && !((uint8 *)in)[11]);
				return scb_reply(id,(uint8 *)in+4,out);
			}
			if (memcmp((char *)in + 4, &stats.mld_addr, 6)) {
				if (id && !memcmp((char *)in+4,&info->msi[info->num_links-1].ea,6))
					return -1; /* unresolved primary alias */
				int k;
				for (k=0; k<info->num_links; k++)
					if ((!id || k==id) && !memcmp((char *)in+4,&stations[k].ea,6))
						break;
				assert(k < info->num_links);
				address_reads++;
				if (by_link != 1 || id != 1) return -1;
			} else if (by_link && (by_link == 1 || !id)) return -1;
			assert(!((char *)in)[10] && !((char *)in)[11]);
			if (fail_scb) return -1;
			assert(space >= (int)sizeof(stats));
			memcpy(out, &stats, sizeof(stats));
			if (wrong_scb) ((wl_scb_mlo_stats_v2_t *)out)->mld_addr.octet[5]++;
		}
	} else if (!strcmp(op,"authe_sta_list")) {
		int rows=id==1 ? auth_rows : id==2 ? auth_third : 0;
		assert(!in && !size && space>=100);
		auth_calls[id]++;
		if (!rows) return -1;
		*(uint32 *)out=rows;
		for (int i=0;i<rows;i++) memcpy((char *)out+4+6*i,&stations[id].ea,6);
		return 0;
	} else if (!strcmp(op,"chanim_stats")) {
		sh_cca_calls[id]++;
		assert(size == 12 && ((wl_chanim_stats_t *)in)->count == 1);
		assert(space >= (int)sizeof(cca[id]));
		memcpy(out, &cca[id], sizeof(cca[id]));
	} else {
		assert(!strcmp(op,"sta_info") && size == 6);
		if (fail_sta || memcmp(in, &stations[id].ea, 6)) return -1;
		assert(space >= (int)sizeof(stations[id]));
		memcpy(out, &stations[id], sizeof(stations[id]));
	}
	return 0;
}

int sh_set_cap_tidmap(int count, int unit, uint8 *mask, struct ether_addr *peer)
{
	int i;
	assert(count == (pair_rows ? 2 : info->num_links) && unit == 0 && sh_equal(peer, &stats.mld_addr));
	last_count=count;
	for (i=count; i<MAX_MLO_LINKS; i++) assert(mask[i]==0);
	calls++;
	if (fail_rollback && calls==2) return -1;
	last = 0;
	for (i = 0; i < count; i++) {
		assert(mask[i] == SH_FULL || mask[i] == SH_LIMIT);
		if (mask[i] == SH_FULL) last |= 1 << i;
		if (!fail_cap && !(async_reopen_delay > 0 && mask[0] == SH_FULL &&
				   (count < 2 || mask[1] == SH_FULL) &&
				   (count < 3 || mask[2] == SH_FULL)))
			memset(info->msi[info->num_links-1-i].ttlm, mask[i], 2);
	}
	if (!fail_cap && async_reopen_delay > 0 && last == SH_ALL(count)) {
		async_pending_ticks = async_reopen_delay + 1;
		async_pending_count = count;
		memcpy(async_pending_mask, mask, count);
	}
	assert(last != 0);
	return fail_cap ? -1 : 0;
}

static void event(int eid, const char *mac, const char *links, int unit)
{
	char buf[1024];
	json_object *o;
	snprintf(buf, sizeof(buf),
		"{\"CFG\":{\"eid\":%d,\"re_mac\":\"%s\",\"device_info\":{\"mld_mac\":\"" MLD
		"\",\"map_unit\":%d,\"mlo_link_info\":{%s}}}}",eid,mac,unit,links);
	o = json_tokener_parse(buf);
	assert(o);
	sh_event(o);
	json_object_put(o);
}

static struct sh_node *setup(int count)
{
	int i;
	char text[32];
	struct ether_addr a = {{2,0,0,0,0xcc,0x22}};
	/* 6g37/320-1, 48/160, 11. impl103 reports the control chanspec in CCA. */
	const chanspec_t channels[] = {0x7240,0xeb32,0x100b};
	const chanspec_t ctrl[] = {0x5025,0xd030,0x100b};
	memset(nodes, 0, sizeof(nodes));
	memset(&fixture, 0, sizeof(fixture));
	memset(cca, 0, sizeof(cca));
	memset(&stats, 0, sizeof(stats));
	memset(stations, 0, sizeof(stations));
	enable = legacy = "1";
	cycle_ms = "1000";
	triage = peer_read = peer_calls = scb_case = 0;
	pair_rows = last_count = auth_rows = auth_third = aux_pair = 0;
	real_impl103 = real_aux_dup = 0;
	real_aux_scb_calls = 0;
	async_reopen_delay = async_pending_ticks = async_pending_count = 0;
	memset(real_scb_id, 0, sizeof(real_scb_id));
	memset(auth_calls,0,sizeof(auth_calls));
	memset(sh_drvinfo_calls, 0, sizeof(sh_drvinfo_calls));
	memset(sh_mlo_info_calls, 0, sizeof(sh_mlo_info_calls));
	memset(sh_cca_calls, 0, sizeof(sh_cca_calls));
	memset(sh_wl_radio, 0, sizeof(sh_wl_radio));
	memset(sh_wl_bss, 0, sizeof(sh_wl_bss));
	scan = balanced = secondary_info = by_link = wrong_scb = 0;
	extra_reads = address_reads = 0;
	fake_ms = 1000;
	pause_algo = disable_band = mode = NULL;
	primary = "wl0";
	stopping = calls = last = fail_rollback = fail_cap = fail_sta = fail_scb = 0;
	info->ver = 1;
	info->self_mld_addr = a;
	info->self_mld_addr.octet[5] = 0x44;
	info->enab = info->mlo_active = 1;
	info->num_links = info->no_of_mlo_scb = count;
	info->len = offsetof(wl_mlo_info_v1_t,msi)+count*sizeof(*info->msi);
	stats.ver = 2;
	stats.len = sizeof(stats);
	stats.mld_addr = a;
	stats.active_link_bmp = SH_ALL(count);
	for (i = 0; i < count; i++) {
		wl_mlo_link_info_v1_t *l = &info->mli[i];
		wl_mlo_scb_info_v1_t *s = &info->msi[count-1-i];
		chanim_stats_t *cs = cca[i].stats;
		l->link_id = l->wlc_unit = i;
		l->chspec = channels[i];
		l->link_addr = a;
		l->link_addr.octet[4] = 0xaa;
		l->link_addr.octet[5] = 0x10+i;
		s->ea = a;
		s->ea.octet[5] = 0x30+i;
		s->scb_link_id = i;
		s->aid = 12;
		s->peer_mld_addr = a;
		s->assoc_linkid_bmp = s->active_link_map = SH_ALL(count);
		memset(s->ttlm, SH_FULL, sizeof(s->ttlm));
		stations[i].ea = s->ea;
		stations[i].aid = 0xc000 | s->aid;
		stations[i].peer_mld = s->peer_mld_addr;
		stations[i].ver = 8;
		stations[i].len = sizeof(stations[i]);
		stations[i].flags = WL_STA_ASSOC | WL_STA_AUTHO | WL_STA_SCBSTATS;
		cca[i].version = 4;
		cca[i].buflen = sizeof(cca[i]);
		cca[i].count = 1;
		cs->timestamp = cs->acc_ms = 1000;
		cs->chanspec = ctrl[i];
		cs->acc_ccastats[CCASTATS_TXOP] = (80-30*i)*10000;
		cs->acc_ccastats[CCASTATS_OBSS] = i*250000;
		stats.rssi_perlink[i].rssi_window_sz = 1;
		stats.rssi_perlink[i].rssi_window[0] = i ? -82 : -55;
		stats.rssi_perlink[i].rssi_window[1] = -30; /* outside valid span */
	}
	snprintf(text,sizeof(text),"%s",FIRST);
	event(1,text,count == 2 ? BOTH : ALL,0);
	assert(nodes[SH_NODES-1].present);
	return &nodes[SH_NODES-1];
}

static void control_channels(void)
{
	struct sh_radio r = {.iface = "wl0"};
	static const struct {
		chanspec_t link, report;
		int accepted;
	} cases[] = {
		{0xeb32, 0xeb32, 1}, /* exact 48/160 */
		{0xeb32, 0xd030, 1}, /* 48/160 -> 48 */
		{0xeb32, 0xd02c, 0}, /* wrong primary 44 */
		{0xeb32, 0xe32a, 0}, /* 48/80, same primary */
		{0x7240, 0x7240, 1}, /* exact 6g37/320-1 */
		{0x7240, 0x5025, 1}, /* 6g37/320-1 -> 6g37 */
		{0x7041, 0x5025, 1}, /* 6g37/320-2 -> 6g37 */
		{0x7240, 0x7041, 0}, /* same primary, different 320 MHz block */
		{0x7240, 0x692f, 0}, /* 6g37/160 */
		{0x7240, 0x5029, 0}, /* wrong primary 6g41 */
		{0x7040, 0x5005, 1}, /* 6g5/320-1 -> 6g5 */
		{0x7040, 0x1005, 0}, /* channel 5 on 2.4 GHz */
		{0x5025, 0x7240, 0}, /* wider report */
		{0x4025, 0x4025, 0}, /* invalid, even if identical */
		{0x7240, 0, 0}
	};
	size_t i;
	setup(2);
	for (i = 0; i < sizeof(cases) / sizeof(cases[0]); i++) {
		cca[0].stats[0].chanspec = cases[i].report;
		sh_cca(&r, cases[i].link);
		if (cases[i].accepted)
			assert(r.txop == 80 && r.obss == 0 && r.timestamp == 1000);
		else
			assert(r.txop == -1 && r.obss == -1 && !r.timestamp);
	}
}

static void sample_tick(int reset)
{
	struct sh_config c = sh_configure();
	int i;
	for (i = 0; i < info->num_links; i++) {
		stats.tx_pkts[i] += 100;
		stats.rx_pkts[i] += 40;
		stations[i].in += c.cycle_ms / 1000;
		stations[i].tx_pkts_total += i && !balanced ? 95 : 100;
		stations[i].tx_pkts_retry_exhausted += i && !balanced ? 5 : 0;
		stations[i].tx_pkts_retries += i && !balanced ? 100 : 0;
		cca[i].stats[0].timestamp += c.cycle_ms;
	}
	fake_ms += c.cycle_ms;
	sh_tick(&c, reset);
}

static void tick(void)
{
	sample_tick(0);
}

static void repeat(int count)
{
	while (count--) tick();
}

static int listen_cfg(void)
{
	struct sockaddr_un a = {.sun_family=AF_UNIX, .sun_path=SH_CFG_SOCKET};
	int fd = socket(AF_UNIX,SOCK_STREAM|SOCK_NONBLOCK,0);
	unlink(SH_CFG_SOCKET);
	assert(fd >= 0 && !bind(fd,(void *)&a,sizeof(a)) && !listen(fd,8));
	return fd;
}

static void check_message(const char *expected)
{
	int fd = accept(cfgfd,NULL,NULL);
	char buf[256] = {0};
	json_object *o;
	assert(fd >= 0 && recv(fd,buf,sizeof(buf)-1,0)>0);
	close(fd);
	o = json_tokener_parse(buf);
	assert(o && sh_int(sh_get(o,"SMARTHAUL"),"eid") == 4);
	assert(strstr(buf,expected));
	json_object_put(o);
}

static void check_observation(void)
{
	struct stat sb;
	FILE *f = fopen(SH_STATUS,"r");
	char buf[4096] = {0};
	json_object *o;
	assert(f && fread(buf,1,sizeof(buf)-1,f)>0);
	fclose(f);
	assert(!stat(SH_STATUS,&sb) && (sb.st_mode & 0777) == 0600);
	o = json_tokener_parse(buf);
	assert(o && sh_int(o,"enabled") == 0);
	assert(strstr(buf,"\"mac\":\"02:00:00:00:BB:AF\""));
	assert(strstr(buf,"\"band\":6,\"rssi\":-55,\"txop\":80"));
	assert(strstr(buf,"\"retry\":50,\"exhausted\":5,\"tid\":255"));
	assert(!strstr(buf,"requested"));
	json_object_put(o);
}

/* Mirrors the ordinary restore_defaults || !nvram_get(t->name) branch
 * of rc/init.c. The separate legacy switch stays at its own default 0. */
static struct sh_node *boot_config(char *factory, char *saved, int reset)
{
	struct sh_node *n = setup(2);
	legacy = "0";
	cycle_ms = NULL;
	enable = saved;
	if (reset || !nvram_get("smarthaul_enable"))
		enable = factory;
	sample_tick(1);
	assert(!calls && !n->hits && !n->owned && n->link[0].retry < 0);
	return n;
}

static void defaults_and_upgrade(char *factory)
{
	struct sh_node *n = boot_config(factory, NULL, 0); /* .3 missing key */
	struct sh_config c = sh_configure();
	assert(c.enabled && c.mode == 2 && c.cycle_ms == 3000 && c.hits == 3 &&
	       c.cooldown == 5 && c.retry == 25 && c.low == 40 && c.high == 60);
	repeat(2);
	assert(!calls && n->hits == 2 && n->control);
	tick();
	assert(calls == 1 && last == 1 && n->owned && n->requested == 1);
	check_message("\"0\":256,\"1\":192");
	tick();
	assert(n->link[0].tid == SH_FULL && n->link[1].tid == SH_LIMIT);

	/* Simulate the config-change branch of the daemon. Disable restores
	 * only its own request, even when the normal cooldown is still active. */
	enable = "0";
	sample_tick(1);
	assert(!sh_configure().enabled && calls == 2 && last == 3 && n->pending);
	check_message("\"0\":256,\"1\":256");
	repeat(8);
	assert(!n->owned && !n->pending && !n->hits && calls == 2);

	n = boot_config(factory, "0", 0); /* .4 saved off, including old default */
	repeat(8);
	assert(!sh_configure().enabled && !calls && n->control && !n->hits);
	check_observation();
	n = boot_config(factory, "1", 0);
	assert(sh_configure().enabled);
	/* A healthy balanced pair must stay fully open indefinitely. */
	balanced = 1;
	cca[1].stats[0].acc_ccastats[CCASTATS_TXOP] = 800000;
	stats.rssi_perlink[1].rssi_window[0] = -55;
	repeat(SH_RECHECK + 1);
	assert(!calls && !n->hits && n->control);

	n = boot_config(factory, "0", 1); /* actual factory reset replaces 0 */
	assert(sh_configure().enabled);
	/* No eligible data: unavailable primary, incomplete single-radio SCB
	 * list, stale/mismatched CCA channel, unsupported statistics version,
	 * or a pre-existing TID restriction not owned by this process. */
	primary = NULL;
	repeat(4);
	assert(!n->count && !calls);
	primary = "wl0";
	info->no_of_mlo_scb = 1;
	repeat(4);
	assert(!n->control && !calls);
	info->no_of_mlo_scb = 2;
	cca[0].stats[0].chanspec = info->mli[1].chspec;
	repeat(4);
	assert(!calls && n->link[0].txop < 0);
	cca[0].stats[0].chanspec = info->mli[0].chspec;
	stats.ver = 1;
	repeat(4);
	assert(!calls && !n->link[0].rssi);
	stats.ver = 2;
	memset(info->msi[0].ttlm,SH_LIMIT,2);
	repeat(5);
	assert(!calls && !n->owned && n->link[1].tid == SH_LIMIT);
	enable = "0";
	sample_tick(1);
	assert(!calls && !n->pending);

	/* Losing the unrestricted radio after a change leaves a partial
	 * topology. Never guess new link indices or claim a verified restore. */
	n = boot_config(factory,NULL,0);
	repeat(3);
	check_message("\"0\":256,\"1\":192");
	stats.active_link_bmp = 2;
	enable = "0";
	sample_tick(1);
	repeat(3);
	assert(n->pending && !n->control && n->owned && calls == 1);
	stats.active_link_bmp = 3;
	tick();
	assert(n->pending && calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
	tick();
	assert(!n->pending && !n->owned);
	puts("PASS SmartHaul defaults: .3 missing -> on, .4 saved off, factory reset, stable pair, invalid data, disable and delayed recovery");
}

static void activity(int mask)
{
	int i;
	stats.active_link_bmp = mask;
	for (i = 0; i < info->no_of_mlo_scb; i++)
		info->msi[i].active_link_map = mask;
}

static struct sh_node *restricted(int count)
{
	struct sh_node *n = setup(count);
	repeat(4);
	assert(calls == 1 && n->limited == 1 << (count-1) && n->owned);
	check_message(count == 2 ? "\"0\":256,\"1\":192" :
		"\"0\":256,\"1\":256,\"2\":192");
	activity(n->limited);
	return n;
}

static void rescue(void)
{
	struct sh_node *n;
	uint8 masks[SH_LINKS];
	int count;
	for (count = 2; count <= 3; count++) {
		n = restricted(count);
		tick();
		assert(!n->control && n->reopen && n->pending && calls == 2);
		assert(last == SH_ALL(count) && !sh_masks(n,1,masks));
		check_message(count == 2 ? "\"0\":256,\"1\":256" :
			"\"0\":256,\"1\":256,\"2\":256");
		repeat(6);
		assert(calls == 2 && !n->owned && !n->pending && !n->control);
	}
	/* The only active radio is a full one: no exceptional write. */
	n = restricted(2);
	activity(1);
	repeat(4);
	assert(n->pending && !n->reopen && calls == 1);
	/* Coherent activity alone never overrides other identity checks. */
	n = restricted(2);
	info->msi[1].active_link_map = 3;
	tick();
	info->msi[1].active_link_map = 2;
	info->msi[1].assoc_linkid_bmp = 2;
	tick();
	info->msi[1].assoc_linkid_bmp = 3;
	info->msi[0].aid++;
	tick();
	info->msi[0].aid--;
	stations[1].peer_mld.octet[5]++;
	tick();
	stations[1].peer_mld.octet[5]--;
	stations[1].aid++;
	tick();
	stations[1].aid--;
	info->msi[0].ea.octet[5]++;
	stations[1].ea = info->msi[0].ea;
	tick();
	info->msi[0].ea.octet[5]--;
	stations[1].ea = info->msi[0].ea;
	info->self_mld_addr.octet[5]++;
	tick();
	info->self_mld_addr.octet[5]--;
	info->mli[0].link_addr.octet[5] += 5;
	tick();
	info->mli[0].link_addr.octet[5] -= 5;
	info->msi[1].peer_mld_addr.octet[5]++;
	tick();
	info->msi[1].peer_mld_addr.octet[5]--;
	info->msi[1].ttlm[1] = SH_LIMIT;
	tick();
	info->msi[1].ttlm[1] = SH_FULL;
	info->no_of_mlo_scb = 1;
	tick();
	info->no_of_mlo_scb = 3;
	info->len += sizeof(*info->msi);
	info->msi[2] = info->msi[0];
	info->msi[2].scb_link_id = 2;
	tick();
	info->no_of_mlo_scb = 2;
	info->len -= sizeof(*info->msi);
	fail_scb = 1;
	tick();
	fail_scb = 0;
	event(2,FIRST,U1 "," U0,1);
	repeat(3);
	assert(n->pending && !n->control && !n->reopen && calls == 1);
	assert(accept(cfgfd,NULL,NULL) < 0 && errno == EAGAIN);
	/* Failure is not an acknowledgement. Respect the backoff before
	 * retrying CAP; after a successful CAP call retry only the IPC. */
	n = restricted(2);
	fail_cap = 1;
	tick();
	assert(n->wait == 2 && n->pending && calls == 2);
	fail_cap = 0;
	repeat(2);
	assert(calls == 2);
	tick();
	assert(calls == 3 && last == 3 && n->pending);
	check_message("\"0\":256,\"1\":256");
	tick();
	assert(!n->pending && !n->owned);
	n = restricted(2);
	close(cfgfd);
	enable = "0";
	sample_tick(1);
	assert(n->pending && n->retry_re && !n->requested && calls == 2 && last == 3);
	cfgfd = listen_cfg();
	repeat(2);
	assert(accept(cfgfd,NULL,NULL) < 0 && errno == EAGAIN);
	tick();
	check_message("\"0\":256,\"1\":256");
	repeat(6);
	assert(calls == 2 && !n->pending && !n->owned && !n->retry_re);
	puts("PASS SmartHaul recovery: only surviving restricted link, identity checks, CAP backoff, IPC-only retry");
}

static void policy(void)
{
	struct sh_node *n = setup(3);
	struct sh_config c = sh_configure();
	uint8 masks[SH_LINKS];
	int next = 0;
	enable = NULL;
	repeat(5);
	check_observation();
	assert(!calls && n->control);
	enable = "01";
	assert(!sh_configure().enabled);
	enable = "1";
	pause_algo = "1";
	assert(!sh_configure().enabled);
	pause_algo = NULL;
	mode = "0";
	assert(!sh_configure().enabled);
	mode = NULL;
	disable_band = "2";
	assert(!sh_configure().enabled);
	disable_band = NULL;
	assert(!sh_masks(n,0,masks) && !sh_masks(n,8,masks));
	assert(sh_score(n,&c,&next)>0 && next == 3); /* worst, not first */
	repeat(2);
	assert(!calls && n->hits == 2);
	tick();
	assert(calls == 1 && last == 3 && n->requested == 3 && n->owned);
	check_message("\"0\":256,\"1\":256,\"2\":192");
	repeat(c.cooldown);
	assert(calls == 1 && !n->wait);
	pause_algo = "1";
	tick();
	assert(calls == 2 && last == 7 && n->pending);
	check_message("\"0\":256,\"1\":256,\"2\":256");
	tick();
	assert(!n->owned && !n->pending);
	n = setup(2);
	tick();
	assert(n->link[1].retry < 0 && !n->hits);
	repeat(3);
	assert(calls == 1 && last == 1);
	check_message("\"0\":256,\"1\":192");
	/* The only full link deteriorates and its alternative recovers.
	 * Never move from FF/F0 to F0/F0. */
	cca[0].stats[0].acc_ccastats[CCASTATS_TXOP] = 200000;
	cca[1].stats[0].acc_ccastats[CCASTATS_TXOP] = 900000;
	stats.rssi_perlink[1].rssi_window[0] = -55;
	repeat(3);
	assert(calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
	n = setup(2);
	mode = "1";
	c = sh_configure();
	c.anchor = 1;
	repeat(2);
	assert(!sh_score(n,&c,&next));
	assert(!calls);
}

static void invalid(void)
{
	struct sh_node *n = setup(2);
	repeat(3);
	assert(n->hits == 2);
	stations[1].tx_pkts_total = 0;
	tick();
	assert(!n->hits && n->link[1].retry == -1);
	stats.tx_pkts[0] = 0;
	tick();
	assert(!n->hits);
	fail_sta = 1;
	repeat(4);
	assert(!calls && n->link[1].retry == -1);
	fail_sta = 0;
	fail_scb = 1;
	tick();
	assert(!n->link[1].rssi && !n->hits);
	fail_scb = 0;
	cca[1].count = 0;
	repeat(4);
	assert(n->link[1].txop == -1 && !calls);
	cca[1].count = 1;
	stats.rssi_perlink[1].rssi_window_sz = 0;
	tick();
	assert(!n->link[1].rssi);
	stats.rssi_perlink[1].rssi_window_sz = 1;
	stats.active_link_bmp = 1;
	repeat(4);
	assert(!calls);
	stats.active_link_bmp = 3;
	repeat(4);
	assert(calls == 1 && last == 1);
	check_message("\"0\":256,\"1\":192");
	fail_sta = 1;
	tick();
	assert(calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
}

static void topology(void)
{
	struct sh_node *n = setup(3);
	event(2,FIRST,U1 "," U2,1);
	repeat(6);
	assert(!calls && !n->control && n->count == 2 && n->link[0].id == 1);
	event(1,FIRST,U2 "," U1 "," U0,2);
	repeat(5);
	assert(!calls && !n->control && n->link[0].id == 0);
	event(2,FIRST,ALL,1);
	tick();
	assert(!n->control);
	event(2,FIRST,ALL,0);
	info->mli[1].link_id = 4;
	repeat(5);
	assert(!n->control && !calls);
	info->mli[1].link_id = 1;
	primary = "wl0.1";
	tick();
	assert(!n->control);
	primary = "wl0";
	info->msi[1].active_link_map = 3;
	tick();
	assert(!n->control);
	info->msi[1].active_link_map = 7;
	info->msi[1].ttlm[0] = SH_LIMIT;
	repeat(5);
	assert(!calls && n->link[1].tid == -1);
	event(2,FIRST,"",0);
	tick();
	assert(!n->control && !n->count);
	event(3,"02:00:00:00:bb:AF","",0);
	assert(!n->present);
}

static void recovery(void)
{
	struct sh_node *n = setup(2);
	fail_cap = 1;
	repeat(4);
	assert(calls == 1 && !n->requested && !n->owned && n->wait == 2);
	assert(accept(cfgfd,NULL,NULL)<0 && errno == EAGAIN);
	fail_cap = 0;
	repeat(5);
	assert(calls == 2 && n->owned);
	check_message("\"0\":256,\"1\":192");
	event(3,FIRST,"",0);
	assert(!n->present && calls == 3 && last == 3);
	check_message("\"0\":256,\"1\":256");
	n = setup(2);
	close(cfgfd);
	repeat(4);
	assert(calls == 2 && last == 3 && !n->requested && n->pending);
	cfgfd = listen_cfg();
	enable = "0";
	repeat(3);
	assert(calls == 3 && n->pending);
	check_message("\"0\":256,\"1\":256");
	tick();
	assert(!n->owned && !n->pending);
}

static void changes(void)
{
	struct sh_node *n = setup(2);
	struct sh_config c = sh_configure();
	repeat(4);
	check_message("\"0\":256,\"1\":192");
	/* Repeated reports are harmless. A changed order or active subset
	 * must freeze requests, even if a restore is pending. */
	event(2,FIRST,BOTH,0);
	tick();
	assert(n->owned && !n->pending);
	event(2,FIRST,U1 "," U0,1);
	repeat(2);
	assert(!n->control && n->pending && calls == 1);
	event(2,FIRST,BOTH,0);
	stats.active_link_bmp = 1;
	tick();
	assert(!n->control && n->pending && calls == 1);
	stats.active_link_bmp = 3;
	tick();
	assert(n->control && n->pending && calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
	n = setup(2);
	repeat(2);
	sh_tick(&c,0); /* identical CCA timestamp */
	assert(n->link[0].txop < 0 && !n->hits);
	repeat(3);
	assert(calls == 1);
	check_message("\"0\":256,\"1\":192");
	repeat(SH_RECHECK / 2);
	assert(calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
	/* Short reprobe cooldown (2) + 3 confirmations re-narrows and advances backoff_level */
	repeat(SH_REPROBE_COOLDOWN + 3);
	assert(calls == 3 && last == 1 && n->backoff_level == 1);
	check_message("\"0\":256,\"1\":192");
	n = setup(2);
	repeat(4);
	check_message("\"0\":256,\"1\":192");
	sh_stop(SIGTERM);
	assert(!sh_request(n,1,&c));
	sh_release(n);
	assert(calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
	n = setup(2);
	/* Missing peer, truncated INFO and invalid RSSI span must not steer. */
	info->no_of_mlo_scb = 1;
	repeat(4);
	assert(!n->control && !calls);
	info->no_of_mlo_scb = 2;
	info->len--;
	tick();
	assert(!n->count);
	info->len++;
	stats.rssi_perlink[0].rssi_window_sz = 5;
	tick();
	assert(!n->link[0].rssi);
	/* Never alias a second node onto the same MLD. */
	event(1,"02:00:00:00:BB:B0",BOTH,0);
	stats.rssi_perlink[0].rssi_window_sz = 1;
	repeat(5);
	assert(!calls && !n->control);
}

static void exhaustion(void)
{
	struct sh_node *n = setup(2);
	struct sh_config c = sh_configure();
	struct sh_link *l = &n->link[0];
	struct sh_counts old, now;
	int i, next = 0;
	repeat(2);
	assert(sh_healthy(l,&c));
	old = l->prev;
	now = old;
	now.timestamp++;
	now.sampled+=1000;
	now.rx += 100;
	now.exhausted += 32;
	assert(sh_delta(l,now) && l->exhausted == 100 && l->retry < 0);
	assert(!sh_healthy(l,&c) && !sh_score(n,&c,&next));
	l->prev = old;
	now = old;
	now.timestamp++;
	now.sampled+=1000;
	now.rx += 100;
	now.success += 31;
	now.exhausted++;
	now.retries++;
	assert(sh_delta(l,now) && l->exhausted == 3 && l->retry == 3);
	assert(!sh_healthy(l,&c));
	l->prev = old;
	now.success++;
	assert(sh_delta(l,now) && sh_healthy(l,&c));
	l->prev = old;
	now.success = old.success + 95;
	now.exhausted = old.exhausted + 5;
	assert(sh_delta(l,now) && !sh_healthy(l,&c));
	l->prev = old;
	now.success = old.success + 96;
	now.exhausted = old.exhausted + 4;
	assert(sh_delta(l,now) && sh_healthy(l,&c));
	l->prev = old;
	now.retries = old.retries + 34;
	assert(sh_delta(l,now) && l->retry == 25 && !sh_healthy(l,&c));
	/* Extreme exhaustion can identify a bad link independently of retry. */
	n = setup(2);
	repeat(2);
	n->link[1] = n->link[0];
	n->link[1].successes = 0;
	n->link[1].traffic = 0;
	n->link[1].exhausted = 100;
	n->link[1].retry = -1;
	assert(sh_score(n,&c,&next)>0 && next == 1);
	/* Even with RSSI and TXOP unchanged, a rising exhaust or retry
	 * fraction independently retires a previously healthy anchor. */
	for (i = 0; i < 2; i++) {
		int j;
		n = setup(2);
		repeat(4);
		check_message("\"0\":256,\"1\":192");
		for (j = 0; j < c.hits; j++) {
			stations[0].tx_pkts_retry_exhausted += i ? 0 : 6;
			stations[0].tx_pkts_retries += i ? 40 : 1;
			tick();
		}
		assert(n->pending && calls == 2 && last == 3);
		check_message("\"0\":256,\"1\":256");
	}
}

static void lifecycle(void)
{
	pid_t pid;
	int i, fd, status;
	struct sockaddr_un a = {.sun_family=AF_UNIX, .sun_path=SH_SOCKET};
	setup(2);
	memset(nodes,0,sizeof(nodes));
	unlink(SH_STATUS);
	pid = fork();
	assert(pid >= 0);
	if (!pid)
		_exit(smarthaul_main());
	for (i = 0; i < 100 && access(SH_STATUS,F_OK); i++) usleep(10000);
	fd = socket(AF_UNIX,SOCK_STREAM,0);
	assert(fd >= 0 && !connect(fd,(void *)&a,sizeof(a)));
	assert(write(fd,"{\"CFG\":",7)==7);
	usleep(20000);
	{
		const char *rest = "{\"eid\":1,\"re_mac\":\"" FIRST "\",\"device_info\":{\"mld_mac\":\""
			MLD "\",\"map_unit\":0,\"mlo_link_info\":{" BOTH "}}}}";
		assert(write(fd,rest,strlen(rest))==(ssize_t)strlen(rest));
	}
	close(fd);
	for (i = 0; i < 200; i++) {
		char buf[1024] = {0};
		FILE *f = fopen(SH_STATUS,"r");
		assert(f && fread(buf,1,sizeof(buf)-1,f)>0);
		fclose(f);
		if (strstr(buf,"\"control\":1")) break;
		usleep(10000);
	}
	assert(!kill(pid,SIGTERM) && waitpid(pid,&status,0)==pid);
	assert(i < 200 && WIFEXITED(status) && !WEXITSTATUS(status));
	assert(access(SH_SOCKET,F_OK) && access(SH_STATUS,F_OK));
}

static struct sh_node *dual(void)
{
	struct sh_node *n = setup(2);
	int i;
	balanced = 1;
	info->mli[0].chspec = 0x7041; /* 6g37/320-2 */
	for (i = 0; i < 2; i++) {
		chanim_stats_t *cs = cca[i].stats;
		cs->acc_ccastats[CCASTATS_TXOP] = (i ? 61 : 95)*10000;
		cs->acc_ccastats[CCASTATS_OBSS] = (i ? 28 : 1)*10000;
		stations[i].srssi = stats.rssi_perlink[i].rssi_window[0] = i ? -38 : -51;
		stations[i].tx_rate = i ? 3266700 : 5444400;
		stations[i].rx_rate = i ? 0 : 5444400;
		stations[i].tx_rspec = WL_RSPEC_ENCODE_EHT | 0x4b;
		stations[i].rx_rspec = WL_RSPEC_ENCODE_HE | 0x2a | (2u << WL_RSPEC_HE_GI_SHIFT);
	}
	return n;
}

static void dual_step(int frames)
{
	struct sh_config config = sh_configure();
	int i;
	flush_async_msi();
	for (i = 0; i < 2; i++) {
		stats.tx_pkts[i] += frames;
		stats.rx_pkts[i] += frames/2;
		stations[i].tx_pkts_total += frames;
		stations[i].rx_ucast_pkts += frames/2;
		stations[i].tx_ucast_bytes += (uint64)frames*1500;
		stations[i].rx_ucast_bytes += (uint64)(frames/2)*1500;
		stations[i].in++;
		cca[i].stats->timestamp += 1000;
	}
	fake_ms += 1000;
	sh_tick(&config,0);
}

static int metric(json_object *o, const char *key)
{
	json_object *v = sh_get(o,key);
	assert(v && json_object_is_type(v,json_type_int));
	return json_object_get_int(v);
}

static void dual_replay(void)
{
	struct sh_node *n = dual();
	json_object *snapshot, *node, *l, *second;
	int i;
	/* The .5 symptom, including two valid CCA readings and only one
	 * bidirectional TID. No trustworthy SCB fallback yet. */
	fail_scb = 1;
	info->msi[0] = info->msi[1];
	info->no_of_mlo_scb = 1;
	stations[0].srssi = 0;
	dual_step(100);
	dual_step(100);
	assert(!calls && !n->control && !n->pending && n->count == 2);
	assert(n->link[0].tid == SH_FULL && n->link[1].tid < 0);
	assert(!n->link[0].rssi && !n->link[1].rssi);
	assert(n->link[0].txop == 95 && n->link[1].txop == 61);
	assert(n->link[0].obss == 1 && n->link[1].obss == 28);
	assert(!strcmp(n->reason,"msi_missing"));

	/* Same channel and masks, MSI now recovered from the second radio,
	 * per-STA measurements available despite missing SCB_STATS. */
	n = dual();
	secondary_info = fail_scb = 1;
	stations[0].tx_ucast_bytes = (uint64)1 << 39;
	dual_step(100);
	dual_step(100);
	stations[0].tx_pkts_retries += 25;
	dual_step(100);
	assert(extra_reads && address_reads && !calls && n->control && n->active < 0);
	assert(n->link[0].rssi == -51 && n->link[1].rssi == -38);
	assert(n->link[0].retry == 20 && n->link[0].tx_bytes == 150000);
	assert(n->link[1].tid == SH_FULL && n->link[1].windows == 2);
	snapshot = json_object_from_file(SH_STATUS);
	assert(snapshot);
	node = json_object_array_get_idx(sh_get(snapshot,"nodes"),0);
	l = json_object_array_get_idx(sh_get(node,"links"),0);
	second = json_object_array_get_idx(sh_get(node,"links"),1);
	assert(metric(l,"channel")==37 && metric(l,"bw")==320);
	assert(metric(second,"channel")==48 && metric(second,"bw")==160);
	assert(metric(l,"tx_kbps")==1200 && metric(l,"rx_kbps")==600 && metric(l,"ms")==1000);
	assert(metric(l,"tx_mcs")==11 && metric(l,"tx_nss")==4 && metric(l,"tx_gi")==800);
	assert(metric(l,"rx_mcs")==10 && metric(l,"rx_nss")==2 && metric(l,"rx_gi")==1600);
	assert(metric(l,"tx_phy")==5444400 && !sh_get(second,"rx_phy") && !sh_get(second,"rx_gi"));
	assert(metric(l,"tx_pkts")==100 && metric(l,"rx_pkts")==50 && metric(l,"successes")==100);
	assert(metric(l,"retries")==25 && metric(l,"drops")==0 && metric(l,"tid_ul")==255);
	assert(!strcmp(json_object_get_string(sh_get(l,"stats_src")), "sta"));
	assert(!strcmp(json_object_get_string(sh_get(l,"rssi_src")), "sta"));
	assert(metric(node,"assoc")==3 && !sh_get(node,"active"));
	if (getenv("BT10_SHOW_REPLAY")) puts(json_object_to_json_string_ext(snapshot,JSON_C_TO_STRING_PLAIN));
	json_object_put(snapshot);
	dual_step(3);
	assert(n->control && n->link[1].retry < 0 && n->link[0].rssi == -51 && !calls);
	stations[0].tx_ucast_bytes = 0;
	dual_step(100);
	assert(!n->link[0].ms && n->link[0].retry < 0 && !n->link[0].windows);
	by_link = 1; fail_scb = 0;
	dual_step(100);
	assert(n->control && n->active == 3 && !n->link[0].ms);
	dual_step(100);
	assert(n->link[0].ms == 1000 && !strcmp(n->link[0].rssi_src,"scb"));

	/* Steering is possible only with every supplementary identity
	 * independently confirmed, including its live station counters. */
	n = setup(2);
	secondary_info = fail_scb = 1;
	stations[0].srssi = -51;
	stations[1].srssi = -82;
	stations[1].flags = WL_STA_ASSOC | WL_STA_AUTHO;
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason, "no_sta"));
	stations[1].flags |= WL_STA_SCBSTATS;
	repeat(4);
	assert(n->control && calls == 1 && last == 1);
	check_message("\"0\":256,\"1\":192");
	n = setup(2);
	secondary_info = 1;
	memset(&stations[1].peer_mld, 0, sizeof(stations[1].peer_mld));
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"sta_unverified"));
	for (i = 2; i <= 4; i++) {
		n = setup(2);
		secondary_info = i;
		repeat(6);
		assert(!n->control && !calls && n->link[1].tid < 0);
	}
	n = dual();
	wrong_scb = 1; repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"scb_peer") && address_reads);
	wrong_scb = 0; stats.len--; repeat(4);
	assert(!n->control && !strcmp(n->reason,"scb_length") && !calls);
	stats.len++; stats.ver = 1; repeat(4);
	assert(!n->control && !strcmp(n->reason,"scb_version") && !calls);
	stats.ver = WL_SCB_MLO_STATS_VER_2;
	stats.active_link_bmp = 0;
	info->msi[0].ttlm[0]=SH_LIMIT;
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"bitmap"));
	assert(n->link[1].tid_ul == SH_LIMIT && n->link[1].tid_dl == SH_FULL && n->link[1].tid < 0);
	activity(3);
	info->mli[1].bsscfg_unit = 1;
	repeat(4);
	assert(!n->control && !calls && n->link[1].bss == 1);
	info->mli[1].bsscfg_unit = 0;
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"tid"));
	n = dual();
	fail_scb = 1;
	stations[1].srssi = 0;
	stations[1].rssi[0] = -37; stations[1].rssi[1] = -39;
	repeat(3);
	assert(n->link[1].rssi == -38 && n->link[1].tid == SH_FULL);
	memset(stations[1].rssi,0,sizeof(stations[1].rssi));
	stations[1].rx_lastpkt_rssi[1] = -43;
	repeat(3);
	assert(n->link[1].rssi == -43 && !strcmp(n->link[1].rssi_src,"last") && !n->hits);
	stations[1].peer_mld.octet[4]++;
	repeat(4);
	assert(!n->control && !n->link[1].rssi && !calls);
	n = dual();
	info->msi[1].ea = info->msi[0].ea;
	stations[0].ea = info->msi[1].ea;
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"duplicate"));
	puts("PASS SmartHaul dual BSS/SCB recovery, station fallback, RSSI, per-link counters, MCS/NSS/GI, TID and identity");
}

static void daemon_sample(const char *group, int rtt, int dt, long long stamp)
{
	FILE *f = fopen(SH_BH_STATUS,"w");
	assert(f && !fchmod(fileno(f),0600));
	fprintf(f,"uptime_ms=%lld ports=1\ndown dev=wds0.1 links=2 group=%s state=observing rtt_us=%d dt_ms=%d\n",
		stamp,group,rtt,dt);
	assert(!fclose(f));
}

static void consistency(void)
{
	const char *group="d02000000bbaf-02000000cc22-3";
	struct sh_node *n = setup(2);
	int i;
	/* Every bad candidate window is interrupted by an unstable anchor. */
	for (i = 0; i < 8; i++) {
		stats.rssi_perlink[0].rssi_window[0] = i&1 ? -55 : -74;
		tick();
	}
	assert(n->link[0].stability < 60 && !n->hits && !calls);
	n=setup(2);
	stations[0].tx_rate=100000;
	for (i=0;i<8;i++) {
		stations[0].tx_ucast_bytes += 6250000;
		stations[1].tx_ucast_bytes += 6250000;
		tick();
	}
	assert(n->link[0].mean_tx == 50000 && !calls && !n->hits);
	n=setup(2);
	daemon_sample("d02000000bbaf-02000000cc33-3",5000,2000,fake_ms);
	tick();
	assert(!n->rtt_us);
	daemon_sample(group,5000,0,fake_ms);
	tick();
	assert(!n->rtt_us);
	daemon_sample(group,5000,2000,fake_ms+9999);
	tick();
	assert(!n->rtt_us);
	daemon_sample(group,4000,2000,fake_ms);
	tick();
	assert(calls==1 && n->base_rtt==4000);
	check_message("\"0\":256,\"1\":192");
	daemon_sample(group,20000,2000,fake_ms);
	tick();
	tick();
	assert(n->slow==1 && calls==1);
	daemon_sample(group,21000,2000,fake_ms);
	tick();
	assert(n->pending && calls==2 && last==3);
	check_message("\"0\":256,\"1\":256");
	sh_delay(n,fake_ms+7000);
	assert(!n->rtt_us);
	unlink(SH_BH_STATUS);
	puts("PASS SmartHaul rolling confidence, headroom and same-peer RTT reversal, stale and repeated RTT suppression");
}

/* Synthetic replay of the .6 field report. */
static void capture(const char *name, unsigned map_a, unsigned map_b, int mode, int load)
{
	struct sh_node *n = dual();
	json_object *obs, *node, *six, *five;
	int i;
	fail_scb = 1;
	info->msi[1].ea = stations[0].ea = stats.mld_addr;
	info->msi[1].assoc_linkid_bmp = map_a;
	info->msi[1].active_link_map = map_b;
	stations[0].srssi = -53;
	stations[0].tx_rate = stations[0].rx_rate = 5188230;
	stations[0].tx_rspec = EHT_RSPEC(6, 4) | WL_RSPEC_BW_320MHZ |
						EHT_GI_TO_RSPEC(WL_RSPEC_EHT_2x_LTF_GI_0_8us);
	stations[0].rx_rspec = EHT_RSPEC(8, 3) | WL_RSPEC_BW_320MHZ |
						EHT_GI_TO_RSPEC(WL_RSPEC_EHT_2x_LTF_GI_0_8us);
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 10000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 280000;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 970000;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 630000;
	switch (mode) {
	case 0: /* Driver returns no matching link 1 record. */
		info->msi[0] = info->msi[1];
		info->no_of_mlo_scb = 1;
		break;
	case 1: /* Link 1 associates with a different MLD. */
		info->msi[0].peer_mld_addr.octet[5]++;
		break;
	case 2: /* Secondary INFO has a different local MLD, cannot be merged. */
	case 3: /* Secondary INFO does not match local BSS. */
	case 4: /* Secondary MSI is not for the same peer. */
		secondary_info = mode;
		break;
	case 5: /* Complete primary INFO, STAs confirmed independently. */
		break;
	case 6: /* MSI is present but sta_info peer identity disagrees. */
		stations[1].peer_mld.octet[5]++;
		break;
	case 7: /* Valid group SCB, only one active link. */
	case 8: /* Incompatible SCB response. */
		fail_scb = 0;
		if (mode == 7) stats.active_link_bmp = 1;
		else stats.ver = 1;
		info->msi[0].peer_mld_addr.octet[5]++;
		break;
	case 9: /* Secondary INFO is valid and independently confirmed. */
		secondary_info = 1;
		break;
	}
	for(i=0; i<4; i++) dual_step(load);
	assert(!calls && !n->pending && !n->wait && !n->hits);
	obs = json_object_from_file(SH_STATUS);
	assert(obs && metric(obs,"enabled")==1);
	node = json_object_array_get_idx(sh_get(obs,"nodes"),0);
	six = json_object_array_get_idx(sh_get(node,"links"),0);
	five = json_object_array_get_idx(sh_get(node,"links"),1);
	assert(metric(six,"channel")==37 && metric(six,"bw")==320 && metric(six,"txop")==97);
	assert(metric(five,"channel")==48 && metric(five,"bw")==160 && metric(five,"txop")==63);
	assert(metric(six,"obss")==1 && metric(five,"obss")==28);
	assert(metric(six,"tx_mcs")==6 && metric(six,"tx_nss")==4 && metric(six,"tx_gi")==800);
	assert(metric(six,"rx_mcs")==8 && metric(six,"rx_nss")==3 && metric(six,"rx_gi")==800);
	if (mode <= 4) {
		const char *why = mode == 2 || mode == 3 ? "bss_mismatch" : "msi_missing";
		assert(!n->control && !strcmp(n->reason,why));
		assert(!sh_get(node,"active") && !sh_get(node,"assoc"));
		assert(!strcmp(n->link[0].reason,"bitmap") && !strcmp(n->link[1].reason,why));
		assert((metric(six,"assoc") & 1) && (metric(six,"active") & 1));
		assert(!strcmp(n->link[0].rssi_src,"sta") && metric(six,"rssi")==-53);
		assert(metric(six,"tid_ul")==255 && metric(six,"tid_dl")==255 && !sh_get(six,"requested"));
		assert(metric(six,"tx_phy")==5188230 && metric(six,"rx_phy")==5188230);
		if (!load) assert(metric(six,"tx_kbps")==0 && metric(six,"rx_kbps")==0 && !metric(six,"windows"));
		assert(!sh_get(five,"sta") && !sh_get(five,"active") && !sh_get(five,"assoc"));
		assert(!sh_get(five,"tid_ul") && !sh_get(five,"tid_dl") && !sh_get(five,"rssi"));
		assert(extra_reads==4 && !address_reads);
	} else if (mode==5 || mode==9) {
		assert(n->control && !strcmp(n->reason,"no_scb") && metric(node,"assoc")==3);
		assert(metric(five,"tid_dl")==255 && metric(five,"rssi")==-38);
		assert(!metric(five,"windows") && !sh_get(five,"rx_phy"));
	} else if (mode==6) {
		assert(!n->control && !strcmp(n->reason,"sta_conflict"));
		assert(metric(five,"tid_dl")==255 && metric(five,"active")==3 && !sh_get(five,"rssi"));
	} else if (mode==7) {
		assert(!n->control && !strcmp(n->reason,"bitmap") && metric(node,"active")==1);
	} else {
		assert(!n->control && !strcmp(n->reason,"scb_version"));
	}
	json_object_object_del(obs,"uptime");
	if (getenv("BT10_SHOW_REPLAY")) printf("{\"case\":\"%s\",\"writes\":%d,\"sample\":%s}\n",
		name,calls,json_object_to_json_string_ext(obs,JSON_C_TO_STRING_PLAIN));
	json_object_put(obs);
}
static void field_cases(void)
{
	capture("no-5g-msi",1,1,0,0);
	capture("5g-other-mld",1,1,1,0);
	capture("supplement-self-mld",1,1,2,0);
	capture("supplement-bss",1,1,3,0);
	capture("supplement-other-peer",1,1,4,0);
	capture("6g-assoc-all-active-own",3,1,0,0);
	capture("6g-assoc-own-active-all",1,3,0,0);
	capture("load-without-5g-msi",1,1,0,100);
	capture("valid-both-idle",3,3,5,0);
	capture("5g-sta-rejected",3,3,6,0);
	capture("valid-scb-active-one",1,1,7,0);
	capture("wrong-scb-version",1,1,8,0);
	capture("valid-supplement-idle",3,3,9,0);
	unlink(SH_STATUS);
	puts("PASS SmartHaul 13 field replay cases, missing MSI, STA identity, maps, PHY and errors");
}

/* The MLD reported by cfg may be a link EA. Other BSSs may only
 * enumerate the local MLI and set the local bit in their own MSI. */
static struct sh_node *split(int mode)
{
	struct sh_node *n = dual();
	secondary_info = mode;
	fail_scb = 1;
	for (int i=0; i<2; i++) {
		info->msi[1-i].assoc_linkid_bmp = 1u << i;
		info->msi[1-i].active_link_map = 1u << i;
	}
	return n;
}

static void order_cases(void)
{
	struct sh_node *n=setup(2);
	wl_mlo_link_info_v1_t item=info->mli[0];
	struct bt10_mlo_group g;
	char *bad[]={"wl0",NULL,NULL};
	assert(!bt10_mlo_collect(&g,info,primary,bad,&n->report.mld,NULL));
	assert(!bt10_mlo_collect(&g,info,primary,NULL,&n->report.mld,NULL));
	info->mli[0]=info->mli[1]; info->mli[1]=item;
	repeat(4);
	assert(n->control && calls==1 && last==1);
	assert(n->link[0].id==0 && n->link[0].unit==0 && n->link[1].unit==1);
	check_message("\"0\":256,\"1\":192");
	n=setup(2);
	info->mli[1].wlc_unit=3;
	tick();
	assert(!n->count && !n->control && !calls);
	info->mli[1].wlc_unit=0;
	tick();
	assert(!n->count && !n->control);
	info->mli[1].wlc_unit=1;
	info->mli[1].link_id=0;
	tick();
	assert(!n->count && !n->control);
	info->mli[1].link_id=2;
	info->msi[0].scb_link_id=2;
	activity(5);
	info->msi[0].assoc_linkid_bmp=info->msi[1].assoc_linkid_bmp=5;
	repeat(6);
	assert(n->count==2 && !n->control && !calls);
	puts("PASS SmartHaul local MLI order, invalid unit, null device, duplicate and sparse ID guards");
}

static void split_cases(void)
{
	struct sh_node *n;
	json_object *obs,*node,*link;
	for (int i=1; i<=6; i+= i==1 ? 4 : 1) {
		n = split(i);
		n->report.mld = info->msi[1].ea;
		info->msi[1].peer_mld_addr = info->msi[1].ea;
		dual_step(100);
		dual_step(100);
		assert(n->control && !calls && n->assoc == -1 && n->active == -1);
		assert(n->effective_assoc == 3 && n->effective_active == 3 && !strcmp(n->maps,"local"));
		assert(sh_equal(&n->observed.mld,&stats.mld_addr));
		assert(!strcmp(n->link[1].msi,"secondary") && n->link[1].verified);
		assert(n->link[1].rssi == -38 && n->link[1].tid == SH_FULL);
		obs = json_object_from_file(SH_STATUS);
		node = json_object_array_get_idx(sh_get(obs,"nodes"),0);
		assert(sh_get(node,"reported_mld") && metric(node,"effective_active")==3);
		assert(!sh_get(node,"active") && !sh_get(node,"assoc") && metric(node,"expected")==3);
		if (getenv("BT10_SHOW_REPLAY")) puts(json_object_to_json_string_ext(obs,JSON_C_TO_STRING_PLAIN));
		json_object_put(obs);
		/* An actual CAP write must use the canonical peer, not the EA. */
		balanced=0;
		stations[1].srssi=-82;
		repeat(6);
		assert(calls == 1 && n->owned && last==1);
		check_message("\"0\":256,\"1\":192");
	}
	for (int i=7; i<=8; i++) {
		n = split(i);
		repeat(4);
		assert(!n->control && !calls);
	}
	for (int i=9; i<=10; i++) {
		n=split(i);
		repeat(5);
		assert(!n->control && !calls && !strcmp(n->reason,"msi_conflict"));
		assert(!n->link[1].verified && n->link[1].tid < 0);
	}
	n=split(1);
	info->msi[0].peer_mld_addr=info->msi[0].ea;
	dual_step(100);
	assert(n->control && n->link[1].verified);
	stations[1].aid++;
	repeat(4);
	assert(!n->control && !calls);
	n=split(1);
	n->report.mld=info->msi[1].ea;
	info->msi[1].peer_mld_addr=info->msi[1].ea;
	stations[0].aid++;
	repeat(4);
	assert(!n->control && !calls);
	n=split(1);
	stations[1].peer_mld.octet[4]++;
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"sta_conflict"));
	n=split(1);
	info->msi[0].active_link_map=1;
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"bitmap"));
	n=split(1);
	info->msi[0].active_link_map=3;
	repeat(4);
	assert(!n->control && !calls);
	n=split(1);
	fail_scb=0;
	stats.active_link_bmp=1;
	repeat(4);
	assert(!n->control && !n->reopen && !calls);
	n=split(1);
	info->msi[0].ttlm[0]=SH_LIMIT;
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"tid"));
	n=split(1);
	n->report.mld=info->msi[1].ea;
	event(1,"02:00:00:00:BB:B0",BOTH,0);
	repeat(4);
	assert(!n->control && !calls && !strcmp(n->reason,"duplicate"));
	/* Missing MSI on 5 GHz: a unique independent STA is observation only.
	 * A second match, overflow, bad MLD, or invalid AID loses even that. */
	n=split(0);
	info->msi[0]=info->msi[1];
	info->no_of_mlo_scb=1;
	scan=1;
	dual_step(100);
	dual_step(100);
	assert(!n->control && !calls && n->link[1].rssi == -38 && n->link[1].tid < 0);
	obs=json_object_from_file(SH_STATUS);
	node=json_object_array_get_idx(sh_get(obs,"nodes"),0);
	link=json_object_array_get_idx(sh_get(node,"links"),1);
	assert(metric(link,"verified")==1 && metric(link,"tx_kbps")==1200);
	assert(!sh_get(link,"active") && !sh_get(link,"tid_ul") && !sh_get(link,"requested"));
	json_object_put(obs);
	scan=2;
	tick();
	assert(!n->control && !n->link[1].rssi);
	scan=16;
	tick();
	assert(!n->control && !n->link[1].rssi);
	scan=1;
	stations[1].aid=0;
	tick();
	assert(!n->control && !n->link[1].rssi);
	stations[1].aid=12;
	stations[1].peer_mld.octet[5]++;
	tick();
	assert(!n->control && !n->link[1].rssi);
	/* A group SCB can be returned on the auxiliary BSS even when
	 * the primary lacks an MSI for the second station. */
	fail_scb=0;
	by_link=2;
	tick();
	assert(!n->control && n->active==3 && !strcmp(n->scb,"ok") && !calls);
	puts("PASS SmartHaul split BSS, single-MLI, MLD aliases, bounded STA-only observation and negatives");
}

static void partial_recovery(void)
{
	struct sh_node *n=split(1);
	n->report.mld=info->msi[1].ea;
	info->msi[1].peer_mld_addr=info->msi[1].ea;
	balanced=0;
	stations[1].srssi=-82;
	repeat(4);
	assert(n->owned && calls==1 && last==1);
	check_message("\"0\":256,\"1\":192");
	stations[0].flags &= ~WL_STA_SCBSTATS;
	stations[1].aid++;
	repeat(3);
	assert(n->pending && !n->control && calls==1);
	stations[1].aid--;
	tick();
	assert(calls==2 && last==3 && n->pending && n->link[0].verified);
	check_message("\"0\":256,\"1\":256");
	tick();
	assert(!n->owned && !n->pending);
	repeat(5);
	assert(!n->control && calls==2);

	n=setup(2);
	close(cfgfd);
	fail_rollback=1;
	repeat(4);
	assert(n->owned && n->limited==2 && !n->requested && n->pending && calls==2);
	cfgfd=listen_cfg();
	activity(2);
	stations[1].peer_mld.octet[4]++;
	repeat(3);
	assert(!n->reopen && calls==2);
	stations[1].peer_mld.octet[4]--;
	memset(info->msi[0].ttlm,SH_FULL,2);
	tick();
	assert(!n->reopen && calls==2);
	memset(info->msi[0].ttlm,SH_LIMIT,2);
	tick();
	assert(n->reopen && calls==3 && last==3);
	check_message("\"0\":256,\"1\":256");
	tick();
	assert(!n->owned && !n->pending && !n->control);
	puts("PASS SmartHaul owned restore during stats loss and IPC plus CAP rollback failure");
}

static void tail_sample(int us, int tail)
{
	FILE *f=fopen(SH_BH_STATUS,"w");
	assert(f && !fchmod(fileno(f),0600));
	fprintf(f,"uptime_ms=%lld ports=2\nnode mac=02000000bbaf rtt_us=900000\n",fake_ms);
	for (int i=0;i<2;i++)
		fprintf(f,"down dev=wds%d.1 links=2 group=d02000000bbaf-02000000cc22-3 "
			"state=observing rtt_us=%d dt_ms=2000 active_mask=3 rtt_p95_us=%d rtt_n=9\n",i,us,tail);
	assert(!fclose(f));
	tick();
}

static void load_cases(void)
{
	struct sh_node *n=setup(2);
	stations[0].rx_rate=100000;
	for(int i=0;i<7;i++){
		stations[0].rx_ucast_bytes+=5500000;
		stations[1].rx_ucast_bytes+=5500000;
		tick();
	}
	assert(!calls && !n->hits);
	n=setup(2);
	repeat(4);
	assert(calls==1 && n->owned);
	check_message("\"0\":256,\"1\":192");
	stations[0].tx_rate=100000;
	for (int i=0;i<4;i++){
		stations[0].tx_ucast_bytes+=11250000;
		tick();
	}
	assert(calls==2 && last==3);
	check_message("\"0\":256,\"1\":256");
	n=setup(2);
	repeat(4);
	check_message("\"0\":256,\"1\":192");
	memset(info->msi[0].ttlm,SH_FULL,2);
	memset(info->msi[1].ttlm,SH_LIMIT,2);
	repeat(6);
	assert(n->pending && calls==1 && !strcmp(sh_reason(n,&(struct sh_config){0}),"readback"));
	n=setup(2);
	repeat(3);
	tail_sample(4000,6000);
	assert(calls==1 && n->base_tail==6000);
	check_message("\"0\":256,\"1\":192");
	tail_sample(4000,25000);
	tail_sample(4000,25000);
	assert(!n->slow && calls==1);
	tail_sample(8500,25000);
	assert(n->slow==1 && calls==1);
	tick();
	assert(n->slow==1 && calls==1);
	tail_sample(8500,25000);
	assert(calls==2 && last==3);
	check_message("\"0\":256,\"1\":256");
	unlink(SH_BH_STATUS);
	puts("PASS SmartHaul bidirectional load guard, foreign readback, shared RTT tail and deduplication");
}

static struct sh_node *field_seven(int scb, int tid)
{
	struct sh_node *n=setup(3);
	scan=triage=1;
	peer_read=tid;
	scb_case=scb;
	info->msi[2].ea=stations[0].ea=stats.mld_addr;
	info->mli[0].chspec=0x7041;
	for(int i=0; i<3; i++) {
		stations[i].flags|=WL_STA_AUTHO;
		stations[i].srssi=i ? -82 : -53;
		/* Default map is unrelated to a live peer mapping. */
		memset(stations[i].tid_map,SH_FULL,sizeof(stations[i].tid_map));
	}
	return n;
}

static void verify_seven(void)
{
	struct sh_node *n=field_seven(1,0);
	json_object *obs, *node, *five;
	repeat(4);
	assert(!n->control && !calls && peer_calls==4 && n->effective_active==7);
	assert(n->scb_tries==7 && n->scb_zero==7 && !n->scb_foreign);
	assert(!strcmp(n->reason,"tid_missing") && !strcmp(n->scb,"scb_zero"));
	assert(n->active<0 && n->assoc<0 && n->link[0].tid==SH_FULL);
	for (int i=1;i<3;i++) {
		assert(n->link[i].tid<0 && n->link[i].active<0 && n->link[i].assoc<0);
		assert(n->link[i].verified && n->link[i].rssi==-82);
	}
	obs=json_object_from_file(SH_STATUS);
	node=json_object_array_get_idx(sh_get(obs,"nodes"),0);
	five=json_object_array_get_idx(sh_get(node,"links"),1);
	assert(!sh_get(five,"active") && !sh_get(five,"assoc") && !sh_get(five,"tid"));
	assert(metric(node,"scb_tries")==7 && metric(node,"scb_zero")==7);
	if (getenv("BT10_SHOW_REPLAY")) puts(json_object_to_json_string_ext(obs,JSON_C_TO_STRING_PLAIN));
	json_object_put(obs);
	primary=NULL;
	tick();
	assert(!n->count && !n->scb_tries && !n->scb_zero && !n->scb);
	/* The primary returns zeros for MLD. Only the previously untried
	 * primary query by the 2.4 GHz EA returns a genuine MLD. */
	n=field_seven(2,1);
	repeat(4);
	assert(n->scb_exact==1 && n->scb_zero==6 && n->scb_tries==7);
	assert(n->control && n->active==7 && n->owned && calls==1 && last==3);
	assert(!strcmp(n->link[2].tid_src,"peer") && n->link[2].active<0);
	check_message("\"0\":256,\"1\":256,\"2\":192");
	tick();
	assert(n->link[2].tid==SH_LIMIT && !n->pending);
	peer_read=0;
	repeat(2);
	assert(n->pending && n->owned && !n->control && calls==1);
	peer_read=1;
	tick();
	assert(calls==2 && last==7);
	check_message("\"0\":256,\"1\":256,\"2\":256");
	n=field_seven(4,1);
	repeat(4);
	assert(n->control && n->scb_alias==7 && !n->scb_exact && calls==1);
	check_message("\"0\":256,\"1\":256,\"2\":192");
	n=field_seven(2,1);
	repeat(2);
	assert(n->link[0].ms && n->hits==1);
	scb_case=4;
	tick();
	assert(!n->link[0].ms && !n->hits && !calls);
	n=field_seven(7,1);
	tick();
	assert(n->control && n->scb_bad==3 && n->scb_io==2 && n->scb_exact==2);
	for (int i=2;i<=12;i++) {
		n=field_seven(1,i);
		repeat(5);
		assert(!n->control && !calls && !n->owned && peer_calls==5);
	}
	for (int i=0;i<12;i++) {
		n=field_seven(1,1);
		switch(i) {
		case 0: scb_case=3; break;
		case 1: scb_case=5; break;
		case 2: scb_case=6; break;
		case 3: stations[1].aid++; break;
		case 4: stations[2].flags &= ~WL_STA_AUTHO; break;
		case 5: stations[0].flags &= ~WL_STA_AUTHO; break;
		case 6: stations[1].peer_mld.octet[4]++; break;
		case 7: scan=2; break;
		case 8: scan=16; break;
		case 9: info->msi[2].assoc_linkid_bmp=1; break;
		case 10: info->msi[2].active_link_map=1; break;
		case 11: stations[1].ea=stations[2].ea; break;
		}
		repeat(5);
		assert(!n->control && !calls && !n->owned && !peer_calls);
		if(i==0) assert(n->scb_foreign==1 && n->scb_exact==6 && !strcmp(n->reason,"scb_peer"));
		if(i==1) assert(!strcmp(n->reason,"bitmap"));
		if(i==2) assert(n->scb_local==7 && !strcmp(n->reason,"scb_peer"));
	}
	puts("PASS .7 tri-band MSI gap, MLD/EA lookup, zero/local/alias/foreign SCB, peer TID GET and negative guards");
}

static void sparse_step(int count)
{
	stations[1].tx_pkts_retries+=count;
	dual_step(count);
}

static void sparse_cases(void)
{
	struct sh_node *n=dual();
	struct sh_link *l=&n->link[1];
	json_object *o,*node,*link;
	stats.rssi_perlink[1].rssi_window[0]=-82;
	sparse_step(17);
	sparse_step(17);
	assert(l->sample.successes==17 && l->retry<0 && !l->sample.ready);
	sparse_step(16);
	assert(l->sample.ms==2000 && l->sample.successes==33 && l->retry==50);
	assert(l->ms==1000 && l->successes==16 && l->windows==1 && n->hits==1);
	o=json_object_from_file(SH_STATUS);
	node=json_object_array_get_idx(sh_get(o,"nodes"),0);
	link=json_object_array_get_idx(sh_get(node,"links"),1);
	assert(metric(link,"sample_ms")==2000 && metric(link,"sample_ready")==1);
	assert(metric(link,"sample_frames")==33 && metric(link,"sample_retries")==33);
	assert(metric(link,"ms")==1000 && metric(link,"successes")==16);
	json_object_put(o);
	sparse_step(17);
	assert(n->hits==1 && !l->sample.ready && l->retry<0 && !calls);
	sparse_step(16);
	assert(n->hits==2 && !calls);
	sparse_step(17);
	assert(n->hits==2 && !calls);
	sparse_step(16);
	assert(calls==1 && last==1);
	check_message("\"0\":256,\"1\":192");
	n=dual();
	stats.rssi_perlink[1].rssi_window[0]=-82;
	for(int i=0; i<3; i++) sparse_step(17);
	assert(n->hits==1);
	sparse_step(0);
	assert(!n->hits);
	for(int i=0; i<35; i++) sparse_step(1);
	assert(!n->hits && !calls && n->link[0].sample.successes<10);
	for(int i=0; i<7; i++) {
		n=dual();
		l=&n->link[1];
		sparse_step(17); sparse_step(17);
		switch(i) {
		case 0: stations[1].in=0; break;
		case 1: stations[1].aid++; info->msi[0].aid++; break;
		case 2: stations[1].tx_ucast_bytes=0; break;
		case 3: stations[1].flags &= ~WL_STA_AUTHO; break;
		case 4: fake_ms+=30000; break;
		case 5: fail_scb=1; break;
		case 6: info->self_mld_addr.octet[5]++; break;
		}
		sparse_step(16);
		assert(!l->sample.ms && !l->windows && !l->ms && l->retry<0);
	}
	/* Sparse third radio must not pin a vote forever. */
	n=setup(3);
	for(int i=0;i<4;i++) {
		stations[2].tx_pkts_total=0;
		stations[2].tx_pkts_retry_exhausted=0;
		stations[2].tx_pkts_retries=0;
		tick();
	}
	assert(calls==1 && last==5 && !n->link[2].sample.ready);
	check_message("\"0\":256,\"1\":192,\"2\":256");
	n=dual();
	stats.rssi_perlink[1].rssi_window[0]=-82;
	sparse_step(17);
	sparse_step(17);
	sparse_step(16);
	assert(n->hits==1);
	sparse_step(17);
	fake_ms+=28500;
	sparse_step(16);
	assert(!n->hits && !calls);
	n=setup(2);
	stations[1].flags &= ~WL_STA_AUTHO;
	repeat(6);
	assert(!calls && !n->control && !strcmp(n->reason,"sta_unauthorized"));
	n=setup(2);
	repeat(4);
	check_message("\"0\":256,\"1\":192");
	repeat(2);
	assert(n->owned && calls==1);
	stations[1].in=0;
	repeat(4);
	assert(!n->owned && !n->pending && !n->requested && calls==1);
	/* Reused addresses with a new AID are not a restore target.
	 * Keep the request frozen until the new authorized session proves
	 * a complete all-FF map, even if cfg emits no new event. */
	n=setup(2);
	repeat(4);
	check_message("\"0\":256,\"1\":192");
	stations[1].aid++; info->msi[0].aid++;
	repeat(3);
	assert(n->owned && n->pending && !n->control && calls==1);
	memset(info->msi[0].ttlm,SH_FULL,2);
	activity(1);
	tick();
	assert(n->owned && n->pending && calls==1);
	activity(3);
	stations[1].flags &= ~WL_STA_AUTHO;
	tick();
	assert(n->owned && n->pending && calls==1);
	stations[1].flags |= WL_STA_AUTHO;
	fail_sta=1;
	tick();
	assert(n->owned && n->pending && calls==1);
	fail_sta=0;
	tick();
	assert(!n->owned && !n->pending && !n->control && !n->hits && calls==1);
	assert(!n->link[0].windows && !n->link[0].ms && !n->link[1].sample.ready);
	repeat(2);
	assert(n->control && n->hits==2 && calls==1);
	tick();
	assert(n->owned && calls==2 && last==1);
	check_message("\"0\":256,\"1\":192");
	puts("PASS sparse retry batches, 17+16, 3 independent confirmations, idle, 30 s expiry, reconnect and source resets");
}

static void preserve_parallel(void)
{
	struct sh_node *n=setup(2);
	/* RSSI and CCA alone do not justify concentrating a productive,
	 * low-loss stream onto a different link. */
	balanced=1;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP]=300000;
	for (int i=0;i<8;i++) {
		stations[1].tx_ucast_bytes+=10000000;
		tick();
	}
	assert(n->link[1].mean_tx==80000 && !calls && !n->hits);
	n=setup(2);
	repeat(4);
	check_message("\"0\":256,\"1\":192");
	balanced=1;
	for (int i=0;i<5;i++) {
		stations[1].tx_ucast_bytes+=10000000;
		tick();
	}
	assert(calls==2 && last==3 && !n->owned);
	check_message("\"0\":256,\"1\":256");
	/* Non-reprobe recovery retains full SH_RECHECK/2 open cooldown even if link degrades again. */
	balanced=0;
	repeat(SH_RECHECK/2 - 1);
	assert(!n->owned && !n->hits && calls==2);
	n=setup(2);
	repeat(4);
	check_message("\"0\":256,\"1\":192");
	repeat(SH_RECHECK/2-1);
	assert(n->owned && calls==1);
	tick();
	assert(calls==2 && last==3);
	check_message("\"0\":256,\"1\":256");
	/* Active reprobe uses short observation cooldown (SH_REPROBE_COOLDOWN) before re-voting. */
	repeat(SH_REPROBE_COOLDOWN);
	assert(!n->owned && !n->hits && calls==2);
	repeat(3);
	assert(n->owned && calls==3 && last==1 && n->backoff_level==1);
	check_message("\"0\":256,\"1\":192");
	puts("PASS measured parallel traffic preserved, early recovery under load and dual-link open/reprobe intervals");
}

/* A tri-radio local MLD and a dual-link peer are distinct objects.
 * The third BSSID belongs to the CAP and is absent from the peer report. */
static struct sh_node *pair_on(int radios, int rows)
{
	struct sh_node *n=setup(radios);
	pair_rows=rows;
	event(2,FIRST,BOTH,0);
	info->msi[radios-1].ea=stations[0].ea=stats.mld_addr;
	stats.active_link_bmp=3;
	for (int i=0;i<2;i++) {
		wl_mlo_scb_info_v1_t *p=&info->msi[radios-1-i];
		p->assoc_linkid_bmp=p->active_link_map=3;
		stations[i].srssi=i ? -82 : -53;
	}
	return n;
}

static void paired_cases(void)
{
	struct sh_node *n;
	int failed=0;
	for (int i=0; i<2; i++) {
		n=pair_on(3,1);
		scb_case=8;
		if (i) event(2,FIRST,BOTH ",\"2\":{\"pap_bssid\":\"02:00:00:00:aa:99\"}",0);
		repeat(4);
		fprintf(stderr,"MSI gap, cfg=%d expected=%d verified=%d/%d SCB tries/zero/io=%u/%u/%u reason=%s CAP=%d\n",
			n->report.count,n->expected,n->link[0].verified,n->link[1].verified,
			n->scb_tries,n->scb_zero,n->scb_io,n->reason,calls);
		assert(!n->control && !n->effective_assoc && !calls && !n->owned && !peer_calls);
		assert(n->link[0].verified && !n->link[1].verified && n->count==2);
		assert(n->scb_tries==3 && n->scb_zero==1 && n->scb_io==2);
		if (strcmp(n->reason,"msi_missing")) failed++;
	}
	n=pair_on(3,2);
	wrong_scb=1;
	repeat(4);
	assert(!n->control && !calls && n->scb_foreign);
	fprintf(stderr,"Foreign SCB, cfg=2 reason=%s CAP=%d\n",n->reason,calls);
	if (strcmp(n->reason,"scb_peer")) failed++;
	for (int local=2;local<=3;local++) {
		n=pair_on(local,2);
		repeat(4);
		fprintf(stderr,"Verified pair, local=%d assoc=%d active=%d control=%d reason=%s count=%d CAP=%d\n",
			n->expected,n->effective_assoc,n->effective_active,n->control,
			n->reason ? n->reason : "ok",last_count,calls);
		if (!n->control || !calls) { failed++; continue; }
		assert(n->expected==SH_ALL(local) && n->count==2);
		assert(n->effective_assoc==3 && n->effective_active==3 && n->owned);
		assert(calls==1 && last==1 && last_count==2 && !peer_calls);
		check_message("\"0\":256,\"1\":192}");
		tick();
		assert(!n->pending && n->link[1].tid==SH_LIMIT);
		enable="0";
		tick();
		assert(calls==2 && last==3 && last_count==2);
		check_message("\"0\":256,\"1\":256}");
		tick();
		assert(!n->owned && !n->pending && calls==2);
		fprintf(stderr,"Verified pair, local=%d CAP/RE reopen and readback FF/FF OK\n",n->expected);
	}
	assert(!failed);
	puts("PASS .8 peer 03 on CAP 03/07, incomplete evidence, foreign SCB, two-slot CAP+RE write and restore");
}

static void paired_proofs(void)
{
	struct sh_node *n;
	json_object *obs,*node,*link;
	/* Unknown 5 GHz STA stays unknown. The CAP still reports three
	 * radios. The primary's two-bit mask is diagnostic only. */
	n=pair_on(3,1);
	scb_case=8;
	repeat(4);
	obs=json_object_from_file(SH_STATUS);
	node=json_object_array_get_idx(sh_get(obs,"nodes"),0);
	link=json_object_array_get_idx(sh_get(node,"links"),1);
	assert(metric(node,"expected")==7 && metric(node,"reported_assoc")==3);
	assert(!sh_get(node,"effective_assoc") && !sh_get(node,"effective_active"));
	assert(!strcmp(json_object_get_string(sh_get(link,"lookup")),"no_list"));
	assert(!sh_get(link,"tid") && !metric(link,"verified") && !calls);
	assert(!strcmp(n->link[0].reason,"scb_zero") && !strcmp(n->reason,"msi_missing"));
	if (getenv("BT10_SHOW_REPLAY")) puts(json_object_to_json_string_ext(obs,JSON_C_TO_STRING_PLAIN));
	json_object_put(obs);
	primary=NULL;
	tick();
	assert(!n->reported_assoc && !n->control && !n->count);
	/* A fully proven STA from either list supplies identity only. A
	 * default TID from sta_info cannot authorize a single write. */
	for (int via_auth=0;via_auth<=2;via_auth++) {
		n=pair_on(3,1);
		scan=via_auth==2 ? -1 : !via_auth; /* empty list vs IO error */
		auth_rows=!!via_auth;
		scb_case=8;
		memset(stations[1].tid_map,SH_FULL,sizeof(stations[1].tid_map));
		repeat(5);
		assert(n->effective_assoc==3 && n->effective_active==3 && n->link[1].verified);
		assert(!strcmp(n->link[1].lookup,via_auth ? "auth" : "assoc"));
		assert(!n->control && !calls && peer_calls==5 && !strcmp(n->reason,"tid_missing"));
		assert(n->link[1].active<0 && n->link[1].assoc<0 && n->link[1].tid<0);
		assert(n->link[1].rssi==-82 && n->link[1].windows==3);
		peer_read=1;
		repeat(3);
		assert(n->control && n->owned && last_count==2 && calls==1);
		assert(!strcmp(n->link[1].tid_src,"peer") && n->link[1].tid==SH_FULL);
		check_message("\"0\":256,\"1\":192}");
		tick();
		assert(!n->pending && n->link[1].tid==SH_LIMIT);
		peer_read=0;
		enable="0";
		repeat(3);
		assert(n->pending && !n->control && n->link[1].tid<0 && calls==1);
		peer_read=1;
		tick();
		assert(calls==2 && n->pending && last==3);
		check_message("\"0\":256,\"1\":256}");
		tick();
		assert(!n->owned && !n->pending && calls==2);
	}
	for (int i=2;i<=13;i++) {
		n=pair_on(3,1);
		auth_rows=1;
		peer_read=i;
		repeat(5);
		assert(!n->control && !calls && !n->owned && peer_calls==5);
	}
	for (int i=1;i<=6;i++) {
		n=pair_on(3,2);
		aux_pair=i;
		repeat(2);
		assert(!calls && n->control==(i==1));
		if (i>1) assert(!strcmp(n->reason,"msi_conflict"));
	}
	for (int i=0;i<19;i++) {
		n=pair_on(3,2);
		switch(i) {
		case 0: pair_rows=3; break; /* positive third MSI */
		case 1: auth_third=1; break; /* positive third STA */
		case 2: info->msi[1].ttlm[1]=SH_LIMIT; break;
		case 3: info->msi[1].assoc_linkid_bmp=7; break;
		case 4: stats.active_link_bmp=7; break;
		case 5: activity(1); break; /* one active */
		case 6: event(2,FIRST,ALL,0); break;
		case 7: event(2,FIRST,U1 "," U0,1); break;
		case 8: event(2,FIRST,BOTH,1); break;
		case 9: n->report.bssid[1].octet[5]++; break;
		case 10: stations[1].peer_mld.octet[5]++; break;
		case 11: stations[1].aid++; info->msi[1].aid++; break;
		case 12: stations[0].flags &= ~WL_STA_AUTHO; break;
		case 13: stations[1].flags &= ~WL_STA_AUTHO; break;
		case 14: pair_rows=1; scan=2; auth_rows=1; break;
		case 15: pair_rows=1; auth_rows=16; break;
		case 16: pair_rows=1; auth_rows=2; break;
		case 17: pair_rows=1; auth_rows=1; stations[1].aid++; break;
		case 18: /* Correct sparse association with no encodable ID 1. */
			event(2,FIRST,U0 "," U2,0);
			info->msi[1]=info->msi[0];
			info->msi[1].assoc_linkid_bmp=info->msi[2].assoc_linkid_bmp=5;
			activity(5);
			break;
		}
		repeat(5);
		assert(!n->control && !calls && !n->owned && !peer_calls);
		if (i==0 || i==1) assert(!strcmp(n->reason,"bitmap"));
		if (i==14) assert(!auth_calls[1] && !strcmp(n->link[1].lookup,"ambiguous"));
		if (i==15) assert(!strcmp(n->link[1].lookup,"incomplete"));
		if (i==18) assert(n->effective_assoc==5 && n->count==2 && n->link[1].id==2);
	}
	n=pair_on(3,2);
	repeat(3);
	assert(n->hits==2);
	pair_rows=3;
	tick();
	assert(!n->hits && !n->link[0].ms && !calls && !n->control);
	pair_rows=2;
	tick();
	assert(!n->hits && !n->link[0].ms && !calls && n->control);
	repeat(3);
	assert(n->owned && calls==1);
	check_message("\"0\":256,\"1\":192}");
	pair_rows=1;
	enable="0";
	tick();
	assert(n->pending && !n->control && calls==1 && !strcmp(n->reason,"msi_missing"));
	pair_rows=2;
	tick();
	assert(calls==2 && last==3);
	check_message("\"0\":256,\"1\":256}");
	puts("PASS .8 list lookup, per-peer bilateral readback, sparse IDs, foreign third radio, stale votes and pending recovery");
}

/* A different negotiated membership must never receive the old restore.
 * Distinguish a new fully-open group from a stale or partial report. */
static void paired_owner(void)
{
	int failed=0;
	struct sh_node *n;
	for (int to=2;to<=3;to++) {
		int from=5-to, all=SH_ALL(to);
		n=from==2 ? pair_on(3,2) : setup(3);
		repeat(4);
		assert(n->owned && calls==1 && last_count==from);
		check_message(from==2 ? "\"0\":256,\"1\":192}" : "\"0\":256,\"1\":256,\"2\":192}");
		enable="0";
		pair_rows=to==2 ? 2 : 0;
		activity(all);
		for (int i=0;i<3;i++) {
			info->msi[i].assoc_linkid_bmp=all;
			memset(info->msi[i].ttlm,SH_FULL,2);
		}
		tick(); /* new MSI but stale report */
		assert(!n->control && n->owned && n->pending && calls==1);
		event(2,FIRST,to==2 ? BOTH : ALL,0);
		memset(info->msi[1].ttlm,SH_LIMIT,2);
		tick();
		assert(!n->control && n->owned && calls==1);
		info->msi[1].ttlm[0]=SH_FULL;
		tick();
		assert(!n->control && n->owned && calls==1);
		info->msi[1].ttlm[1]=SH_FULL;
		stations[1].flags &= ~WL_STA_AUTHO;
		tick();
		assert(!n->control && n->owned && calls==1);
		stations[1].flags |= WL_STA_AUTHO;
		stations[1].ea.octet[5]++;
		info->msi[1].ea=stations[1].ea;
		tick();
		assert(!n->control && n->owned && calls==1);
		stations[1].ea.octet[5]--;
		info->msi[1].ea=stations[1].ea;
		info->mli[1].link_addr.octet[5]+=7;
		n->report.bssid[1]=info->mli[1].link_addr;
		tick();
		assert(!n->control && n->owned && calls==1);
		info->mli[1].link_addr.octet[5]-=7;
		n->report.bssid[1]=info->mli[1].link_addr;
		activity(1);
		tick();
		assert(!n->control && n->owned && calls==1);
		activity(all);
		tick();
		fprintf(stderr,"Membership %d->%d after full FF: old owner=%d pending=%d writes=%d\n",
			from,to,n->owned,n->pending,calls);
		assert(calls==1 && !n->control && n->effective_assoc==all);
		if (n->owned || n->pending) { failed++; continue; }
		assert(!n->hits && !n->requested && !n->link[0].ms && !n->link[0].windows);
		enable="1";
		repeat(2);
		assert(n->control && n->hits==2 && calls==1);
		tick();
		assert(n->owned && calls==2 && last_count==to);
		check_message(to==2 ? "\"0\":256,\"1\":192}" : "\"0\":256,\"1\":256,\"2\":192}");
	}
	n=setup(3);
	activity(3);
	repeat(6);
	assert(!n->control && n->effective_assoc==7 && n->effective_active==3 && !calls);
	fprintf(stderr,"Association 07, active 03, reason=%s writes=%d\n",n->reason,calls);
	if (strcmp(n->reason,"partial_active") || strcmp(n->link[2].reason,"partial_active")) failed++;
	assert(!failed);
	puts("PASS .8 membership changes, only verified all-open retirements, fresh votes and partial activity");
}

static void stage2b_smarthaul(void)
{
	struct sh_node *n;
	json_object *obs, *node, *l0, *l1;
	int i, prev_calls, hold_ticks[4] = {0}, hold_idx = 0, cur_hold = 0, was_owned = 0;

	/* 1. [PERF-GAP-02] Real-device parameters:
	 *    6G clean (SNR=30: -62/-92 dBm, 320 MHz, TXOP=88%, ext_busy=2%) +
	 *    5G persistent high external congestion (ext_busy=54% = OBSS 34%+NOCTG 10%+NOPKT 10%, TXOP=42%).
	 *    Passive CCA-gated silent backoff keeps 5G narrowed with 0 blind 0xff opens across 300 cycles! */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = -92;
	cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 880000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	cca[0].stats->acc_ccastats[CCASTATS_NOCTG] = 0;
	cca[0].stats->acc_ccastats[CCASTATS_NOPKT] = 0;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 420000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 340000;
	cca[1].stats->acc_ccastats[CCASTATS_NOCTG] = 100000;
	cca[1].stats->acc_ccastats[CCASTATS_NOPKT] = 100000;
	stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -62; /* SNR=30 */
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -38;

	/* Warm baseline + 3 confirmations -> preventive narrowing on 5G */
	for (i = 0; i < 4; i++) {
		stations[1].tx_pkts_retries += 5;
		dual_step(100);
	}
	assert(calls == 1 && last == 1 && n->owned && n->backoff_level == 0);
	assert(sh_quality(&n->link[0]) > sh_quality(&n->link[1]) + 500);
	check_message("\"0\":256,\"1\":192");

	/* Run 300 continuous cycles (900s) and measure open duty cycle */
	int open_300_obss = 0, steady_open_obss = 0;
	for (i = 0; i < 300; i++) {
		stations[1].tx_pkts_retries += 5;
		dual_step(100);
		if (info->msi[0].ttlm[0] == SH_FULL) open_300_obss++;
	}
	for (i = 0; i < 160; i++) {
		stations[1].tx_pkts_retries += 5;
		dual_step(100);
		if (info->msi[0].ttlm[0] == SH_FULL) steady_open_obss++;
	}
	fprintf(stderr, "PERF-GAP-02 persistent 54%% OBSS: 300-cyc open=%d/300 (%.2f%%), steady open=%d/160 (%.2f%%), backoff=%d, calls=%d\n",
		open_300_obss, open_300_obss * 100.0 / 300.0,
		steady_open_obss, steady_open_obss * 100.0 / 160.0, n->backoff_level, calls);
	assert(open_300_obss == 0 && steady_open_obss == 0 && n->backoff_level == 3 && calls == 1);

	/* 1b. [PERF-GAP-02] Critical gray zone (5G passive CCA falls to ext_busy=38%, TXOP=52%
	 *     requiring active 0xff reprobe, yet active traffic still hits high retry 35% + RSSI -80).
	 *     Verify BOTH first 300 cycles and steady-state open duty cycle <= 10.0%! */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 880000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 520000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 380000;
	cca[1].stats->acc_ccastats[CCASTATS_NOCTG] = 0;
	cca[1].stats->acc_ccastats[CCASTATS_NOPKT] = 0;
	stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -62;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -80;
	for (i = 0; i < 4; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(calls == 1 && last == 1 && n->owned && n->backoff_level == 0);
	check_message("\"0\":256,\"1\":192");
	was_owned = 1;
	cur_hold = 0;
	hold_idx = 0;
	int open_300_gray = 0;
	for (i = 0; i < 300; i++) {
		prev_calls = calls;
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
		if (info->msi[0].ttlm[0] == SH_FULL) open_300_gray++;
		if (calls > prev_calls) {
			check_message(last == 1 ? "\"0\":256,\"1\":192" : "\"0\":256,\"1\":256");
			if (last == 3 && was_owned) {
				if (hold_idx < 4)
					hold_ticks[hold_idx++] = cur_hold + 1;
				was_owned = 0;
				cur_hold = 0;
			} else if (last == 1) {
				was_owned = 1;
				cur_hold = 0;
			}
		} else if (was_owned && n->owned && !n->pending) {
			cur_hold++;
		}
	}
	int steady_open_gray = 0;
	for (i = 0; i < 170; i++) {
		prev_calls = calls;
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
		if (info->msi[0].ttlm[0] == SH_FULL) steady_open_gray++;
		if (calls > prev_calls)
			check_message(last == 1 ? "\"0\":256,\"1\":192" : "\"0\":256,\"1\":256");
	}
	fprintf(stderr, "PERF-GAP-02 gray-zone active reprobe: 300-cyc open=%d/300 (%.2f%%), steady open=%d/170 (%.2f%%), holds=%d/%d/%d/%d, backoff=%d\n",
		open_300_gray, open_300_gray * 100.0 / 300.0,
		steady_open_gray, steady_open_gray * 100.0 / 170.0,
		hold_ticks[0], hold_ticks[1], hold_ticks[2], hold_ticks[3], n->backoff_level);
	assert(hold_idx == 4);
	assert(hold_ticks[0] == 10 && hold_ticks[1] == 20 &&
	       hold_ticks[2] == 40 && hold_ticks[3] == 80);
	assert(n->backoff_level == 3);
	assert(open_300_gray * 10 <= 300);       /* <= 10.0% in first 300 cycles (25/300 = 8.33%) */
	assert(steady_open_gray * 10 <= 170);    /* <= 10.0% in steady state (10/170 = 5.88%) */

	/* 1c. [P1-7] 1-cycle and 2-cycle async MSI ttlm readback delay must preserve
	 *     reprobe_open and advance backoff_level strictly 0 -> 1 -> 2 -> 3! */
	for (int delay = 1; delay <= 2; delay++) {
		n = dual();
		cycle_ms = "3000";
		async_reopen_delay = delay;
		cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
		cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 880000;
		cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
		cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 520000;
		cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 380000;
		stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -62;
		stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -80;
		for (i = 0; i < 4; i++) {
			stations[1].tx_pkts_retries += 60;
			dual_step(100);
		}
		assert(calls == 1 && last == 1 && n->owned && n->backoff_level == 0);
		check_message("\"0\":256,\"1\":192");
		int max_seen = 0;
		for (i = 0; i < 160; i++) {
			prev_calls = calls;
			stations[1].tx_pkts_retries += 60;
			dual_step(100);
			if (calls > prev_calls)
				check_message(last == 1 ? "\"0\":256,\"1\":192" : "\"0\":256,\"1\":256");
			if (n->backoff_level > max_seen) max_seen = n->backoff_level;
		}
		assert(max_seen == 3 && n->backoff_level == 3);
		async_reopen_delay = 0;
	}
	/* Also verify IPC retry_re during reprobe_open preserves reprobe_open & advances backoff_level! */
	{
		n = dual();
		cycle_ms = "3000";
		cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
		cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 880000;
		cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
		cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 520000;
		cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 380000;
		stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -62;
		stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -80;
		for (i = 0; i < 4; i++) {
			stations[1].tx_pkts_retries += 60;
			dual_step(100);
		}
		assert(calls == 1 && last == 1 && n->owned && n->backoff_level == 0);
		check_message("\"0\":256,\"1\":192");
		for (i = 0; i < 9; i++) {
			stations[1].tx_pkts_retries += 60;
			dual_step(100);
		}
		/* Close cfg socket right as reprobe fires -> CAP flips to 0xff, IPC fails -> retry_re=1! */
		close(cfgfd);
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
		assert(n->retry_re == 1 && n->pending == 1 && n->reprobe_open == 1);
		cfgfd = listen_cfg();
		/* Drain retry wait -> IPC succeeds without touching CAP again -> reprobe_open stays 1 -> re-narrows with backoff_level==1! */
		for (i = 0; i < 12 && n->backoff_level == 0; i++) {
			prev_calls = calls;
			stations[1].tx_pkts_retries += 60;
			dual_step(100);
			if (n->requested == 3 && !n->retry_re && n->pending)
				check_message("\"0\":256,\"1\":256");
			if (calls > prev_calls && last == 1)
				check_message("\"0\":256,\"1\":192");
		}
		assert(n->owned && last == 1 && n->backoff_level == 1);
	}

	/* 1d. [P2-10] First reprobe (backoff_level == 0) recovers healthy for 100 cycles:
	 *     reprobe_open must reset so a later new congestion starts at level 0 (10 ticks), NOT level 1! */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 880000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 520000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 380000;
	stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -62;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -80;
	for (i = 0; i < 4; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(calls == 1 && last == 1 && n->backoff_level == 0);
	check_message("\"0\":256,\"1\":192");
	/* Hold 10 ticks -> active reprobe opens (backoff_level still 0, reprobe_open == 1) */
	for (i = 0; i < 10; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(calls == 2 && last == 3 && n->backoff_level == 0 && n->reprobe_open == 1);
	check_message("\"0\":256,\"1\":256");
	/* 5G recovers healthy for 100 cycles -> reprobe_open must be cleared */
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 850000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 10000;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -55;
	for (i = 0; i < 100; i++)
		dual_step(100);
	assert(!n->owned && calls == 2 && n->backoff_level == 0 && n->reprobe_open == 0);
	/* Brand new congestion event -> must narrow at backoff_level == 0 (initial ladder step) */
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 520000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 380000;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -80;
	for (i = 0; i < 3; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(calls == 3 && last == 1 && n->owned && n->backoff_level == 0);
	check_message("\"0\":256,\"1\":192");

	/* 1e. [R2-P2-9] smarthaul_enable 1 -> 0 -> 1 resets backoff_level & last_limited
	 *     so new congestion starts at backoff_level == 0 (10 ticks = 30s). */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 880000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 420000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 540000;
	stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -62;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -38;
	for (i = 0; i < 80; i++) {
		stations[1].tx_pkts_retries += 5;
		dual_step(100);
	}
	assert(n->owned && last == 1 && n->backoff_level == 3 && n->last_limited != 0);
	check_message("\"0\":256,\"1\":192");
	/* Toggle 1 -> 0: immediately resets backoff_level & last_limited and reopens full map. */
	enable = "0";
	dual_step(100);
	assert(last == 3 && n->backoff_level == 0 && n->last_limited == 0 && n->reprobe_open == 0);
	check_message("\"0\":256,\"1\":256");
	dual_step(100);
	assert(!n->owned && !n->pending && n->backoff_level == 0 && n->last_limited == 0);
	/* Toggle 0 -> 1: switch to gray-zone active reprobe and verify fresh 10-tick (30s) hold! */
	enable = "1";
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 520000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 380000;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -80;
	for (i = 0; i < SH_RECHECK / 2 + 5 && !n->owned; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(n->owned && last == 1 && n->backoff_level == 0);
	check_message("\"0\":256,\"1\":192");
	/* Verify it reopens after exactly 10 ticks (backoff_level == 0), NOT 20/40/80. */
	prev_calls = calls;
	for (i = 0; i < 9; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
		assert(calls == prev_calls && n->owned);
	}
	stations[1].tx_pkts_retries += 60;
	dual_step(100);
	assert(calls == prev_calls + 1 && last == 3 && n->reprobe_open == 1);
	check_message("\"0\":256,\"1\":256");
	/* Also verify 1 -> 0 while !owned & reprobe_open == 1 resets reprobe_open/last_limited/backoff. */
	dual_step(100);
	assert(!n->owned && n->reprobe_open == 1 && n->last_limited != 0);
	enable = "0";
	dual_step(100);
	assert(n->backoff_level == 0 && n->last_limited == 0 && n->reprobe_open == 0);
	enable = "1";

	/* 1f. [R3-C-P2-2] Same-MLD link set/order change in sh_event() while !n->owned
	 *     must clear backoff_level, last_limited, reprobe_open, and open_healthy. */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 880000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 520000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 380000;
	stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -62;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -80;
	for (i = 0; i < 4; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(n->owned && last == 1 && n->backoff_level == 0);
	check_message("\"0\":256,\"1\":192");
	/* Hold 10 ticks -> reprobe open -> re-narrow (backoff_level==1) -> hold 20 ticks -> reprobe open */
	for (i = 0; i < 10; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(last == 3 && n->reprobe_open == 1);
	check_message("\"0\":256,\"1\":256");
	for (i = 0; i < 10 && !(n->owned && last == 1); i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(n->owned && last == 1 && n->backoff_level == 1);
	check_message("\"0\":256,\"1\":192");
	for (i = 0; i < 20; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(last == 3 && n->reprobe_open == 1);
	check_message("\"0\":256,\"1\":256");
	/* Finish reopen so !n->owned, then let 1 healthy tick advance open_healthy */
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 850000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 10000;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -55;
	for (i = 0; i < 5 && (n->owned || n->open_healthy == 0); i++)
		dual_step(100);
	assert(!n->owned && n->backoff_level == 1 && n->last_limited == 2 &&
	       n->reprobe_open == 1 && n->open_healthy >= 1);
	/* Same MLD, changed link order (U1,U0) while !n->owned -> all 4 backoff fields cleared! */
	event(2, FIRST, U1 "," U0, 1);
	assert(n->present && !n->owned && n->backoff_level == 0 &&
	       n->last_limited == 0 && n->reprobe_open == 0 && n->open_healthy == 0);
	/* Restore BOTH order, re-trigger congestion -> must start at backoff_level==0 (not 2)! */
	event(2, FIRST, BOTH, 0);
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 520000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 380000;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -80;
	for (i = 0; i < 10 && !n->owned; i++) {
		stations[1].tx_pkts_retries += 60;
		dual_step(100);
	}
	assert(n->owned && last == 1 && n->backoff_level == 0);
	check_message("\"0\":256,\"1\":192");

	/* Re-enter high-OBSS state at max backoff for passive CCA early recovery test below */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 880000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 420000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 540000;
	stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -62;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -38;
	for (i = 0; i < 80; i++) {
		stations[1].tx_pkts_retries += 5;
		dual_step(100);
	}
	assert(n->owned && last == 1 && n->backoff_level == 3);
	check_message("\"0\":256,\"1\":192");

	/* 2. Passive CCA hysteresis early recovery (ext_busy <= 25 && txop >= 65 x2)
	 *    while restricted at max backoff: 1 clean tick holds, 2nd reopens & resets backoff. */
	if (!n->owned) {
		for (i = 0; i < 20 && !n->owned; i++) {
			stations[1].tx_pkts_retries += 5;
			dual_step(100);
		}
		assert(n->owned && last == 1);
		check_message("\"0\":256,\"1\":192");
	}
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 780000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 50000;
	cca[1].stats->acc_ccastats[CCASTATS_NOCTG] = 0;
	cca[1].stats->acc_ccastats[CCASTATS_NOPKT] = 0;
	/* Let EWMA settle <= 25; verify 1 clean tick does NOT immediately reopen,
	 * and the 2nd consecutive clean tick DOES reopen and reset backoff_level. */
	int reopened_early = 0;
	for (i = 0; i < 8; i++) {
		prev_calls = calls;
		dual_step(100);
		if (calls > prev_calls) {
			assert(last == 3);
			check_message("\"0\":256,\"1\":256");
			reopened_early = 1;
			break;
		}
	}
	assert(reopened_early && n->backoff_level == 0);
	dual_step(100);
	assert(!n->owned && !n->pending);

	/* 3. 6G attenuation -> immediate 1-cycle fail-open to 5G recovery. */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 950000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 400000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 550000;
	stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -53;
	stations[1].srssi = stats.rssi_perlink[1].rssi_window[0] = -38;
	for (i = 0; i < 4; i++) dual_step(100);
	assert(calls == 1 && last == 1 && n->owned);
	check_message("\"0\":256,\"1\":192");
	/* 6G drops to -82 dBm; must fail open in ONE single cycle! */
	stations[0].srssi = stats.rssi_perlink[0].rssi_window[0] = -82;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 850000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 50000;
	dual_step(100);
	assert(calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
	dual_step(100);
	assert(!n->owned && !n->pending);

	/* 4. Boundary zero ping-pong: 5G oscillates around 36..44% ext_busy, 52..58% TXOP. */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 950000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	for (i = 0; i < 60; i++) {
		cca[1].stats->acc_ccastats[CCASTATS_TXOP] = (i % 2 ? 52 : 58) * 10000;
		cca[1].stats->acc_ccastats[CCASTATS_OBSS] = (i % 2 ? 44 : 36) * 10000;
		dual_step(100);
	}
	assert(calls == 0 && !n->owned);

	/* 5. RTT worsening 2-cycle rollback after preventive 5G narrowing. */
	n = dual();
	cycle_ms = "3000";
	cca[0].stats->bgnoise = cca[1].stats->bgnoise = -92;
	cca[0].stats->acc_ccastats[CCASTATS_TXOP] = 950000;
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 20000;
	cca[1].stats->acc_ccastats[CCASTATS_TXOP] = 450000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 520000;
	for (i = 0; i < 3; i++) dual_step(100);
	daemon_sample("d02000000bbaf-02000000cc22-3", 4000, 2000, fake_ms + 1000);
	dual_step(100);
	assert(calls == 1 && last == 1 && n->base_rtt == 4000);
	check_message("\"0\":256,\"1\":192");
	daemon_sample("d02000000bbaf-02000000cc22-3", 18000, 2000, fake_ms + 1000);
	dual_step(100);
	assert(n->slow == 1 && calls == 1);
	daemon_sample("d02000000bbaf-02000000cc22-3", 19000, 2000, fake_ms + 1000);
	dual_step(100);
	assert(calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
	unlink(SH_BH_STATUS);

	/* 6. Status JSON preserves bitmaps and emits all 4 *_count fields + ext_busy. */
	n = pair_on(3, 2);
	cca[0].stats->acc_ccastats[CCASTATS_OBSS] = 10000;
	cca[1].stats->acc_ccastats[CCASTATS_OBSS] = 300000;
	cca[1].stats->acc_ccastats[CCASTATS_NOCTG] = 100000;
	cca[1].stats->acc_ccastats[CCASTATS_NOPKT] = 50000;
	tick();
	obs = json_object_from_file(SH_STATUS);
	assert(obs);
	node = json_object_array_get_idx(sh_get(obs, "nodes"), 0);
	assert(metric(node, "expected") == 7 && metric(node, "expected_count") == 3);
	assert(metric(node, "reported_assoc") == 3 && metric(node, "reported_assoc_count") == 2);
	assert(metric(node, "effective_assoc") == 3 && metric(node, "effective_assoc_count") == 2);
	assert(metric(node, "effective_active") == 3 && metric(node, "effective_active_count") == 2);
	l0 = json_object_array_get_idx(sh_get(node, "links"), 0);
	l1 = json_object_array_get_idx(sh_get(node, "links"), 1);
	assert(metric(l0, "ext_busy") == 1 && metric(l1, "ext_busy") == 45);
	json_object_put(obs);
	unlink(SH_STATUS);

	puts("PASS Stage 2B SmartHaul: 6G-clean+5G-OBSS 300-cycle backoff (30/60/120/240s), passive CCA recovery, 1-cycle 6G fail-open, boundary zero ping-pong, RTT rollback, *_count JSON");
}

static void sh_write_flag(const char *dev, const char *val)
{
	char d[64], p[80];
	mkdir("sysnet", 0700);
	snprintf(d, sizeof(d), "sysnet/%s", dev);
	mkdir(d, 0700);
	snprintf(p, sizeof(p), "sysnet/%s/flags", dev);
	FILE *f = fopen(p, "w");
	assert(f);
	fputs(val, f);
	assert(!fclose(f));
}

static void probe_sh_pregate(void)
{
	struct sh_node *n;
	wl_mlo_info_v1_t *m;

	/* PROBE SH-1: disabling wl2 (wl2_radio=0, wl2_bss_enabled=0, IFF_UP=0)
	 * must issue 0 chanim_stats/mlo_info/drvinfo calls on wl2 and mark
	 * snap.radio[2] metrics -1 while keeping wl0/wl1 CCA healthy. */
	n = setup(3);
	sh_wl_radio[2] = "0";
	memset(sh_drvinfo_calls, 0, sizeof(sh_drvinfo_calls));
	memset(sh_mlo_info_calls, 0, sizeof(sh_mlo_info_calls));
	memset(sh_cca_calls, 0, sizeof(sh_cca_calls));
	m = sh_read(&snap);
	assert(m != NULL);
	assert(sh_cca_calls[0] == 1 && sh_cca_calls[1] == 1 && sh_cca_calls[2] == 0);
	assert(sh_mlo_info_calls[2] == 0 && sh_drvinfo_calls[2] == 0);
	assert(snap.radio[2].txop == -1 && snap.radio[2].obss == -1 &&
	       snap.radio[2].ext_busy == -1 && snap.radio[2].bgnoise == 0 &&
	       snap.radio[2].timestamp == 0);
	assert(snap.radio[0].txop >= 0 && snap.radio[1].txop >= 0);

	sh_wl_radio[2] = NULL;
	sh_wl_bss[2] = "0";
	memset(sh_drvinfo_calls, 0, sizeof(sh_drvinfo_calls));
	memset(sh_mlo_info_calls, 0, sizeof(sh_mlo_info_calls));
	memset(sh_cca_calls, 0, sizeof(sh_cca_calls));
	m = sh_read(&snap);
	assert(m != NULL);
	assert(sh_cca_calls[0] == 1 && sh_cca_calls[1] == 1 && sh_cca_calls[2] == 0);
	assert(sh_mlo_info_calls[2] == 0 && sh_drvinfo_calls[2] == 0);
	assert(snap.radio[2].txop == -1 && snap.radio[2].obss == -1 && snap.radio[2].ext_busy == -1);

	sh_wl_bss[2] = NULL;
	sh_write_flag("wl2", "0x1002\n");
	memset(sh_drvinfo_calls, 0, sizeof(sh_drvinfo_calls));
	memset(sh_mlo_info_calls, 0, sizeof(sh_mlo_info_calls));
	memset(sh_cca_calls, 0, sizeof(sh_cca_calls));
	m = sh_read(&snap);
	assert(m != NULL);
	assert(sh_cca_calls[0] == 1 && sh_cca_calls[1] == 1 && sh_cca_calls[2] == 0);
	assert(sh_drvinfo_calls[2] == 0);
	assert(snap.radio[2].txop == -1 && snap.radio[2].obss == -1 && snap.radio[2].ext_busy == -1);
	sh_write_flag("wl2", "0x1003\n");

	/* PROBE SH-2: disabling primary wl0 (wl0_radio=0, wl0_bss_enabled=0, IFF_UP=0)
	 * must issue 0 mlo_info, 0 chanim_stats, and 0 drvinfo calls on wl0 and
	 * safely transition the node to no_info without steering. */
	n = setup(3);
	sh_wl_radio[0] = "0";
	memset(sh_drvinfo_calls, 0, sizeof(sh_drvinfo_calls));
	memset(sh_mlo_info_calls, 0, sizeof(sh_mlo_info_calls));
	memset(sh_cca_calls, 0, sizeof(sh_cca_calls));
	assert(sh_read(&snap) == NULL);
	tick();
	assert(sh_mlo_info_calls[0] == 0 && sh_cca_calls[0] == 0 && sh_drvinfo_calls[0] == 0);
	assert(!n->control && n->reason && !strcmp(n->reason, "no_info"));

	sh_wl_radio[0] = NULL;
	sh_wl_bss[0] = "0";
	memset(sh_drvinfo_calls, 0, sizeof(sh_drvinfo_calls));
	memset(sh_mlo_info_calls, 0, sizeof(sh_mlo_info_calls));
	memset(sh_cca_calls, 0, sizeof(sh_cca_calls));
	assert(sh_read(&snap) == NULL);
	tick();
	assert(sh_mlo_info_calls[0] == 0 && sh_cca_calls[0] == 0 && sh_drvinfo_calls[0] == 0);
	assert(!n->control && n->reason && !strcmp(n->reason, "no_info"));

	sh_wl_bss[0] = NULL;
	sh_write_flag("wl0", "0x1002\n");
	memset(sh_drvinfo_calls, 0, sizeof(sh_drvinfo_calls));
	memset(sh_mlo_info_calls, 0, sizeof(sh_mlo_info_calls));
	memset(sh_cca_calls, 0, sizeof(sh_cca_calls));
	assert(sh_read(&snap) == NULL);
	tick();
	assert(sh_mlo_info_calls[0] == 0 && sh_cca_calls[0] == 0 && sh_drvinfo_calls[0] == 0);
	assert(!n->control && n->reason && !strcmp(n->reason, "no_info"));

	sh_write_flag("wl0", "0x1003\n");
	assert(sh_read(&snap) != NULL);
	assert(sh_mlo_info_calls[0] == 1 && sh_cca_calls[0] == 1 && sh_cca_calls[2] == 1);
	unlink(SH_STATUS);
	puts("PASS PROBE SH-1/SH-2: SmartHaul sh_read 0-ioctl pre-gate on wl2/wl0 radio/bss/IFF_UP disabled");
}

int main(int argc, char **argv)
{
	sh_write_flag("wl0", "0x1003\n");
	sh_write_flag("wl1", "0x1003\n");
	sh_write_flag("wl2", "0x1003\n");
	sh_write_flag("wl0.1", "0x1003\n");
	sh_write_flag("wl1.1", "0x1003\n");
	cfgfd = listen_cfg();
	control_channels();
	probe_sh_pregate();
	paired_cases();
	paired_proofs();
	paired_owner();
	verify_seven();
	sparse_cases();
	preserve_parallel();
	field_cases();
	order_cases();
	split_cases();
	partial_recovery();
	load_cases();
	dual_replay();
	consistency();
	stage2b_smarthaul();
	defaults_and_upgrade(argc > 1 ? argv[1] : "1");
	rescue();
	policy();
	invalid();
	topology();
	recovery();
	changes();
	exhaustion();
	lifecycle();
	/* Real impl103 BT10 driver semantics: each radio's INFO returns only its
	 * own BSS SCB with scb_link_id = peer's primary assoc link ID (0),
	 * SCB_STATS returns mld_addr=0 on wl0 and -EOPNOTSUPP on wl1/wl2,
	 * -EFAULT for aux EAs on wl0, and CCA timestamps wrap UINT32_MAX. */
	{
		struct sh_node *n = setup(3);
		real_impl103 = 1;
		info->msi[2].ea = stations[0].ea = stats.mld_addr;
		info->mli[0].chspec = 0x7041;
		for (int i = 0; i < 3; i++) {
			stations[i].flags |= WL_STA_MLO_CAP;
			stations[i].srssi = i == 2 ? -82 : -53;
			cca[i].stats[0].timestamp = 0xfffff800u;
		}
		/* Tick 1..4 cross UINT32_MAX (4294965248 -> 4294966248 -> 4294967248 -> 952). */
		tick();
		assert(n->control && !strcmp(n->maps, "full") && n->effective_assoc == 7 &&
		       n->effective_active == 7 && !peer_calls && real_aux_scb_calls == 2);
		assert(n->scb_io == 0 && n->scb_zero == 1 && !n->reason);
		for (int i = 0; i < 3; i++)
			assert(n->link[i].verified && !strcmp(n->link[i].tid_src, "msi") &&
			       n->link[i].tid == SH_FULL && n->link[i].txop >= 0 &&
			       (!n->link[i].reason || strcmp(n->link[i].reason, "scb_zero") != 0));
		repeat(3);
		/* Aux radios cached as -EOPNOTSUPP and aux EAs as -EFAULT: only 1 SCB_STATS call/tick, 0 scb_io. */
		assert(real_aux_scb_calls == 2 && n->scb_tries == 1 && n->scb_io == 0 && !n->reason);
		for (int i = 0; i < 3; i++)
			assert(!n->link[i].reason || strcmp(n->link[i].reason, "scb_zero") != 0);
		assert(n->control && n->owned && calls == 1 && last == 3);
		check_message("\"0\":256,\"1\":256,\"2\":192");
		/* Next tick reads back updated MSI ttlm without needing TID_GET. */
		tick();
		assert(!n->pending && n->link[2].tid == SH_LIMIT && !peer_calls);
		/* Disable cleanly restores full map via MSI readback. */
		enable = "0";
		tick();
		assert(calls == 2 && last == 7 && n->pending);
		check_message("\"0\":256,\"1\":256,\"2\":256");
		tick();
		assert(!n->owned && !n->pending);

		/* Timestamp wrapping directly onto 0 must remain valid, and backwards
		 * timestamp jump must still be rejected as stale. */
		n = setup(3);
		real_impl103 = 1;
		info->msi[2].ea = stations[0].ea = stats.mld_addr;
		for (int i = 0; i < 3; i++) {
			stations[i].srssi = -53;
			cca[i].stats[0].timestamp = 0xfffff830u;
		}
		tick(); /* baseline at 0xfffffc18u */
		tick(); /* 0xfffffc18u + 1000 = 0x00000000u */
		for (int i = 0; i < 3; i++) assert(cca[i].stats[0].timestamp == 0 && n->link[i].txop >= 0 && n->link[i].ms == 1000);
		tick(); /* 0 -> 1000 */
		for (int i = 0; i < 3; i++) assert(n->link[i].txop >= 0 && n->link[i].ms == 1000);
		for (int i = 0; i < 3; i++) cca[i].stats[0].timestamp -= 1500;
		tick();
		assert(n->link[0].txop < 0 && !n->link[0].ms);

		/* Consistent primary assoc link ID = 1 (associated on 5GHz) also works. */
		n = setup(3);
		real_impl103 = 1;
		real_scb_id[0] = real_scb_id[1] = real_scb_id[2] = 1;
		info->msi[2].ea = stations[0].ea = stats.mld_addr;
		for (int i = 0; i < 3; i++) stations[i].srssi = -53;
		tick();
		assert(n->control && !strcmp(n->maps, "full"));

		/* Negative guards: mixed scb_link_id (0,0,1), invalid id (255),
		 * duplicate distinct EAs in aux, mismatched aid14, mismatched peer_mld. */
		real_scb_id[0] = 0; real_scb_id[1] = 0; real_scb_id[2] = 1;
		tick();
		assert(!n->control && !strcmp(n->reason, "msi_conflict"));
		real_scb_id[2] = 255;
		tick();
		assert(!n->control && !strcmp(n->reason, "msi_conflict"));
		real_scb_id[2] = 0;
		real_aux_dup = 1;
		tick();
		assert(!n->control && !strcmp(n->reason, "msi_conflict"));
		real_aux_dup = 0;
		stations[1].aid++;
		tick();
		assert(!n->control);
		stations[1].aid--;
		stations[1].peer_mld.octet[5]++;
		tick();
		assert(!n->control);
		stations[1].peer_mld.octet[5]--;
		real_impl103 = 0;
		puts("PASS impl103 real-device tri-band scb_link_id=0/1, aux -EOPNOTSUPP skip, MSI readback, uint32 wrap and guards");
	}
	close(cfgfd);
	unlink(SH_CFG_SOCKET);
	puts("PASS SmartHaul: observation, scoring, masks, topology, recovery, IPC, SIGTERM");
	return 0;
}
