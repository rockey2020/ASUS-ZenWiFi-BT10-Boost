/* BT10 CAP diagnostics. Only accept an online AiMesh node's identity.
 * The worker takes its address exclusively from cfg_server's client table. */
#include "../shared/bt10_probe.h"
#include <sys/file.h>
#include <sys/stat.h>
#include <fcntl.h>
#include <unistd.h>

/* Caller holds the cfg_server lock while reading this table. */
static int bt10_peer_locked(int id, const char *mac, char ip[INET_ADDRSTRLEN], int unique)
{
	int i, ok = 0;
	struct in_addr lan, mask, addr;
	P_CM_CLIENT_TABLE c;
	time_t now = uptime();

	if (inet_pton(AF_INET, nvram_safe_get("lan_ipaddr"), &lan) != 1 ||
	    inet_pton(AF_INET, nvram_safe_get("lan_netmask"), &mask) != 1)
		return 0;
	if (id >= 0 && (c = shmat(id, NULL, SHM_RDONLY)) != (void *)-1) {
		for (i = 1; i < c->count && i < CFG_CLIENT_NUM; ++i) {
			char node[18];
			unsigned char *m = c->realMacAddr[i];
			snprintf(node, sizeof(node), "%02X:%02X:%02X:%02X:%02X:%02X",
				m[0],m[1],m[2],m[3],m[4],m[5]);
			if (strcmp(node, mac) || c->reportStartTime[i] <= 0 ||
			    c->reportStartTime[i] > now || now - c->reportStartTime[i] >= OFFLINE_THRESHOLD)
				continue;
			memcpy(&addr, c->ipAddr[i], sizeof(addr));
			/* A diagnostic selects a single CAP client by management MAC.
			 * Reject incomplete tables, ambiguous peers and the CAP itself. */
			if (unique) {
				int j;
				if (c->count > CFG_CLIENT_NUM || !memcmp(m, c->realMacAddr[0], 6))
					break;
				for (j = 1; j < c->count; ++j) {
					if (j == i) continue;
					if (!memcmp(m, c->realMacAddr[j], 6) ||
					    (!memcmp(&addr, c->ipAddr[j], sizeof(addr)) &&
					     c->reportStartTime[j] > 0 && c->reportStartTime[j] <= now &&
					     now - c->reportStartTime[j] < OFFLINE_THRESHOLD))
						break;
				}
				if (j < c->count) break;
			}
			ok = bt10_on_lan(ntohl(addr.s_addr), ntohl(lan.s_addr), ntohl(mask.s_addr)) &&
				inet_ntop(AF_INET, &addr, ip, INET_ADDRSTRLEN) != NULL;
			break;
		}
		shmdt(c);
	}
	return ok;
}

static int bt10_peer(const char *mac, char ip[INET_ADDRSTRLEN])
{
	int id, ok, lock = file_lock(CFG_FILE_LOCK);
	if (lock < 0) return 0;
	id = shmget((key_t)KEY_SHM_CFG, sizeof(CM_CLIENT_TABLE), 0);
	ok = bt10_peer_locked(id, mac, ip, 0);
	file_unlock(lock);
	return ok;
}

/* Neither a form field nor an HTTP header may select a second target.
 * HTTPS uses a cookie stream. Use the original accepted socket there. */
static int bt10_request_peer(FILE *stream, const char *node, char client[INET_ADDRSTRLEN])
{
	struct sockaddr_storage ss;
	struct in_addr addr, lan, mask;
	socklen_t len = sizeof(ss);
	int fd = fileno(stream);
#ifdef RTCONFIG_HTTPS
	if (do_ssl) fd = ssl_stream_fd;
#endif
	if (fd < 0 || getpeername(fd, (struct sockaddr *)&ss, &len))
		return 0;
	if (ss.ss_family == AF_INET && len == sizeof(struct sockaddr_in))
		addr = ((struct sockaddr_in *)&ss)->sin_addr;
	else if (ss.ss_family == AF_INET6 && len == sizeof(struct sockaddr_in6) &&
	         IN6_IS_ADDR_V4MAPPED(&((struct sockaddr_in6 *)&ss)->sin6_addr))
		memcpy(&addr, &((struct sockaddr_in6 *)&ss)->sin6_addr.s6_addr[12], sizeof(addr));
	else
		return 0;
	return inet_pton(AF_INET, nvram_safe_get("lan_ipaddr"), &lan) == 1 &&
		inet_pton(AF_INET, nvram_safe_get("lan_netmask"), &mask) == 1 &&
		bt10_on_lan(ntohl(addr.s_addr), ntohl(lan.s_addr), ntohl(mask.s_addr)) &&
		inet_ntop(AF_INET, &addr, client, INET_ADDRSTRLEN) && strcmp(client, node);
}

static int bt10_started;

static void bt10_probe_input(char *url, FILE *stream, int len, char *boundary)
{
	extern int auth_result;
	char buf[64], mac[18], ip[INET_ADDRSTRLEN];
	char client[INET_ADDRSTRLEN];
	char *args[] = {"/usr/sbin/bt10-probe", mac, ip, NULL, NULL};
	pid_t pid = 0;
	int fd;
	(void)url;
	(void)boundary;
	bt10_started = 0;
	if (auth_result || nvram_match("re_mode", "1") || len <= 0 || (size_t)len >= sizeof(buf) ||
	    fread(buf, 1, len, stream) != (size_t)len || memchr(buf, 0, len))
		return;
	buf[len] = 0;
	if (!bt10_probe_form(buf, mac) || !bt10_peer(mac, ip))
		return;
	/* Advisory busy indication. The worker enforces exclusivity across sessions. */
	fd = open(BT10_PROBE_LOCK, O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW, 0600);
	if (fd < 0)
		return;
	if (flock(fd, LOCK_EX|LOCK_NB)) {
		close(fd);
		return;
	}
	close(fd);
	if (bt10_request_peer(stream, ip, client))
		args[3] = client;
	bt10_started = _eval(args, NULL, 0, &pid) == 0;
}

static void bt10_probe_output(char *url, FILE *stream)
{
	(void)url;
	fputs(bt10_started ? "{\"ok\":true}" : "{\"ok\":false}", stream);
	bt10_started = 0;
}

/* Snapshots are atomically replaced by the workers. Never follow a link,
 * wait on a pipe or expose arbitrary tmp contents through httpd. */
static char *bt10_snapshot_text(const char *path)
{
	struct stat st;
	int fd = open(path, O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
	char *buf = NULL;
	if (fd < 0) return NULL;
	if (!fstat(fd, &st) && S_ISREG(st.st_mode) && st.st_uid == 0 &&
	    !(st.st_mode & 0077) && st.st_size > 0 && st.st_size <= 65536 &&
	    (buf = malloc(st.st_size+1)) != NULL) {
		if (read(fd, buf, st.st_size) != st.st_size || memchr(buf, 0, st.st_size)) {
			free(buf);
			buf = NULL;
		} else
			buf[st.st_size] = 0;
	}
	close(fd);
	return buf;
}

static json_object *bt10_snapshot(const char *path)
{
	char *buf = bt10_snapshot_text(path);
	json_object *obj = buf ? json_tokener_parse(buf) : NULL;
	free(buf);
	if (obj && !json_object_is_type(obj, json_type_object)) {
		json_object_put(obj);
		return NULL;
	}
	return obj;
}

#include "bt10_bh_status.h"

static void bt10_status(char *url, FILE *stream)
{
	extern int auth_result;
	json_object *root, *channels;
	char name[32];
	int i;
	(void)url;
	if (auth_result || nvram_match("re_mode", "1")) {
		fputs("{}", stream);
		return;
	}
	root = json_object_new_object();
	channels = json_object_new_array();
	for (i = 0; i < 3; ++i) {
		snprintf(name, sizeof(name), "wl%d_chanspec", i);
		json_object_array_add(channels, json_object_new_string(nvram_safe_get(name)));
	}
	json_object_object_add(root, "channels", channels);
	json_object_object_add(root, "uptime", json_object_new_int(uptime()));
	json_object_object_add(root, "configured", json_object_new_boolean(nvram_get_int("smarthaul_enable") == 1));
	json_object_object_add(root, "smart", bt10_snapshot("/tmp/bt10-smarthaul.json"));
	json_object_object_add(root, "queues", bt10_bhd_status());
	json_object_object_add(root, "probe", bt10_snapshot(BT10_PROBE_FILE));
	fputs(json_object_to_json_string(root), stream);
	json_object_put(root);
}
