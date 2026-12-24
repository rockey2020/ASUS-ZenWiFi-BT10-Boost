/* Exercise the actual daemon in a private test directory. No router, network,
 * NVRAM, prebuilt objects or live driver are used. */
#include <assert.h>
#include <sys/wait.h>
#define SH_STATUS "observations.json"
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
static int fail_cap, fail_sta, fail_scb, calls, last, cfgfd;
static char *enable, *pause_algo, *disable_band, *mode, *primary;

char *nvram_get(const char *name)
{
	if (!strcmp(name,"smarthaul_enable")) return enable;
	if (!strcmp(name,"smart_haul_enable")) return "1";
	if (!strcmp(name,"sh_algo_stop")) return pause_algo;
	if (!strcmp(name,"sh_algo_disable_band")) return disable_band;
	if (!strcmp(name,"sh_algo_type")) return mode;
	if (!strcmp(name,"sh_algo_cycle_ms")) return "1000";
	if (!strcmp(name,"mld_enable")) return "1";
	if (!strcmp(name,"mld0_numlinks")) return info->num_links == 2 ? "2" : "3";
	if (!strcmp(name,"mlo_map")) return primary;
	return NULL;
}

int wl_iovar_getbuf(char *iface, char *op, void *in, int size, void *out, int space)
{
	int id = iface[2] - '0';
	assert(id >= 0 && id < info->num_links);
	if (!strcmp(op,"mlo")) {
		uint16 hdr[2];
		memcpy(hdr, in, sizeof(hdr));
		assert(!strcmp(iface,primary));
		if (hdr[0] == WL_MLO_CMD_INFO) {
			assert(size == 8 && hdr[1] == 4 && space >= info->len);
			memcpy(out, info, info->len);
		} else {
			assert(hdr[0] == WL_MLO_CMD_SCB_STATS && size == 12 && hdr[1] == 6);
			assert(!memcmp((char *)in + 4, &stats.mld_addr, 6));
			assert(!((char *)in)[10] && !((char *)in)[11]);
			if (fail_scb) return -1;
			assert(space >= (int)sizeof(stats));
			memcpy(out, &stats, sizeof(stats));
		}
	} else if (!strcmp(op,"chanim_stats")) {
		assert(size == 12 && ((wl_chanim_stats_t *)in)->count == 1);
		assert(space >= (int)sizeof(cca[id]));
		memcpy(out, &cca[id], sizeof(cca[id]));
	} else {
		assert(!strcmp(op,"sta_info") && size == 6);
		if (fail_sta) return -1;
		assert(!memcmp(in, &stations[id].ea, 6));
		assert(space >= (int)sizeof(stations[id]));
		memcpy(out, &stations[id], sizeof(stations[id]));
	}
	return 0;
}

int sh_set_cap_tidmap(int count, int unit, uint8 *mask, struct ether_addr *peer)
{
	int i;
	assert(count == info->num_links && unit == 0 && sh_equal(peer, &stats.mld_addr));
	calls++;
	last = 0;
	for (i = 0; i < count; i++) {
		assert(mask[i] == SH_FULL || mask[i] == SH_LIMIT);
		if (mask[i] == SH_FULL) last |= 1 << i;
		if (!fail_cap)
			memset(info->msi[count-1-i].ttlm, mask[i], 2);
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
	const int channels[] = {0x4025,0xc030,11};
	memset(nodes, 0, sizeof(nodes));
	memset(&fixture, 0, sizeof(fixture));
	memset(cca, 0, sizeof(cca));
	memset(&stats, 0, sizeof(stats));
	memset(stations, 0, sizeof(stations));
	enable = "1";
	pause_algo = disable_band = mode = NULL;
	primary = "wl0";
	stopping = calls = last = fail_cap = fail_sta = fail_scb = 0;
	info->ver = 1;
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
		s->peer_mld_addr = a;
		s->assoc_linkid_bmp = s->active_link_map = SH_ALL(count);
		memset(s->ttlm, SH_FULL, sizeof(s->ttlm));
		stations[i].ea = s->ea;
		stations[i].ver = 8;
		stations[i].len = sizeof(stations[i]);
		stations[i].flags = WL_STA_ASSOC | WL_STA_SCBSTATS;
		cca[i].version = 4;
		cca[i].buflen = sizeof(cca[i]);
		cca[i].count = 1;
		cs->timestamp = cs->acc_ms = 1000;
		cs->chanspec = channels[i];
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

static void tick(void)
{
	struct sh_config c = sh_configure();
	int i;
	for (i = 0; i < info->num_links; i++) {
		stats.tx_pkts[i] += 100;
		stats.rx_pkts[i] += 40;
		stations[i].in++;
		stations[i].tx_pkts_total += i ? 95 : 100;
		stations[i].tx_pkts_retry_exhausted += i ? 5 : 0;
		stations[i].tx_pkts_retries += i ? 100 : 0;
		cca[i].stats[0].timestamp += 1000;
	}
	sh_tick(&c, 0);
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
	repeat(SH_RECHECK);
	assert(calls == 2 && last == 3);
	check_message("\"0\":256,\"1\":256");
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
	now.rx += 100;
	now.exhausted += 32;
	assert(sh_delta(l,now) && l->exhausted == 100 && l->retry < 0);
	assert(!sh_healthy(l,&c) && !sh_score(n,&c,&next));
	l->prev = old;
	now = old;
	now.timestamp++;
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

int main(void)
{
	cfgfd = listen_cfg();
	policy();
	invalid();
	topology();
	recovery();
	changes();
	exhaustion();
	lifecycle();
	close(cfgfd);
	unlink(SH_CFG_SOCKET);
	puts("PASS SmartHaul: observation, scoring, masks, topology, recovery, IPC, SIGTERM");
	return 0;
}
