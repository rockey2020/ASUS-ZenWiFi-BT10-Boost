#ifndef BT10_DIAG_HTTP_H
#define BT10_DIAG_HTTP_H

#include <arpa/inet.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include "bt10_diag_request.h"
#include "../shared/bt10_diag.h"

#define BT10_DIAG_WORKER "/usr/sbin/bt10-diag"

/* Never stall the single-threaded web server on an AiMesh update. */
#ifndef BT10_DIAG_CFG_LOCK
#define BT10_DIAG_CFG_LOCK "/var/lock/" CFG_FILE_LOCK ".lock"
#endif
static int bt10_diag_peer(const char *mac, char ip[INET_ADDRSTRLEN])
{
	struct flock lock = { .l_type = F_RDLCK, .l_whence = SEEK_SET };
	struct shmid_ds st;
	int id, ok = 0;
	int fd = open(BT10_DIAG_CFG_LOCK, O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
	if (fd < 0) return 0;
	if (!fcntl(fd, F_SETLK, &lock)) {
		id = shmget((key_t)KEY_SHM_CFG, sizeof(CM_CLIENT_TABLE), 0);
		if (id >= 0 && !shmctl(id, IPC_STAT, &st) && st.shm_segsz == sizeof(CM_CLIENT_TABLE))
			ok = bt10_peer_locked(id, mac, ip, 1);
	}
	close(fd);
	return ok;
}

static int bt10_diag_fresh(json_object *o, long long now)
{
	long long t = json_object_get_int64(bt10_diag_field(o, "uptime"));
	int ttl = !strcmp(bt10_diag_str(o, "state"), "running") ?
	          BT10_DIAG_RUNNING_TTL : BT10_DIAG_TTL;
	return t <= now && now - t < ttl;
}

static int bt10_diag_token(char job[33])
{
	static const char hex[] = "0123456789abcdef";
	char raw[16];
	unsigned int i;
	int fd = open("/dev/urandom", O_RDONLY|O_CLOEXEC);
	if (fd < 0) return 0;
	i = bt10_diag_read_all(fd, raw, sizeof(raw));
	close(fd);
	if (!i) return 0;
	for (i = 0; i < sizeof(raw); i++) {
		unsigned char v = raw[i];
		job[2*i] = hex[v >> 4];
		job[2*i+1] = hex[v & 15];
	}
	job[32] = 0;
	return 1;
}

/* Process-local idempotency cache for client retry adoption (zero disk state). */
static struct {
	char req[33];
	char node[18];
	char job[33];
	char peer[INET6_ADDRSTRLEN];
} bt10_diag_last_req;

/* Full-protocol raw socket peer identity for &req= idempotency binding
 * (LAN IPv4, VPN IPv4, native IPv6, with ::ffff:a.b.c.d normalized to IPv4).
 * Distinct from bt10_request_peer(), which remains strictly LAN-only for --peer. */
static int bt10_diag_idemp_peer(FILE *stream, const char *ip, char out[INET6_ADDRSTRLEN])
{
	struct sockaddr_storage ss;
	socklen_t len = sizeof(ss);
	int fd = stream ? fileno(stream) : -1;
	out[0] = '\0';
#ifdef RTCONFIG_HTTPS
	if (do_ssl) fd = ssl_stream_fd;
#endif
	if (fd >= 0 && getpeername(fd, (struct sockaddr *)&ss, &len) == 0) {
		if (ss.ss_family == AF_INET && len >= (socklen_t)sizeof(struct sockaddr_in)) {
			return inet_ntop(AF_INET, &((struct sockaddr_in *)&ss)->sin_addr,
			                 out, INET6_ADDRSTRLEN) != NULL;
		}
		if (ss.ss_family == AF_INET6 && len >= (socklen_t)sizeof(struct sockaddr_in6)) {
			const struct in6_addr *a6 = &((struct sockaddr_in6 *)&ss)->sin6_addr;
			if (IN6_IS_ADDR_V4MAPPED(a6)) {
				struct in_addr v4;
				memcpy(&v4, &a6->s6_addr[12], sizeof(v4));
				return inet_ntop(AF_INET, &v4, out, INET6_ADDRSTRLEN) != NULL;
			}
			return inet_ntop(AF_INET6, a6, out, INET6_ADDRSTRLEN) != NULL;
		}
		return 0;
	}
	if (ip && ip[0]) {
		struct in_addr v4;
		struct in6_addr v6;
		if (inet_pton(AF_INET, ip, &v4) == 1)
			return inet_ntop(AF_INET, &v4, out, INET6_ADDRSTRLEN) != NULL;
		if (inet_pton(AF_INET6, ip, &v6) == 1) {
			if (IN6_IS_ADDR_V4MAPPED(&v6)) {
				memcpy(&v4, &v6.s6_addr[12], sizeof(v4));
				return inet_ntop(AF_INET, &v4, out, INET6_ADDRSTRLEN) != NULL;
			}
			return inet_ntop(AF_INET6, &v6, out, INET6_ADDRSTRLEN) != NULL;
		}
	}
	return 0;
}

static int bt10_diag_start_form(char *body, char mac[18], char req_out[33])
{
	int has_node = 0, has_req = 0;
	char *p = body;
	req_out[0] = '\0';
	if (!strstr(body, "&req=") && strncmp(body, "req=", 4) != 0)
		return bt10_probe_form(body, mac);
	for (;;) {
		char *amp = strchr(p, '&');
		if (amp) *amp = '\0';
		if (!*p) return 0;
		if (!strncmp(p, "node=", 5)) {
			if (has_node || !bt10_probe_form(p, mac)) return 0;
			has_node = 1;
		} else if (!strncmp(p, "req=", 4)) {
			if (has_req || !bt10_diag_job(p + 4)) return 0;
			memcpy(req_out, p + 4, 33);
			has_req = 1;
		} else {
			return 0;
		}
		if (!amp) break;
		p = amp + 1;
		if (!*p) return 0;
	}
	return has_node && has_req;
}

/* The worker takes this lock after exec. A fresh running record bridges
 * the gap between dropping our lock and the worker getting scheduled. */
static const char *bt10_diag_launch(FILE *stream, char mac[18], char job[33],
                                    const char *ip, const char *req)
{
	char client[INET_ADDRSTRLEN];
	char idemp_peer[INET6_ADDRSTRLEN];
	char *args[] = { BT10_DIAG_WORKER, mac, job, NULL, NULL };
	const char *error = "unavailable";
	struct stat st;
	json_object *o;
	pid_t pid = 0;
	int has_client, fd;
	memset(client, 0, sizeof(client));
	memset(idemp_peer, 0, sizeof(idemp_peer));
	has_client = bt10_request_peer(stream, ip, client);
	if (!has_client)
		memset(client, 0, sizeof(client));
	if (!bt10_diag_idemp_peer(stream, NULL, idemp_peer))
		memset(idemp_peer, 0, sizeof(idemp_peer));
	/* Lockless idempotent retry adoption before taking BT10_DIAG_LOCK. */
	if (req && req[0] && bt10_diag_last_req.req[0] &&
	    !strcmp(req, bt10_diag_last_req.req) &&
	    !strcmp(mac, bt10_diag_last_req.node) &&
	    ((!bt10_diag_last_req.peer[0] && !idemp_peer[0]) ||
	     (bt10_diag_last_req.peer[0] && idemp_peer[0] && !strcmp(idemp_peer, bt10_diag_last_req.peer)))) {
		o = bt10_diag_read();
		if (o) {
			const char *state = bt10_diag_str(o, "state");
			const char *onode = bt10_diag_str(o, "node");
			const char *ojob = bt10_diag_str(o, "job");
			int adopt = onode && ojob && state &&
			            !strcmp(onode, mac) &&
			            !strcmp(ojob, bt10_diag_last_req.job) &&
			            bt10_diag_fresh(o, uptime()) &&
			            (!strcmp(state, "running") || !strcmp(state, "done") || !strcmp(state, "partial"));
			json_object_put(o);
			if (adopt) {
				memcpy(job, bt10_diag_last_req.job, 33);
				return NULL;
			}
		}
	}
	fd = open(BT10_DIAG_LOCK, O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK, 0600);
	if (fd < 0) return error;
	if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid || (st.st_mode & 0077))
		goto out;
	if (flock(fd, LOCK_EX|LOCK_NB)) {
		if (errno == EWOULDBLOCK) error = "busy";
		goto out;
	}
	o = bt10_diag_read();
	if (o) {
		int running = !strcmp(bt10_diag_str(o, "state"), "running") &&
		              bt10_diag_fresh(o, uptime());
		json_object_put(o);
		if (running) {
			error = "busy";
			goto out;
		}
	}
	if (access(BT10_DIAG_WORKER, X_OK) || !bt10_diag_token(job) ||
	    !bt10_diag_write(mac, job, "running", 0, NULL, uptime()))
		goto out;
	if (has_client)
		args[3] = client;
	if (_eval(args, NULL, 0, &pid) == 0) {
		if (req && req[0]) {
			memcpy(bt10_diag_last_req.req, req, 33);
			memcpy(bt10_diag_last_req.node, mac, 18);
			memcpy(bt10_diag_last_req.job, job, 33);
			memcpy(bt10_diag_last_req.peer, idemp_peer, sizeof(bt10_diag_last_req.peer));
		} else {
			memset(&bt10_diag_last_req, 0, sizeof(bt10_diag_last_req));
		}
		error = NULL;
	} else
		unlink(BT10_DIAG_FILE);
out:
	close(fd);
	return error;
}

/* httpd calls input and output sequentially for each request. Reset all
 * response state on entry as well as on completion. */
static json_object *bt10_diag_result;
static const char *bt10_diag_error;

static void bt10_diag_input(char *url, FILE *stream, int len, char *boundary)
{
	extern int auth_result;
	char body[BT10_DIAG_FORM_MAX+1], mac[18], ip[INET_ADDRSTRLEN], job[33], req[33];
	char *sep;
	const char *role;
	int poll = !strcmp(url, "bt10_diag_status.cgi");
	json_object *o;
	(void)boundary;
	if (bt10_diag_result) json_object_put(bt10_diag_result);
	bt10_diag_result = NULL;
	bt10_diag_error = "invalid";
	if (!bt10_diag_route(url) || len <= 0 || len > BT10_DIAG_FORM_MAX ||
	    fread(body, 1, len, stream) != (size_t)len || memchr(body, 0, len))
		return;
	body[len] = 0;
	req[0] = '\0';
	role = nvram_safe_get("re_mode");
	if (auth_result || (*role && strcmp(role, "0"))) {
		bt10_diag_error = "unavailable";
		return;
	}
	if (poll) {
		sep = strstr(body, "&job=");
		if (!sep || !bt10_diag_job(sep+5)) return;
		*sep = 0;
		memcpy(job, sep+5, sizeof(job));
		if (!bt10_probe_form(body, mac)) return;
	} else {
		if (!bt10_diag_start_form(body, mac, req)) return;
	}
	if (!bt10_diag_peer(mac, ip)) {
		bt10_diag_error = "unavailable";
		return;
	}
	if (poll) {
		o = bt10_diag_read();
		if (!o || strcmp(bt10_diag_str(o, "node"), mac) ||
		    strcmp(bt10_diag_str(o, "job"), job) || !bt10_diag_fresh(o, uptime())) {
			if (o) json_object_put(o);
			bt10_diag_error = "expired";
			return;
		}
		json_object_object_del(o, "uptime");
		const char *report = bt10_diag_str(o, "report");
		if (report) {
			/* This line is stamped by the CAP, before any RE-provided text. */
			const char *peer = strstr(report, "\nPEER state=");
			const char *state = peer && !strncmp(peer, "\nPEER state=done ", sizeof("\nPEER state=done ")-1) ? "done" :
			                    peer && !strncmp(peer, "\nPEER state=partial ", sizeof("\nPEER state=partial ")-1) ? "partial" : "unavailable";
			json_object_object_add(o, "peer_state", json_object_new_string(state));
		}
	} else {
		bt10_diag_error = bt10_diag_launch(stream, mac, job, ip, req);
		if (bt10_diag_error) return;
		o = json_object_new_object();
		if (!o) return;
		json_object_object_add(o, "job", json_object_new_string(job));
	}
	json_object_object_add(o, "ok", json_object_new_boolean(1));
	bt10_diag_result = o;
}

static void bt10_diag_output(char *url, FILE *stream)
{
	(void)url;
	if (bt10_diag_result) {
		const char *s = json_object_to_json_string_ext(bt10_diag_result, JSON_C_TO_STRING_PLAIN);
		fputs(s ? s : "{\"ok\":false,\"error\":\"unavailable\"}", stream);
		json_object_put(bt10_diag_result);
		bt10_diag_result = NULL;
	} else {
		fprintf(stream, "{\"ok\":false,\"error\":\"%s\"}",
		        bt10_diag_error ? bt10_diag_error : "unavailable");
	}
	bt10_diag_error = NULL;
}

#endif
