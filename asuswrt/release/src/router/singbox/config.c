/* Shared by BT10 httpd and rc. The browser controls the exit and an optional first hop, never the
 * listeners, DNS policy, executable arguments, paths, or kernel routes. */
#include "config.h"
#include <arpa/inet.h>
#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <json.h>
#include <signal.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <unistd.h>
#include <time.h>
#include <strings.h>

typedef struct json_object Json;
#define MASK "********"
#define PROFILE_MAX (SB_REQUEST_MAX * 2)

static Json *get(Json *o, const char *name)
{
	Json *v = NULL;
	if (o && json_object_is_type(o, json_type_object))
		json_object_object_get_ex(o, name, &v);
	return v;
}

static const char *str(Json *o, const char *name)
{
	Json *v = get(o, name);
	return v && json_object_is_type(v, json_type_string) ? json_object_get_string(v) : "";
}

static int word(const char *s, const char *allowed)
{
	size_t len = strlen(s);
	if (!len) return 0;
	for (; *allowed; allowed += strcspn(allowed, " ")) {
		allowed += strspn(allowed, " ");
		if (strcspn(allowed, " ") == len && !strncmp(s, allowed, len)) return 1;
	}
	return 0;
}

static int text_ok(Json *v, unsigned max)
{
	const char *s;
	if (!v || !json_object_is_type(v, json_type_string)) return 0;
	s = json_object_get_string(v);
	if (strlen(s) != (size_t)json_object_get_string_len(v) || strlen(s) > max)
		return 0;
	for (; *s; ++s)
		if ((unsigned char)*s < 32 || *s == 127) return 0;
	return 1;
}

static int fields(Json *o, const char *allowed)
{
	if (!o || !json_object_is_type(o, json_type_object)) return 0;
	json_object_object_foreach(o, k, v) {
		if (!v || !word(k, allowed)) return 0;
	}
	return 1;
}

static int integer(Json *v, int min, int max)
{
	return v && json_object_is_type(v, json_type_int) &&
		json_object_get_int64(v) >= min && json_object_get_int64(v) <= max;
}

static int host(const char *s)
{
	struct in6_addr a;
	if (!*s || strlen(s) > 253) return 0;
	if (inet_pton(AF_INET6, s, &a) == 1) return 1;
	for (; *s; ++s)
		if (!isalnum((unsigned char)*s) && *s != '.' && *s != '-') return 0;
	return 1;
}

static int valid_tls(Json *tls)
{
	Json *utls = get(tls, "utls"), *reality = get(tls, "reality"), *alpn = get(tls, "alpn");
	size_t i;
	if (!fields(tls, "enabled server_name utls reality alpn") ||
	    !json_object_is_type(get(tls,"enabled"), json_type_boolean)) return 0;
	if (get(tls,"server_name") && (!text_ok(get(tls,"server_name"),253) ||
	    !host(str(tls,"server_name")))) return 0;
	if (utls && (!fields(utls,"enabled fingerprint") ||
	    !json_object_is_type(get(utls,"enabled"), json_type_boolean) ||
	    !text_ok(get(utls,"fingerprint"),64))) return 0;
	if (reality && (!fields(reality,"enabled public_key short_id") ||
	    !json_object_is_type(get(reality,"enabled"), json_type_boolean) ||
	    !text_ok(get(reality,"public_key"),128) ||
	    (get(reality,"short_id") && !text_ok(get(reality,"short_id"),16)))) return 0;
	if (alpn) {
		if (!json_object_is_type(alpn,json_type_array) || json_object_array_length(alpn)>8) return 0;
		for (i=0; i < (size_t)json_object_array_length(alpn); ++i)
			if (!text_ok(json_object_array_get_idx(alpn,i),64)) return 0;
	}
	return 1;
}

static int valid_outbound(Json *o)
{
	const char *type = str(o, "type");
	Json *tls = get(o,"tls"), *ws = get(o,"transport"), *hdr = get(ws,"headers");
	if (!fields(o, "type tag server server_port username password method version uuid flow security alter_id tls transport") ||
	    !word(type, "socks http shadowsocks trojan vless vmess hysteria2") ||
	    !host(str(o,"server")) || !integer(get(o,"server_port"),1,65535)) return 0;
	json_object_object_foreach(o,k,v) {
		if (word(k,"server_port tls transport")) continue;
		if (!strcmp(k,"alter_id")) {
			if (!integer(v,0,65535)) return 0;
		} else if (!text_ok(v,1024)) return 0;
	}
	if (tls && !valid_tls(tls)) return 0;
	if (ws && (!fields(ws,"type path headers") || !text_ok(get(ws,"type"),8) ||
	    strcmp(str(ws,"type"),"ws") || (get(ws,"path") && !text_ok(get(ws,"path"),1024)) ||
	    (hdr && (!fields(hdr,"Host") || !text_ok(get(hdr,"Host"),256))))) return 0;
	if (word(type,"trojan hysteria2") && !json_object_get_boolean(get(tls,"enabled"))) return 0;
	if (word(type,"trojan hysteria2 shadowsocks") && !*str(o,"password")) return 0;
	if (!strcmp(type,"shadowsocks") && !*str(o,"method")) return 0;
	if (word(type,"vless vmess") && !*str(o,"uuid")) return 0;
	return 1;
}

static int mode_of(Json *o)
{
	const char *m = str(o,"mode");
	if (!strcmp(m,"both")) return SB_MIXED | SB_TRANSPARENT;
	if (!strcmp(m,"mixed")) return SB_MIXED;
	if (!strcmp(m,"transparent")) return SB_TRANSPARENT;
	return 0;
}

/* Only the firmware may assign tags and wire the detour. Old profiles have no
 * relay. A null/empty node, nested detour or an identical endpoint is invalid. */
static int same_endpoint(Json *a, Json *b)
{
	return a && b && !strcasecmp(str(a,"server"),str(b,"server")) &&
	       !strcmp(str(a,"type"),str(b,"type")) &&
	       json_object_get_int(get(a,"server_port")) == json_object_get_int(get(b,"server_port"));
}

static const char *chain_error(Json *profile)
{
	Json *out = get(profile,"outbound"), *relay = get(profile,"relay");
	if (!relay) return NULL;
	if (same_endpoint(relay,out)) return "Relay and outbound must differ";
	if (!strcmp(str(out,"type"),"hysteria2") && !strcmp(str(relay,"type"),"http"))
		return "Hysteria2 requires a UDP-capable relay";
	return NULL;
}

static int valid_profile(Json *o)
{
	int p = json_object_get_int(get(o,"port"));
	return fields(o,"enabled mode port outbound relay") && mode_of(o) &&
		text_ok(get(o,"mode"),16) && json_object_is_type(get(o,"enabled"),json_type_boolean) &&
		integer(get(o,"port"),1024,65535) && p != 17300 && p != SB_TRANSPARENT_PORT &&
		valid_outbound(get(o,"outbound")) && (!get(o,"relay") || valid_outbound(get(o,"relay")));
}

static Json *parse(const char *data)
{
	struct json_tokener *t = json_tokener_new_ex(12);
	Json *o;
	if (!t) return NULL;
	json_tokener_set_flags(t, JSON_TOKENER_STRICT);
	o = json_tokener_parse_ex(t, data, strlen(data)+1);
	if (json_tokener_get_error(t) != json_tokener_success ||
	    !o || !json_object_is_type(o,json_type_object)) {
		if (o) json_object_put(o);
		o = NULL;
	}
	json_tokener_free(t);
	return o;
}

static int private_dir(const char *dir)
{
	struct stat st;
	return (!mkdir(dir,0700) || errno == EEXIST) && !lstat(dir,&st) &&
	       S_ISDIR(st.st_mode) && st.st_uid == geteuid() && !(st.st_mode & 077);
}

static Json *read_private_json(const char *path)
{
	char *buf;
	FILE *fp;
	struct stat st;
	Json *o = NULL;
	int fd = open(path,O_RDONLY|O_NOFOLLOW|O_CLOEXEC|O_NONBLOCK);
	if (fd < 0) return NULL;
	if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_uid != geteuid() ||
	    (st.st_mode & 077) || st.st_size <= 0 || st.st_size > PROFILE_MAX ||
	    !(fp = fdopen(fd,"r"))) {
		close(fd);
		return NULL;
	}
	buf = calloc(1,st.st_size+1);
	if (buf && fread(buf,1,st.st_size,fp) == (size_t)st.st_size &&
	    !memchr(buf,0,st.st_size)) o = parse(buf);
	free(buf);
	fclose(fp);
	return o;
}

static Json *read_profile(void)
{
	Json *o = read_private_json(SB_PROFILE);
	if (o && (!valid_profile(o) || chain_error(o))) {
		json_object_put(o);
		o = NULL;
	}
	return o;
}

static const char *encode(Json *o)
{
	return json_object_to_json_string_ext(o,JSON_C_TO_STRING_PLAIN);
}

/* Always write and validate private files before publishing a replacement. */
static int write_temp(char *tmp, Json *o)
{
	const char *s = encode(o);
	size_t n = strlen(s), done = 0;
	int fd = mkstemp(tmp);
	if (fd < 0) return -1;
	while (done < n) {
		ssize_t r = write(fd,s+done,n-done);
		if (r < 0 && errno == EINTR) continue;
		if (r <= 0) break;
		done += r;
	}
	int ok = done == n && !fsync(fd);
	if (close(fd) || !ok) {
		unlink(tmp);
		return -1;
	}
	return 0;
}

static int replace(const char *dst, Json *o)
{
	char tmp[256];
	snprintf(tmp,sizeof(tmp),"%s.XXXXXX",dst);
	if (write_temp(tmp,o)) return -1;
	if (!rename(tmp,dst)) return 0;
	unlink(tmp);
	return -1;
}

int sb_owned(pid_t pid)
{
	char path[48];
	struct stat a, b;

	snprintf(path, sizeof(path), "/proc/%d/exe", (int)pid);
	return pid > 1 && !stat(path, &a) && !stat(SB_BINARY, &b) &&
	       a.st_ino == b.st_ino && a.st_dev == b.st_dev;
}

int sb_settings(int *enabled, int *mode, int *port)
{
	Json *o = read_profile();
	if (!o) return -1;
	*enabled = json_object_get_boolean(get(o,"enabled"));
	*mode = mode_of(o);
	*port = json_object_get_int(get(o,"port"));
	json_object_put(o);
	return 0;
}

/* Only the local AGH resolver is reachable by the built-in DNS client.
 * Resolve before checking private destinations, including domain requests. */
static const char base_config[] =
	"{\"log\":{\"level\":\"warn\",\"timestamp\":true},\"dns\":{\"servers\":[{\"type\":\"udp\","
	"\"tag\":\"adguard\",\"server\":\"127.0.0.1\",\"server_port\":53}],\"final\":\"adguard\","
	"\"disable_cache\":true},\"inbounds\":[],\"outbounds\":[],"
	"\"route\":{\"default_domain_resolver\":\"adguard\",\"rules\":[{\"port\":[53,853],"
	"\"action\":\"reject\"},{\"action\":\"resolve\",\"server\":\"adguard\","
	"\"strategy\":\"prefer_ipv4\"},{\"ip_is_private\":true,\"action\":\"reject\"},"
	"{\"ip_cidr\":[\"0.0.0.0/8\",\"127.0.0.0/8\",\"100.64.0.0/10\",\"169.254.0.0/16\","
	"\"192.0.0.0/24\",\"192.0.2.0/24\",\"198.18.0.0/15\",\"198.51.100.0/24\","
	"\"203.0.113.0/24\",\"224.0.0.0/3\",\"::/128\",\"::1/128\",\"fe80::/10\",\"ff00::/8\"],"
	"\"action\":\"reject\"}],\"final\":\"proxy\"}}";

static void listener(Json *root, const char *type, const char *ip, int port)
{
	Json *in = json_object_new_object();
	json_object_object_add(in,"type",json_object_new_string(type));
	json_object_object_add(in,"tag",json_object_new_string(type));
	json_object_object_add(in,"listen",json_object_new_string(ip));
	json_object_object_add(in,"listen_port",json_object_new_int(port));
	json_object_object_add(in,"bind_interface",json_object_new_string("br0"));
	json_object_array_add(get(root,"inbounds"),in);
}

static Json *runtime(Json *profile, const char *ip)
{
	struct in_addr addr;
	Json *root, *out;
	int mode = mode_of(profile);
	if (!ip || inet_pton(AF_INET,ip,&addr)!=1 || !addr.s_addr ||
	    (ntohl(addr.s_addr)>>24)==127 || IN_MULTICAST(ntohl(addr.s_addr))) return NULL;
	root = parse(base_config);
	if (!root) return NULL;
	if (mode & SB_MIXED)
		listener(root,"mixed",ip,json_object_get_int(get(profile,"port")));
	if (mode & SB_TRANSPARENT)
		listener(root,"tproxy","::",SB_TRANSPARENT_PORT);
	out = parse(encode(get(profile,"outbound")));
	if (!out) {
		json_object_put(root);
		return NULL;
	}
	json_object_object_add(out,"tag",json_object_new_string("proxy"));
	json_object_array_add(get(root,"outbounds"),out);
	if (get(profile,"relay")) {
		Json *relay = parse(encode(get(profile,"relay")));
		if (!relay) {
			json_object_put(root);
			return NULL;
		}
		json_object_object_add(relay,"tag",json_object_new_string("relay"));
		json_object_array_add(get(root,"outbounds"),relay);
		json_object_object_add(out,"detour",json_object_new_string("relay"));
		/* A detour normally delegates name resolution to the first hop.
		 * Keep even the exit server lookup on our local AdGuard Home. */
		json_object_object_add(out,"domain_resolver",json_object_new_string("adguard"));
	}
	return root;
}

int sb_render(const char *lan_ip)
{
	Json *p = read_profile(), *root;
	int result = -1;
	if (!p) return -1;
	if (json_object_get_boolean(get(p,"enabled")) && private_dir(SB_RUNTIME)) {
		root = runtime(p,lan_ip);
		if (root) {
			result = replace(SB_CONFIG,root);
			json_object_put(root);
		}
	}
	json_object_put(p);
	return result;
}

/* No shell or client-supplied file names. Keep checker diagnostics private:
 * some upstream error messages quote parts of the user's outbound. */
static int check(Json *profile, const char *ip)
{
	char tmp[] = SB_RUNTIME "/check.XXXXXX";
	Json *config = runtime(profile,ip);
	int status = 0, ok = 0, i;
	pid_t pid;
	if (!config) return 0;
	int written = write_temp(tmp,config);
	json_object_put(config);
	if (written) return 0;
	sigset_t set, saved;
	sigemptyset(&set);
	sigaddset(&set,SIGCHLD);
	if (sigprocmask(SIG_BLOCK,&set,&saved)) {
		unlink(tmp);
		return 0;
	}
	pid = fork();
	if (pid == 0) {
		sigprocmask(SIG_SETMASK,&saved,NULL);
		int fd = open("/dev/null",O_RDWR);
		if (fd < 0) _exit(126);
		for (i=0; i<3; ++i) if (dup2(fd,i)<0) _exit(126);
		for (i=3; i<1024; ++i) close(i);
		execl(SB_BINARY, "sing-box", "check", "-c",tmp,(char *)NULL);
		_exit(127);
	}
	if (pid > 0) {
		for (i=0; i<100; ++i) {
			pid_t r = waitpid(pid,&status,WNOHANG);
			if (r == pid) {
				ok = WIFEXITED(status) && !WEXITSTATUS(status);
				break;
			}
			if (r < 0 && errno != EINTR) break;
			usleep(50000);
		}
		if (i == 100) {
			kill(pid,SIGKILL);
			while (waitpid(pid,NULL,0)<0 && errno==EINTR) {}
		}
	}
	sigprocmask(SIG_SETMASK,&saved,NULL);
	unlink(tmp);
	return ok;
}

static void redact(Json *out)
{
	if (get(out,"password"))
		json_object_object_add(out,"password",json_object_new_string(MASK));
	if (get(out,"uuid"))
		json_object_object_add(out,"uuid",json_object_new_string(MASK));
}

/* json-c 0.12 in the SDK predates json_object_equal. Ignore key order. */
static int same(Json *a, Json *b)
{
	if (!a || !b) return a == b;
	if (json_object_get_type(a) != json_object_get_type(b)) return 0;
	if (!json_object_is_type(a,json_type_object)) return !strcmp(encode(a),encode(b));
	if (json_object_object_length(a) != json_object_object_length(b)) return 0;
	json_object_object_foreach(a,k,v) {
		if (!same(v,get(b,k))) return 0;
	}
	return 1;
}

static int same_peer(Json *out, Json *old)
{
	return same_endpoint(out,old) && !strcmp(str(out,"username"),str(old,"username")) &&
	       same(get(old,"tls"),get(out,"tls")) && same(get(old,"transport"),get(out,"transport"));
}

static int reuse_credentials(Json *out, Json *old)
{
	static const char *const secrets[] = {"password","uuid",NULL};
	const char *const *key;
	for (key=secrets; *key; ++key) {
		if (strcmp(str(out,*key),MASK)) continue;
		/* A masked token is never a credential for a different destination. */
		if (!*str(old,*key) || !same_peer(out,old)) return 0;
		json_object_object_add(out,*key,json_object_get(get(old,*key)));
	}
	return 1;
}

static Json *status_response(Json *profile, const char *ip, int running)
{
	Json *out = get(profile,"outbound");
	Json *response = json_object_new_object();
	if (out) redact(out);
	Json *relay = get(profile,"relay");
	if (relay) {
		redact(relay);
		json_object_object_add(response,"relay",json_object_get(relay));
	}
	json_object_object_add(response,"version",json_object_new_string(SB_VERSION));
	json_object_object_add(response,"running",json_object_new_boolean(running));
	json_object_object_add(response,"failed",json_object_new_boolean(!running && !access(SB_RUNTIME "/failed",F_OK)));
	json_object_object_add(response,"lan_ip",json_object_new_string(ip ? ip : ""));
	json_object_object_add(response,"enabled",json_object_new_boolean(json_object_get_boolean(get(profile,"enabled"))));
	json_object_object_add(response,"mode",json_object_new_string(profile ? str(profile,"mode") : "mixed"));
	json_object_object_add(response,"port",json_object_new_int(profile ? json_object_get_int(get(profile,"port")) : 7890));
	json_object_object_add(response,"outbound",out ? json_object_get(out) : NULL);
	return response;
}

#include "probe.h"
#include "probe_job.h"

char *sb_request(const char *body, const char *lan_ip, int running,
                 int http_port, int https_port, int *notify)
{
	const char *err = NULL, *action;
	char *response;
	int lock = -1, port;
	Json *old = NULL, *p = NULL, *result = NULL;
	*notify = 0;
	if (!body) {
		old = read_profile();
		result = status_response(old,lan_ip,running);
		goto done;
	}
	if (strlen(body) > SB_REQUEST_MAX || !(p = parse(body)) ||
	    !text_ok(get(p,"action"),12)) {
		err = "Invalid JSON request";
		goto done;
	}
	action = str(p,"action");
	if (!strcmp(action,"result")) {
		result = probe_result(p,&err);
		goto done;
	}
	if (!private_dir(SB_RUNTIME) || (lock=open(SB_RUNTIME "/lock",
	    O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600))<0 || flock(lock,LOCK_EX|LOCK_NB)) {
		err = "Service busy or runtime directory unavailable";
		goto done;
	}
	old = read_profile();
	if (!strcmp(action,"share")) {
		/* The normal GET always masks secrets. This authenticated POST exports
		 * only the explicitly selected node, never a chain or runtime config. */
		const char *target = str(p,"target");
		if (!fields(p,"action target") || !text_ok(get(p,"target"),8) ||
		    !word(target,"outbound relay") || !get(old,target)) {
			err = "No saved node to share";
		} else {
			result = json_object_new_object();
			json_object_object_add(result,"node",json_object_get(get(old,target)));
		}
		goto done;
	}
	int testing = !strcmp(action,"test");
	int validate_only = !strcmp(action,"check");
	if (testing || validate_only || !strcmp(action,"save")) {
		json_object_object_del(p,"action");
		if (!valid_profile(p)) {
			err = "Invalid node, mode, port or unsupported option";
			goto done;
		}
		err = chain_error(p);
		if (err) goto done;
		Json *out = get(p,"outbound"), *relay = get(p,"relay");
		if (relay && !same_peer(relay,get(old,"relay")) &&
		    (!strcmp(str(out,"password"),MASK) || !strcmp(str(out,"uuid"),MASK))) {
			err = "Re-enter outbound credentials after changing the relay";
			goto done;
		}
		if (!reuse_credentials(out,get(old,"outbound")) ||
		    (relay && !reuse_credentials(relay,get(old,"relay")))) {
			err = "Re-enter credentials after changing the node or TLS settings";
			goto done;
		}
	} else if (word(action,"start stop restart") && fields(p,"action")) {
		int enabled = strcmp(action,"stop") != 0;
		if (!old) {
			if (enabled) err = "Save a node first";
			else *notify = -1;
			goto done;
		}
		json_object_put(p);
		p = json_object_get(old);
		json_object_object_add(p,"enabled",json_object_new_boolean(enabled));
	} else {
		err = "Unknown action";
		goto done;
	}
	if (testing) {
		result = start_probe(p,lan_ip,&err);
		goto done;
	}
	port = json_object_get_int(get(p,"port"));
	if ((mode_of(p)&SB_MIXED) && (port == http_port || port == https_port) &&
	    (validate_only || json_object_get_boolean(get(p,"enabled")))) {
		err = "Port is used by router management";
		goto done;
	}
	if ((validate_only || json_object_get_boolean(get(p,"enabled")) || p != old)
	    && !check(p,lan_ip)) {
		err = "sing-box check failed. Verify node and TLS settings";
		goto done;
	}
	if (validate_only) goto done;
	if (strlen(encode(p)) > PROFILE_MAX || !private_dir(SB_DIR) || replace(SB_PROFILE,p)) {
		err = "Could not save profile to JFFS";
		goto done;
	}
	*notify = json_object_get_boolean(get(p,"enabled")) ? 1 : -1;
done:
	if (lock >= 0) close(lock);
	if (!result) result = json_object_new_object();
	json_object_object_add(result,"ok",json_object_new_boolean(!err));
	json_object_object_add(result,"error",json_object_new_string(err ? err : ""));
	response = strdup(encode(result));
	json_object_put(result);
	if (old) json_object_put(old);
	if (p) json_object_put(p);
	return response;
}
