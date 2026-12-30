/* Private working directory. Real form parser, JSON, permissions, atomic
 * rename and flock. The AiMesh table, uid and worker exec are fixtures. */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <assert.h>
#include <errno.h>
#include <fcntl.h>
#include <json.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/shm.h>
#include <sys/wait.h>
#include <time.h>
#include <unistd.h>

#define BT10_DIAG_CFG_LOCK "cfg.lock"
#define BT10_DIAG_LOCK "diag.lock"
#define BT10_DIAG_FILE "diag.json"
#define CFG_CLIENT_NUM 3
#define CFG_FILE_LOCK 2
#define OFFLINE_THRESHOLD 30
typedef struct {
	unsigned char ipAddr[CFG_CLIENT_NUM][4], realMacAddr[CFG_CLIENT_NUM][6];
	int count;
	time_t reportStartTime[CFG_CLIENT_NUM];
} CM_CLIENT_TABLE, *P_CM_CLIENT_TABLE;
static CM_CLIENT_TABLE clients = {
	{{192,168,8,1},{192,168,8,5},{192,168,8,6}},
	{{2,3,4,5,6,7},{2,3,4,5,6,0xaa},{2,3,4,5,6,0xbb}},3,{90,90,90}
};
static int auth_result, re, locked, calls, fail, missing, bad_owner;
static long tick = 100;
static int file_lock(int key) { assert(key == 2 && !locked); return ++locked; }
static void file_unlock(int fd) { assert(fd == 1 && locked); --locked; }
#define shmget(k,s,f) 1
#define shmat(id,a,flag) ((void *)&clients)
#define shmdt(c) ((void)0)
static int short_table;
#define shmctl(id,cmd,st) ((st)->shm_segsz = sizeof(clients) - short_table,0)
#define uptime() tick
#define nvram_match(k,v) re
#define nvram_get_int(k) 1
static const char *nvram_safe_get(const char *key)
{
	if (!strcmp(key,"re_mode")) return re ? "1" : "0";
	return !strcmp(key,"lan_ipaddr") ? "192.168.8.1" : "255.255.255.0";
}
static int fixture_stat(int fd, struct stat *st)
{
	int r = fstat(fd, st);
	if (!r && st->st_uid == geteuid()) st->st_uid = bad_owner;
	return r;
}
#define RTCONFIG_HTTPS 1
static int do_ssl = 1, ssl_stream_fd = 19;
static const char *source;
static int fixture_peer(int fd, struct sockaddr *addr, socklen_t *len)
{
	if (do_ssl) assert(fd == ssl_stream_fd);
	else assert(fd >= 0);
	if (!source) return -1;
	if (strchr(source, ':')) {
		struct sockaddr_in6 v6 = {0};
		assert(*len >= sizeof(v6));
		v6.sin6_family = AF_INET6;
		assert(inet_pton(AF_INET6, source, &v6.sin6_addr) == 1);
		memcpy(addr, &v6, sizeof(v6));
		*len = sizeof(v6);
		return 0;
	}
	struct sockaddr_in v = {0};
	assert(*len >= sizeof(v));
	v.sin_family = AF_INET;
	assert(inet_pton(AF_INET, source, &v.sin_addr) == 1);
	memcpy(addr, &v, sizeof(v));
	*len = sizeof(v);
	return 0;
}
#define getpeername fixture_peer
#define fstat fixture_stat
#define access(path,mode) missing
static int launch(char *const argv[]);
#define _eval(v,a,b,c) ((void)(c),launch(v))
#include "httpd/bt10_backhaul.h"
#include "httpd/bt10_diag_http.h"

#define NODE "02:03:04:05:06:AA"
#define FORM "node=02%3A03%3A04%3a05%3A06%3Aaa"
#define ALT "node=02:03:04:05:06:BB"
#define START "bt10_diag.cgi"
#define STATUS "bt10_diag_status.cgi"
#define TYPE "application/x-www-form-urlencoded"
static char token[33];

static int launch(char *const argv[])
{
	json_object *o = bt10_diag_read();
	int fd = open(BT10_DIAG_LOCK, O_RDWR);
	assert(!locked && fd >= 0 && flock(fd, LOCK_EX|LOCK_NB) && errno == EWOULDBLOCK);
	close(fd);
	assert(!strcmp(argv[0], "/usr/sbin/bt10-diag") && !strcmp(argv[1], NODE));
	assert(bt10_diag_job(argv[2]) && !argv[4]);
	if (source && (!strcmp(source,"192.168.8.10") || !strcmp(source,"::ffff:192.168.8.10")))
		assert(argv[3] && !strcmp(argv[3],"192.168.8.10"));
	else
		assert(!argv[3]);
	assert(o && !strcmp(bt10_diag_str(o,"job"),argv[2]) &&
	       !strcmp(bt10_diag_str(o,"node"),NODE) && !strcmp(bt10_diag_str(o,"state"),"running"));
	assert(!json_object_get_int(bt10_diag_field(o,"rounds")));
	json_object_put(o);
	strcpy(token,argv[2]);
	++calls;
	return fail;
}

static json_object *request(char *url, const char *body, int len, const char *err)
{
	char *response = NULL;
	size_t size = 0;
	FILE *in = fmemopen((void *)body, len, "r"), *out = open_memstream(&response, &size);
	json_object *o;
	assert(in && out);
	bt10_diag_input(url, in, len, NULL);
	assert(!locked && !fclose(in));
	bt10_diag_output(url, out);
	assert(!fclose(out) && size && !bt10_diag_result);
	o = json_tokener_parse(response);
	free(response);
	assert(o && json_object_get_boolean(bt10_diag_field(o,"ok")) == !err);
	assert(!bt10_diag_field(o,"uptime"));
	if (err) {
		assert(json_object_object_length(o) == 2 && !strcmp(bt10_diag_str(o,"error"), err));
		json_object_put(o);
		return NULL;
	}
	return o;
}
#define post(url,body,err) request(url,body,strlen(body),err)

static void guards(void)
{
	const char *host = "router.asus.com:8443", *origin = "https://router.asus.com:8443";
	const char *ref = "https://router.asus.com:8443/aimesh/aimesh_topology.html\r\n";
	assert(bt10_diag_route(START) && bt10_diag_route(STATUS));
	assert(!bt10_diag_route(START "?node=x") && !bt10_diag_route("x" STATUS));
	assert(bt10_diag_form_type(TYPE) && bt10_diag_form_type(" " TYPE "; charset=UTF-8\r\n"));
	assert(!bt10_diag_form_type(TYPE "x") && !bt10_diag_form_type("text/plain"));
	assert(bt10_diag_request_allowed("POST",64,0,1,ref,origin,host,1));
	assert(bt10_diag_request_allowed("POST",64,0,1,"http://192.168.8.1:80/",NULL,"192.168.8.1:80",0));
	assert(bt10_diag_request_allowed("POST",64,0,1,"http://192.168.8.1/","http://192.168.8.1\r\n","192.168.8.1",0));
	assert(!bt10_diag_request_allowed("GET",64,0,1,ref,origin,host,1));
	assert(!bt10_diag_request_allowed("POST",97,0,1,ref,origin,host,1));
	assert(!bt10_diag_request_allowed("POST",64,1,1,ref,origin,host,1));
	assert(!bt10_diag_request_allowed("POST",64,0,0,ref,origin,host,1));
	assert(!bt10_diag_request_allowed("POST",64,0,1,NULL,origin,host,1));
	assert(!bt10_diag_request_allowed("POST",64,0,1,ref,origin,host,0));
	assert(!bt10_diag_request_allowed("POST",64,0,1,ref,origin,"router.asus.com",1));
	assert(!bt10_diag_request_allowed("POST",64,0,1,ref,"https://router.asus.com:8444",host,1));
	assert(!bt10_diag_request_allowed("POST",64,0,1,ref,"null",host,1));
	assert(!bt10_diag_request_allowed("POST",64,0,1,"https://router.asus.com:84430/",origin,host,1));
}

/* POSIX record locks belong to a process, so use a second process to
 * hold the writer lock across the CGI call. Bound accidental blocking. */
static void cfg_busy(void)
{
	struct flock lock = { .l_type = F_WRLCK, .l_whence = SEEK_SET };
	int fd = open(BT10_DIAG_CFG_LOCK,O_CREAT|O_RDWR,0600), status;
	pid_t pid;
	assert(fd >= 0 && !fcntl(fd, F_SETLK, &lock));
	pid = fork();
	assert(pid >= 0);
	if (!pid) {
		alarm(3);
		post(START, FORM, "unavailable");
		_exit(0);
	}
	assert(waitpid(pid,&status,0) == pid && WIFEXITED(status) && WEXITSTATUS(status) == 0);
	close(fd);
}

int main(void)
{
	char query[96], other[96], old[33];
	char *report = malloc(BT10_DIAG_REPORT_MAX+2);
	json_object *o;
	int fd;
	struct stat st;
	(void)bt10_status; (void)bt10_probe_input; (void)bt10_probe_output;
	guards();
	post(START, FORM, "unavailable");
	cfg_busy();
	short_table = 1; post(START, FORM, "unavailable"); short_table = 0;
	post(START, FORM "&x=1", "invalid");
	post(START, FORM "&ip=192.168.8.10", "invalid");
	post(START, FORM "&" ALT, "invalid");
	post(START, "node=01:02:03:04:05:06", "invalid");
	request(START, FORM "\0x", sizeof(FORM)+1, "invalid");
	post(STATUS, FORM, "invalid");
	post(STATUS, FORM "&job=AAAA1234567890123456789012345678", "invalid");
	post(START, "node=02:03:04:05:06:07", "unavailable");
	auth_result = 1; post(START, FORM, "unavailable"); auth_result = 0;
	re = 1; post(START, FORM, "unavailable"); re = 0;
	clients.count = 4; post(START, FORM, "unavailable"); clients.count = 3;
	clients.reportStartTime[1] = 70; post(START, FORM, "unavailable"); clients.reportStartTime[1] = 90;
	clients.realMacAddr[2][5] = 0xaa; post(START, FORM, "unavailable"); clients.realMacAddr[2][5] = 0xbb;
	clients.ipAddr[2][3] = 5; post(START, FORM, "unavailable"); clients.ipAddr[2][3] = 6;
	clients.ipAddr[1][2] = 7; post(START, FORM, "unavailable"); clients.ipAddr[1][2] = 8;
	missing = 1; post(START, FORM, "unavailable"); missing = 0;
	assert(!calls);
	fail = 1; post(START, FORM, "unavailable"); fail = 0;
	assert(calls == 1 && !bt10_diag_read());
	source = "192.168.8.10";
	o = post(START, FORM, NULL);
	assert(json_object_object_length(o) == 2 && !strcmp(bt10_diag_str(o,"job"), token));
	json_object_put(o);
	assert(!stat(BT10_DIAG_FILE, &st) && (st.st_mode & 07777) == 0600);
	post(START, FORM, "busy"); /* worker not scheduled yet */
	fd = open(BT10_DIAG_LOCK, O_RDWR);
	assert(fd >= 0 && !flock(fd, LOCK_EX|LOCK_NB));
	post(START, ALT, "busy");
	assert(calls == 2);
	snprintf(query, sizeof(query), "%s&job=%s", FORM, token);
	o = post(STATUS, query, NULL);
	assert(json_object_object_length(o) == 5 && !strcmp(bt10_diag_str(o,"state"), "running"));
	json_object_put(o);
	for(int i=0;i<3;i++){
		const char *states[]={"done","partial","unavailable"};
		snprintf(other,sizeof(other),"CAP\nPEER state=%s reason=test\n",states[i]);
		assert(bt10_diag_write(NODE,token,i?"partial":"done",3,other,tick));
		o=post(STATUS,query,NULL);
		assert(!strcmp(bt10_diag_str(o,"peer_state"),states[i]));
		json_object_put(o);
	}
	assert(bt10_diag_write(NODE,token,"partial",2,"one\n\"two\"\t/",tick));
	snprintf(other, sizeof(other), "%s&job=%s", ALT, token);
	post(STATUS, other, "expired");
	strcpy(other, query); other[sizeof(FORM)+4] = token[0] == '0' ? '1' : '0';
	post(STATUS, other, "expired");
	o = post(STATUS, query, NULL);
	assert(!strcmp(bt10_diag_str(o,"report"),"one\n\"two\"\t/"));
	json_object_put(o);
	auth_result = 1; post(STATUS, query, "unavailable"); auth_result = 0;
	clients.reportStartTime[1] = 0; post(STATUS, query, "unavailable"); clients.reportStartTime[1] = 90;
	assert(!bt10_diag_write(NODE,token,"running",0,"do not leak",tick));
	assert(!bt10_diag_write(NODE,token,"done",4,"x",tick));
	assert(!bt10_diag_write(NODE,token,"error",0,"x",tick));
	assert(report);
	memset(report, 'A', BT10_DIAG_REPORT_MAX+1);
	report[BT10_DIAG_REPORT_MAX+1] = 0;
	assert(!bt10_diag_write(NODE,token,"done",3,report,tick));
	report[BT10_DIAG_REPORT_MAX] = 0;
	assert(bt10_diag_write(NODE,token,"done",3,report,tick));
	memset(report, '\n', BT10_DIAG_REPORT_MAX);
	assert(!bt10_diag_write(NODE,token,"done",3,report,tick)); /* escaped size */
	free(report);
	o = post(STATUS, query, NULL);
	assert(strlen(bt10_diag_str(o,"report")) == BT10_DIAG_REPORT_MAX && *bt10_diag_str(o,"report") == 'A');
	json_object_put(o);
	bad_owner = 1; post(STATUS, query, "expired"); bad_owner = 0;
	assert(!chmod(BT10_DIAG_FILE,0644)); post(STATUS, query, "expired");
	assert(!chmod(BT10_DIAG_FILE,0600));
	assert(!rename(BT10_DIAG_FILE,"old") && !symlink("old",BT10_DIAG_FILE));
	post(STATUS, query, "expired");
	assert(bt10_diag_write(NODE,token,"error",1,NULL,tick));
	o = post(STATUS, query, NULL);
	assert(!strcmp(bt10_diag_str(o,"state"),"error") && !bt10_diag_str(o,"report"));
	json_object_put(o);
	tick = 99; post(STATUS, query, "expired");
	tick = 219; clients.reportStartTime[1] = 210;
	json_object_put(post(STATUS, query, NULL));
	tick = 220; post(STATUS, query, "expired");
	assert(bt10_diag_write(NODE,token,"running",0,NULL,100));
	post(START, FORM, "busy"); /* still locked despite expired snapshot */
	close(fd);
	strcpy(old, token);
	source = "192.168.8.5"; /* node itself is never a second target */
	json_object_put(post(START, FORM, NULL));
	assert(calls == 3 && strcmp(old,token));
	post(STATUS,query,"expired");
	tick = 259; clients.reportStartTime[1] = 258;
	post(START, FORM, "busy");
	tick = 260; source = "192.168.9.10"; /* rejected even if an RFC1918 address */
	snprintf(query, sizeof(query), "%s&job=%s", FORM, token);
	post(STATUS, query, "expired");
	json_object_put(post(START, FORM, NULL));
	assert(calls == 4);

	/* [2026.17] Client &req=<32hex> lockless idempotency, peer binding & strict validation */
	{
		const char *req1 = "abcdef0123456789abcdef0123456789";
		const char *req2 = "11112222333344445555666677778888";
		char start_enc[96], start_rev[96], start_alt[96], bad[128], adopted[33];
		/* 69-byte %3A-encoded form (matches jQuery $.ajax({node, req}) wire format) */
		snprintf(start_enc, sizeof(start_enc), "%s&req=%s", FORM, req1);
		assert(strlen(start_enc) == 69);
		snprintf(start_rev, sizeof(start_rev), "req=%s&%s", req1, FORM);
		snprintf(start_alt, sizeof(start_alt), "%s&req=%s", ALT, req1);
		/* Reject malformed, uppercase, short, duplicate, trailing-&, unknown keys */
		snprintf(bad, sizeof(bad), "%s&req=", FORM); post(START, bad, "invalid");
		snprintf(bad, sizeof(bad), "%s&req=ABCDEF0123456789abcdef0123456789", FORM); post(START, bad, "invalid");
		snprintf(bad, sizeof(bad), "%s&req=abcdef0123456789", FORM); post(START, bad, "invalid");
		snprintf(bad, sizeof(bad), "%s&req=%s&req=%s", FORM, req1, req1); post(START, bad, "invalid");
		snprintf(bad, sizeof(bad), "%s&req=%s&%s", FORM, req1, ALT); post(START, bad, "invalid");
		snprintf(bad, sizeof(bad), "%s&req=%s&foo=bar", FORM, req1); post(START, bad, "invalid");
		snprintf(bad, sizeof(bad), "%s&req=%s&", FORM, req1); post(START, bad, "invalid");
		snprintf(bad, sizeof(bad), "&req=%s&%s", req1, FORM); post(START, bad, "invalid");
		snprintf(bad, sizeof(bad), "req=%s", req1); post(START, bad, "invalid");
		/* Failed _eval must not populate bt10_diag_last_req */
		tick = 320; clients.reportStartTime[1] = 315; clients.reportStartTime[2] = 315;
		source = "192.168.8.10";
		fail = 1; post(START, start_enc, "unavailable"); fail = 0;
		assert(calls == 5 && !bt10_diag_read());
		/* Start with 69-byte node=...&req=... -> server-generated job != req1 */
		o = post(START, start_enc, NULL);
		assert(calls == 6 && !strcmp(bt10_diag_str(o, "job"), token) && strcmp(token, req1) != 0);
		strcpy(adopted, token);
		json_object_put(o);
		/* Hold BT10_DIAG_LOCK to prove retry adoption is completely lockless */
		fd = open(BT10_DIAG_LOCK, O_RDWR);
		assert(fd >= 0 && !flock(fd, LOCK_EX|LOCK_NB));
		/* Same peer + same node + same req (both param orders) -> adopts while "running" */
		o = post(START, start_enc, NULL);
		assert(calls == 6 && !strcmp(bt10_diag_str(o, "job"), adopted));
		json_object_put(o);
		o = post(START, start_rev, NULL);
		assert(calls == 6 && !strcmp(bt10_diag_str(o, "job"), adopted));
		json_object_put(o);
		/* Legacy no-req start still gets "busy" while running/locked */
		post(START, FORM, "busy");
		/* Different peer IP or missing peer MUST NOT adopt -> "busy" while locked */
		source = "192.168.8.11"; post(START, start_enc, "busy");
		source = NULL; post(START, start_enc, "busy");
		source = "192.168.8.10";
		/* Different node with same req & peer MUST NOT adopt -> "busy" while locked */
		post(START, start_alt, "busy");
		/* Different req with same node & peer MUST NOT adopt -> "busy" while locked */
		snprintf(bad, sizeof(bad), "%s&req=%s", FORM, req2);
		post(START, bad, "busy");
		/* Adopts seamlessly in "done" and "partial" states too (even while lock held) */
		assert(bt10_diag_write(NODE, adopted, "done", 3, "CAP\nPEER state=done reason=ok\n", tick));
		o = post(START, start_enc, NULL);
		assert(calls == 6 && !strcmp(bt10_diag_str(o, "job"), adopted));
		json_object_put(o);
		assert(bt10_diag_write(NODE, adopted, "partial", 2, "CAP\nPEER state=partial reason=ok\n", tick));
		o = post(START, start_enc, NULL);
		assert(calls == 6 && !strcmp(bt10_diag_str(o, "job"), adopted));
		json_object_put(o);
		/* "error" state MUST NOT adopt -> once lock released, starts a fresh job */
		assert(bt10_diag_write(NODE, adopted, "error", 1, NULL, tick));
		close(fd);
		o = post(START, start_enc, NULL);
		assert(calls == 7 && strcmp(bt10_diag_str(o, "job"), adopted) != 0);
		strcpy(adopted, token);
		json_object_put(o);
		/* Expired snapshot MUST NOT adopt -> starts a fresh job */
		tick = 400; clients.reportStartTime[1] = 395;
		o = post(START, start_enc, NULL);
		assert(calls == 8 && strcmp(bt10_diag_str(o, "job"), adopted) != 0);
		strcpy(adopted, token);
		json_object_put(o);
		/* Legacy no-req launch clears bt10_diag_last_req so stale req1 cannot adopt */
		tick = 460; clients.reportStartTime[1] = 455;
		o = post(START, FORM, NULL);
		assert(calls == 9 && strcmp(bt10_diag_str(o, "job"), adopted) != 0);
		json_object_put(o);
		post(START, start_enc, "busy");
		/* Peerless unit-test context (source == NULL on both start and retry) adopts cleanly,
		 * while a subsequent LAN peer request cannot adopt a peerless cache entry. */
		tick = 520; clients.reportStartTime[1] = 515;
		source = NULL;
		snprintf(bad, sizeof(bad), "%s&req=%s", FORM, req2);
		o = post(START, bad, NULL);
		assert(calls == 10);
		strcpy(adopted, token);
		json_object_put(o);
		o = post(START, bad, NULL);
		assert(calls == 10 && !strcmp(bt10_diag_str(o, "job"), adopted));
		json_object_put(o);
		source = "192.168.8.10";
		post(START, bad, "busy");

		/* [2026.17 R1-BE P2-1] Full-protocol raw socket peer isolation for &req= idempotency:
		 * non-LAN VPN IPv4, native IPv6, LAN vs non-LAN isolation, and ::ffff: IPv4-mapped normalization. */
		{
			const char *req_vpn = "aaaa1111bbbb2222cccc3333dddd4444";
			const char *req_v6  = "5555eeee6666ffff7777000088889999";
			const char *req_v4m = "99998888777766665555444433332222";
			const char *req_lan = "1234567890abcdef1234567890abcdef";
			char form_vpn[96], form_v6[96], form_v4m[96], form_lan[96], peer_out[INET6_ADDRSTRLEN];

			snprintf(form_vpn, sizeof(form_vpn), "%s&req=%s", FORM, req_vpn);
			snprintf(form_v6,  sizeof(form_v6),  "%s&req=%s", FORM, req_v6);
			snprintf(form_v4m, sizeof(form_v4m), "%s&req=%s", FORM, req_v4m);
			snprintf(form_lan, sizeof(form_lan), "%s&req=%s", FORM, req_lan);

			/* 1. Two distinct non-LAN VPN IPv4 peers (10.8.0.2 vs 10.8.0.3):
			 *    cross-peer adoption MUST fail; same-peer retry MUST adopt; --peer stays NULL. */
			tick = 580; clients.reportStartTime[1] = 575;
			source = "10.8.0.2";
			o = post(START, form_vpn, NULL);
			assert(calls == 11 && !strcmp(bt10_diag_str(o, "job"), token));
			strcpy(adopted, token);
			json_object_put(o);
			fd = open(BT10_DIAG_LOCK, O_RDWR);
			assert(fd >= 0 && !flock(fd, LOCK_EX|LOCK_NB));
			source = "10.8.0.3"; post(START, form_vpn, "busy");
			source = "192.168.8.10"; post(START, form_vpn, "busy");
			source = "2001:db8::1"; post(START, form_vpn, "busy");
			source = NULL; post(START, form_vpn, "busy");
			source = "10.8.0.2";
			o = post(START, form_vpn, NULL);
			assert(calls == 11 && !strcmp(bt10_diag_str(o, "job"), adopted));
			json_object_put(o);
			close(fd);

			/* 2. Two distinct native IPv6 peers (2001:db8::1 vs 2001:db8::2):
			 *    cross-peer adoption MUST fail; same-peer (even uncompressed) MUST adopt; --peer stays NULL. */
			tick = 640; clients.reportStartTime[1] = 635;
			source = "2001:db8::1";
			o = post(START, form_v6, NULL);
			assert(calls == 12 && !strcmp(bt10_diag_str(o, "job"), token));
			strcpy(adopted, token);
			json_object_put(o);
			fd = open(BT10_DIAG_LOCK, O_RDWR);
			assert(fd >= 0 && !flock(fd, LOCK_EX|LOCK_NB));
			source = "2001:db8::2"; post(START, form_v6, "busy");
			source = "10.8.0.2"; post(START, form_v6, "busy");
			source = "192.168.8.10"; post(START, form_v6, "busy");
			source = NULL; post(START, form_v6, "busy");
			source = "2001:0db8:0000:0000::1";
			o = post(START, form_v6, NULL);
			assert(calls == 12 && !strcmp(bt10_diag_str(o, "job"), adopted));
			json_object_put(o);
			close(fd);

			/* 3. Dual-stack IPv4 <-> ::ffff: IPv4-mapped equivalence (non-LAN 192.168.50.10 & LAN 192.168.8.10). */
			tick = 700; clients.reportStartTime[1] = 695;
			source = "192.168.50.10";
			o = post(START, form_v4m, NULL);
			assert(calls == 13 && !strcmp(bt10_diag_str(o, "job"), token));
			strcpy(adopted, token);
			json_object_put(o);
			fd = open(BT10_DIAG_LOCK, O_RDWR);
			assert(fd >= 0 && !flock(fd, LOCK_EX|LOCK_NB));
			source = "::ffff:192.168.50.11"; post(START, form_v4m, "busy");
			source = "::ffff:192.168.50.10";
			o = post(START, form_v4m, NULL);
			assert(calls == 13 && !strcmp(bt10_diag_str(o, "job"), adopted));
			json_object_put(o);
			close(fd);

			tick = 760; clients.reportStartTime[1] = 755;
			source = "::ffff:192.168.8.10";
			o = post(START, form_lan, NULL);
			assert(calls == 14 && !strcmp(bt10_diag_str(o, "job"), token));
			strcpy(adopted, token);
			json_object_put(o);
			fd = open(BT10_DIAG_LOCK, O_RDWR);
			assert(fd >= 0 && !flock(fd, LOCK_EX|LOCK_NB));
			source = "192.168.8.11"; post(START, form_lan, "busy");
			source = "192.168.8.10";
			o = post(START, form_lan, NULL);
			assert(calls == 14 && !strcmp(bt10_diag_str(o, "job"), adopted));
			json_object_put(o);
			close(fd);

			/* 4. Non-socket stream (do_ssl=0 + fmemopen/tmpfile) explicit ip normalization path. */
			do_ssl = 0;
			source = NULL;
			{
				FILE *mem = fmemopen((void *)"x", 1, "r");
				FILE *tf = tmpfile();
				assert(mem && tf);
				assert(bt10_diag_idemp_peer(mem, "10.8.0.2", peer_out) == 1 && !strcmp(peer_out, "10.8.0.2"));
				assert(bt10_diag_idemp_peer(mem, "::ffff:192.168.50.10", peer_out) == 1 && !strcmp(peer_out, "192.168.50.10"));
				assert(bt10_diag_idemp_peer(mem, "2001:0db8:0000::0001", peer_out) == 1 && !strcmp(peer_out, "2001:db8::1"));
				assert(bt10_diag_idemp_peer(mem, NULL, peer_out) == 0 && peer_out[0] == '\0');
				assert(bt10_diag_idemp_peer(mem, "", peer_out) == 0 && peer_out[0] == '\0');
				assert(bt10_diag_idemp_peer(mem, "not-an-ip", peer_out) == 0 && peer_out[0] == '\0');
				assert(bt10_diag_idemp_peer(tf, "::ffff:10.8.0.9", peer_out) == 1 && !strcmp(peer_out, "10.8.0.9"));
				source = "10.8.0.7";
				assert(bt10_diag_idemp_peer(tf, "1.2.3.4", peer_out) == 1 && !strcmp(peer_out, "10.8.0.7"));
				source = "2001:0db8::2";
				assert(bt10_diag_idemp_peer(tf, "1.2.3.4", peer_out) == 1 && !strcmp(peer_out, "2001:db8::2"));
				assert(!fclose(mem) && !fclose(tf));
			}
			do_ssl = 1;
			source = "192.168.8.10";
		}
	}
	puts("PASS diagnostic CGI origin/port/POST, session, node, job, lock race, atomic JSON, report size, privacy, expiry, and &req full-protocol peer-bound idempotency");
	return 0;
}
