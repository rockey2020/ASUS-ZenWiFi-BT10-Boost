/* Shared by BT10 httpd and rc. The browser controls node pairs and region assignments, never the
 * listeners, DNS policy, executable arguments, paths, or kernel routes. */
#include "config.h"
#include "wan_dns.h"
#include <arpa/inet.h>
#include <netdb.h>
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
/* Keep the old limit on small actions. Rules and node pairs with ALPN
 * lists or HTTP headers may use the full HTTP request budget. */
#define ITEM_REQUEST_MAX 12288
/* Budget for each saved pair plus policy and catalog metadata. */
#define PROFILE_MAX (SB_REQUEST_MAX * (SB_NODE_LIMIT + 2))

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

static int valid_pins(Json *pins)
{
	if (!json_object_is_type(pins,json_type_array) || json_object_array_length(pins)!=1) return 0;
	Json *pin=json_object_array_get_idx(pins,0);
	if (!text_ok(pin,44)) return 0;
	const char *value=json_object_get_string(pin);
	return strlen(value)==44 && value[43]=='=' && strchr("AEIMQUYcgkosw048",value[42]) &&
	       strspn(value,"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/")==43;
}

/* Retain the legacy schema for reading existing catalogs only. */
static int legacy_tls(Json *tls)
{
	Json *utls = get(tls, "utls"), *reality = get(tls, "reality"), *alpn = get(tls, "alpn");
	size_t i;
	if (!fields(tls, "enabled server_name utls reality alpn certificate_public_key_sha256") ||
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
	Json *pins = get(tls,"certificate_public_key_sha256");
	if (pins && (reality || !json_object_get_boolean(get(tls,"enabled")) || !valid_pins(pins))) return 0;
	if (alpn) {
		if (!json_object_is_type(alpn,json_type_array) || json_object_array_length(alpn)>8) return 0;
		for (i=0; i < (size_t)json_object_array_length(alpn); ++i)
			if (!text_ok(json_object_array_get_idx(alpn,i),64)) return 0;
	}
	return 1;
}

/* Hysteria and some VLESS importers pin the entire leaf certificate.
 * This is distinct from sing-box's DER public key hash. Preserve both
 * across edits, but never pass the sharing metadata to the core. */
static int valid_cert_fingerprint(Json *o)
{
	const char *s=str(o,"bt10_cert_sha256");
	if (!text_ok(get(o,"bt10_cert_sha256"),95) || strlen(s)!=95 ||
	    !word(str(o,"type"),"hysteria2 vless") ||
	    !get(get(o,"tls"),"certificate_public_key_sha256")) return 0;
	for (int i=0; i<95; i++)
		if (i%3==2 ? s[i]!=':' : !isxdigit((unsigned char)s[i])) return 0;
	return 1;
}

static int legacy_outbound(Json *o)
{
	const char *type = str(o, "type");
	Json *tls = get(o,"tls"), *ws = get(o,"transport"), *hdr = get(ws,"headers");
	if (!fields(o, "type tag server server_port username password method version uuid flow security alter_id tls transport bt10_cert_sha256") ||
	    !word(type, "socks http shadowsocks trojan vless vmess hysteria2") ||
	    !host(str(o,"server")) || !integer(get(o,"server_port"),1,65535)) return 0;
	json_object_object_foreach(o,k,v) {
		if (word(k,"server_port tls transport")) continue;
		if (!strcmp(k,"alter_id")) {
			if (!integer(v,0,65535)) return 0;
		} else if (!text_ok(v,1024)) return 0;
	}
	if (tls && !legacy_tls(tls)) return 0;
	if (get(o,"bt10_cert_sha256") && !valid_cert_fingerprint(o)) return 0;
	if (ws && (!fields(ws,"type path headers") || !text_ok(get(ws,"type"),8) ||
	    strcmp(str(ws,"type"),"ws") || (get(ws,"path") && !text_ok(get(ws,"path"),1024)) ||
	    (hdr && (!fields(hdr,"Host") || !text_ok(get(hdr,"Host"),256))))) return 0;
	if (word(type,"trojan hysteria2") && !json_object_get_boolean(get(tls,"enabled"))) return 0;
	if (word(type,"trojan hysteria2 shadowsocks") && !*str(o,"password")) return 0;
	if (!strcmp(type,"shadowsocks") && !*str(o,"method")) return 0;
	if (word(type,"vless vmess") && !*str(o,"uuid")) return 0;
	return 1;
}

#include "outbound.h"

static int valid_outbound(Json *o)
{
	return client_outbound(o) || legacy_outbound(o);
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

static const char *chain_error(Json *profile, int draft)
{
	Json *out = get(profile,"outbound"), *relay = get(profile,"relay");
	if (!relay) return NULL;
	if (overlapping_endpoints(relay,out,draft)) return "Relay and outbound must differ";
	if (uses_quic(out)) {
		if (!strcmp(str(relay,"type"),"http") || !supports_network(relay,"udp"))
			return "QUIC requires a UDP-capable relay";
	} else if (!supports_network(relay,"tcp")) return "Relay must support TCP";
	return NULL;
}

static int valid_service(Json *o)
{
	int p = json_object_get_int(get(o,"port"));
	return mode_of(o) &&
		text_ok(get(o,"mode"),16) && json_object_is_type(get(o,"enabled"),json_type_boolean) &&
		integer(get(o,"port"),1024,65535) && p != 17300 && p != SB_TRANSPARENT_PORT;
}

static int valid_pair(Json *o)
{
	return valid_outbound(get(o,"outbound")) && (!get(o,"relay") || valid_outbound(get(o,"relay")));
}

static Json *parse(const char *data)
{
	struct json_tokener *t;
	Json *o;
	if (!data) return NULL;
	t = json_tokener_new_ex(12);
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

#include "geo/store.h"
#include "catalog.h"
#include "geo/job.h"
#ifdef SB_MANAGED_CORE
#include "core/job.h"
#endif

static Json *read_profile(void)
{
	Json *o = read_private_json(SB_PROFILE);
	if (o && !get(o,"nodes") && fields(o,"enabled mode port outbound relay") &&
	    valid_service(o) && valid_pair(o) && !chain_error(o,0)) {
		Json *upgraded = new_catalog(o);
		json_object_put(o);
		o = upgraded;
	}
	if (o && (!retire_boost(o) || !valid_catalog(o))) {
		json_object_put(o);
		o = NULL;
	}
	return o;
}

static const char *encode(Json *o)
{
	return json_object_to_json_string_ext(o,JSON_C_TO_STRING_PLAIN);
}

#define DNS_REQUIRED SB_RUNTIME "/dns-required"
#define DNS_STOPPED SB_RUNTIME "/dns-stopped"

static int dns_flag(const char *path)
{
	if (!private_dir(SB_RUNTIME)) return 0;
	if (!access(path,F_OK)) return 1;
	int fd=open(path,O_WRONLY|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600);
	return fd>=0 && !close(fd);
}

/* Never infer a deliberate stop from a crash, a corrupt file, or loss of
 * JFFS mid-session. A manual stop with a damaged profile lasts until reboot
 * and leaves the original file intact for recovery. */
int sb_dns_mode(void)
{
	struct stat st;
	Json *profile = read_profile();
	if (!profile) {
		if (!access(DNS_STOPPED,F_OK)) return 0;
		if (!lstat(SB_PROFILE,&st) || errno!=ENOENT) return -1;
		return lstat(DNS_REQUIRED,&st) && errno==ENOENT ? 0 : -1;
	}
	int active = json_object_get_boolean(get(profile,"enabled"));
	json_object_put(profile);
	if (active) {
		if (!dns_flag(DNS_REQUIRED)) return -1;
		if (!access(DNS_STOPPED,F_OK) && unlink(DNS_STOPPED)) return -1;
	} else if (!access(DNS_REQUIRED,F_OK)) unlink(DNS_REQUIRED);
	return active;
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

/* The client, server and connection-test process all run the same binary.
 * Only signal the instance created with this service's configuration. */
int sb_process(pid_t pid, const char *config)
{
	static const char prefix[] = SB_BINARY "\0run\0-c";
	char path[48], cmd[sizeof(prefix) + sizeof(SB_SERVER_CONFIG) + 1];
	size_t len = sizeof(prefix) + strlen(config) + 1;

	snprintf(path, sizeof(path), "/proc/%d/cmdline", (int)pid);
	if (len >= sizeof(cmd) || !sb_owned(pid)) return 0;
	int fd=open(path,O_RDONLY|O_CLOEXEC);
	if (fd<0) return 0;
	ssize_t n=read(fd,cmd,sizeof(cmd));
	close(fd);
	return n == (ssize_t)len &&
	       !memcmp(cmd, prefix, sizeof(prefix)) && !memcmp(cmd + sizeof(prefix), config, strlen(config) + 1);
}

int sb_settings(int *enabled, int *mode, int *port, ino_t *generation, int *geo_version,
                char *feeds, struct sb_bypass *bypass)
{
	Json *o = read_profile();
	if (!o) return -1;
	*enabled = json_object_get_boolean(get(o,"enabled"));
	*mode = mode_of(o);
	Json *routing=get(o,"routing");
	if (bypass) {
		Json *list = get(routing,"bypass");
		memset(bypass,0,sizeof(*bypass));
		/* read_profile validated and bounded each MAC before this conversion. */
		for (int i=0; i<count(list); ++i) {
			if (!parse_mac(json_object_array_get_idx(list,i),bypass->mac[i])) {
				json_object_put(o);
				return -1;
			}
			bypass->count++;
		}
	}
	int regional=json_object_get_boolean(get(routing,"enabled"));
	if (geo_version) *geo_version=regional ? geo_active(0).version : 0;
	if (feeds) {
		*feeds=0;
		if (regional) feeds_version(feeds,feeds_active(0));
	}
	if (generation && number(o,"generation")) *generation = number(o,"generation");
	*port = json_object_get_int(get(o,"port"));
	json_object_put(o);
	return 0;
}

/* A running client's DoH tunnel cannot use AGH to find its own server.
 * Snapshot just the active pair via the router resolver (local AGH) before
 * changing profiles. Preserve host names for TLS, WS and share links. */
static int literal_ip(const char *address)
{
	struct in_addr v4;
	struct in6_addr v6;
	return inet_pton(AF_INET,address,&v4)==1 || inet_pton(AF_INET6,address,&v6)==1;
}

static int entry_usable(const char *address, int port)
{
	struct in_addr v4;
	struct in6_addr v6;
	if (inet_pton(AF_INET,address,&v4)!=1) {
		if (inet_pton(AF_INET6,address,&v6)!=1 || IN6_IS_ADDR_UNSPECIFIED(&v6) ||
		    IN6_IS_ADDR_MULTICAST(&v6)) return 0;
		if (!IN6_IS_ADDR_V4MAPPED(&v6)) return 1;
		memcpy(&v4,&v6.s6_addr[12],sizeof(v4));
	}
	unsigned n = ntohl(v4.s_addr);
	return n && n>>24 < 224 && !(n>>24 == 127 && SB_DOH_RESERVED(port));
}

static Json *entry_lookup(const char *host, int port)
{
	struct addrinfo hints = {0}, *answers = NULL;
	hints.ai_socktype = SOCK_STREAM;
	if (getaddrinfo(host,NULL,&hints,&answers)) return NULL;
	Json *list = json_object_new_array();
	for (struct addrinfo *it=answers; it && count(list)<16; it=it->ai_next) {
		char ip[INET6_ADDRSTRLEN];
		const void *addr;
		if (it->ai_family==AF_INET) addr=&((struct sockaddr_in *)it->ai_addr)->sin_addr;
		else if (it->ai_family==AF_INET6) addr=&((struct sockaddr_in6 *)it->ai_addr)->sin6_addr;
		else continue;
		if (inet_ntop(it->ai_family,addr,ip,sizeof(ip)) && entry_usable(ip,port))
			json_object_array_add(list,json_object_new_string(ip));
	}
	freeaddrinfo(answers);
	if (count(list)>0) return list;
	json_object_put(list);
	return NULL;
}

static const char *entry_error(Json *pair)
{
	Json *nodes[] = {get(pair,"outbound"),get(pair,"relay")};
	int port=number(nodes[nodes[1]!=NULL],"server_port");
	if (port==53 || port==853) return "First hop uses a reserved DNS port";
	/* SOCKS4 requires a local lookup of the destination, which would
	 * send the DoH host straight back into this same tunnel. */
	for (int i=0; i<2 && nodes[i]; ++i)
		if (!strcmp(str(nodes[i],"type"),"socks") && get(nodes[i],"version") &&
		    strcmp(str(nodes[i],"version"),"5")) return "Only SOCKS5 is supported";
	return NULL;
}

/* resolve=0 on boot, restart by watchdog and runtime rendering. No resolver
 * call is permitted there, even with a missing or corrupt cache. */
static int entry_addresses(Json *profile, int resolve, int refresh)
{
	Json *pair = find_node(profile,number(profile,"active"));
	if (!pair || entry_error(pair) || !supports_network(get(pair,"outbound"),"tcp")) return 0;
	Json *nodes[] = {get(pair,"outbound"),get(pair,"relay")};
	Json *entry = json_object_new_object();
	for (int i=0; i<2 && nodes[i]; ++i) {
		const char *host = str(nodes[i],"server");
		int port = number(nodes[i],"server_port");
		if (literal_ip(host)) {
			if (!entry_usable(host,port)) goto bad;
			continue;
		}
		Json *list = get(entry,host);
		if (!list) {
			Json *old = get(get(profile,"entry"),host);
			if (resolve && (refresh || !old)) list=entry_lookup(host,port);
			if (!list && old) list=json_object_get(old);
			if (!list) goto bad;
			json_object_object_add(entry,host,list);
		}
		if (count(list)<1 || count(list)>16) goto bad;
		for (int j=0; j<count(list); ++j) {
			Json *ip=json_object_array_get_idx(list,j);
			if (!text_ok(ip,INET6_ADDRSTRLEN-1) || !entry_usable(json_object_get_string(ip),port)) goto bad;
		}
	}
	json_object_object_del(profile,"entry");
	if (json_object_object_length(entry)) json_object_object_add(profile,"entry",entry);
	else json_object_put(entry);
	return 1;
bad:
	json_object_put(entry);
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
	if (!strcmp(type,"tproxy")) {
		json_object_object_add(in,"udp_timeout",json_object_new_string("60s"));
		json_object_object_add(in,"udp_nat_max",json_object_new_int(1024));
	}
	json_object_array_add(get(root,"inbounds"),in);
}

/* Local fixed-destination TCP forwards. The TLS session still belongs to
 * AGH. Route these before resolve/reject and regional rules: the exit
 * receives the provider's domain without a recursive local DNS query. */
static void doh_listeners(Json *root, Json *profile)
{
	static const char *const hosts[SB_DOH_COUNT] = {
		"dns.cloudflare.com", "dns.google", "doh.opendns.com", "family.adguard-dns.com"
	};
	Json *route=get(root,"route"), *old=get(route,"rules");
	Json *rules=json_object_new_array(), *tags=json_object_new_array();
	Json *force=parse("{\"action\":\"route\",\"outbound\":\"proxy\"}");
	json_object_object_add(force,"inbound",tags);
	json_object_array_add(rules,force);
	for (int i=0; i<count(old); ++i)
		json_object_array_add(rules,json_object_get(json_object_array_get_idx(old,i)));
	json_object_object_add(route,"rules",rules);
	for (int i=0; i<SB_DOH_COUNT; ++i) {
		char tag[16];
		snprintf(tag,sizeof(tag),"doh-%d",i);
		Json *in=parse("{\"type\":\"direct\",\"listen\":\"127.0.0.1\",\"network\":\"tcp\","
		               "\"bind_interface\":\"lo\",\"override_port\":443}");
		json_object_object_add(in,"tag",json_object_new_string(tag));
		json_object_object_add(in,"override_address",json_object_new_string(hosts[i]));
		put_number(in,"listen_port",SB_DOH_PORT+i);
		json_object_array_add(get(root,"inbounds"),in);
		json_object_array_add(tags,json_object_new_string(tag));
	}
	if (!get(profile,"entry")) return;
	Json *resolver=parse("{\"type\":\"hosts\",\"tag\":\"entry\"}");
	json_object_object_add(resolver,"predefined",json_object_get(get(profile,"entry")));
	json_object_array_add(get(get(root,"dns"),"servers"),resolver);
}

static void node_tag(char *tag, size_t size, int id, int active, int via)
{
	if (id == 0) snprintf(tag,size,"direct");
	else if (id == -1 || id == active) snprintf(tag,size,"%s",via ? "relay" : "proxy");
	else snprintf(tag,size,"%s-%d",via ? "relay" : "proxy",id);
}

static Json *runtime_node(Json *o)
{
	Json *node=parse(encode(o));
	if (node) json_object_object_del(node,"bt10_cert_sha256");
	return node;
}

static int outbound_supports_udp(Json *o)
{
	if (!o || !strcmp(str(o,"type"),"http")) return 0;
	if (!strcmp(str(o,"type"),"socks") && get(o,"version")) {
		const char *ver = str(o,"version");
		if (!strcmp(ver,"4") || !strcmp(ver,"4a")) return 0;
	}
	return supports_network(o,"udp");
}

static int has_outbound(Json *root, const char *tag)
{
	Json *obs = get(root,"outbounds");
	if (!tag || !*tag) return 0;
	for (int i=0; i<count(obs); ++i)
		if (!strcmp(str(json_object_array_get_idx(obs,i),"tag"),tag))
			return 1;
	return 0;
}

static int udp_outbound_tag(Json *root, const char *tag, char *out, size_t size)
{
	if (!tag || !*tag || !strcmp(tag,"direct")) return 0;
	if (snprintf(out,size,"%s-udp",tag) >= (int)size) return 0;
	return has_outbound(root,out);
}

static int mux_enabled(Json *o)
{
	Json *mux = get(o,"multiplex");
	Json *en = get(mux,"enabled");
	return en && json_object_is_type(en,json_type_boolean) &&
	       json_object_get_boolean(en);
}

static int positive_int(Json *o, const char *key)
{
	Json *v = get(o,key);
	return v && json_object_is_type(v,json_type_int) &&
	       json_object_get_int64(v) > 0;
}

/* Guard against sing-mux@v0.3.10 opening unbounded TCP+TLS sessions when
 * multiplex.enabled=true is saved with neither max_connections nor max_streams. */
static void harden_client_multiplex(Json *o)
{
	Json *mux;
	if (!mux_enabled(o))
		return;
	mux = get(o,"multiplex");
	if (!positive_int(mux,"max_connections") && !positive_int(mux,"max_streams")) {
		json_object_object_del(mux,"max_streams");
		json_object_object_add(mux,"max_connections",json_object_new_int(4));
		if (!positive_int(mux,"min_streams"))
			json_object_object_add(mux,"min_streams",json_object_new_int(4));
	}
}

/* Give <tag>-udp an independent, bounded multiplex pool when the primary exit
 * enables multiplex (strictly excluding max_streams and brutal), or keep it
 * multiplex-free when the primary exit has multiplex disabled or absent. */
static int configure_udp_multiplex(Json *udp_out, Json *src_out)
{
	json_object_object_del(udp_out,"multiplex");
	if (!mux_enabled(src_out))
		return 1;
	Json *src_mux = get(src_out,"multiplex");
	const char *proto = str(src_mux,"protocol");
	if (!proto || !*proto)
		proto = "h2mux";
	Json *pad = get(src_mux,"padding");
	int padding = pad && json_object_is_type(pad,json_type_boolean) &&
	              json_object_get_boolean(pad);
	Json *udp_mux = json_object_new_object();
	if (!udp_mux)
		return 0;
	json_object_object_add(udp_mux,"enabled",json_object_new_boolean(1));
	json_object_object_add(udp_mux,"protocol",json_object_new_string(proto));
	json_object_object_add(udp_mux,"max_connections",json_object_new_int(4));
	json_object_object_add(udp_mux,"min_streams",json_object_new_int(1));
	json_object_object_add(udp_mux,"padding",json_object_new_boolean(padding));
	json_object_object_add(udp_out,"multiplex",udp_mux);
	return 1;
}

/* Only tag <tag>-udp first hop with BT10_SB_RT_MARK (65536 -> sch_fq 0:7) when
 * its wire carrier is native UDP. Never mark TCP-carried first hops (VLESS,
 * VMess, Trojan, SOCKS, AnyTLS, HTTP, plugin/mux Shadowsocks, WS/HTTPUpgrade/
 * gRPC/HTTP) so BT10_SB_QOS never splits a TCP stream across sch_fq bands. */
static int first_hop_is_native_udp(Json *hop)
{
	const char *type;
	Json *plugin;
	if (!hop || !json_object_is_type(hop,json_type_object))
		return 0;
	type = str(hop,"type");
	if (word(type,"hysteria2 hysteria tuic wireguard"))
		return 1;
	if (!strcmp(type,"shadowsocks")) {
		if (!supports_network(hop,"udp") || mux_enabled(hop) || get(hop,"transport"))
			return 0;
		plugin = get(hop,"plugin");
		if (plugin && (!json_object_is_type(plugin,json_type_string) ||
		               *json_object_get_string(plugin)))
			return 0;
		return 1;
	}
	if (word(type,"vless vmess trojan") &&
	    !strcmp(str(get(hop,"transport"),"type"),"quic"))
		return 1;
	return 0;
}

static int add_pair(Json *root, Json *pair, int id, int active)
{
	char tag[32], via_tag[32], udp_tag[40], udp_via_tag[40];
	Json *src_out = get(pair,"outbound"), *src_via = get(pair,"relay");
	Json *out = runtime_node(src_out);
	if (!out) return 0;
	harden_client_multiplex(out);
	node_tag(tag,sizeof(tag),id,active,0);
	json_object_object_add(out,"tag",json_object_new_string(tag));
	json_object_array_add(get(root,"outbounds"),out);
	int pinned=id==-1 && count(get(get(root,"dns"),"servers"))>1;
	if (pinned && !literal_ip(str(out,"server")))
		json_object_object_add(out,"domain_resolver",json_object_new_string("entry"));
	if (src_via) {
		Json *via = runtime_node(src_via);
		if (!via) return 0;
		harden_client_multiplex(via);
		node_tag(via_tag,sizeof(via_tag),id,active,1);
		json_object_object_add(via,"tag",json_object_new_string(via_tag));
		json_object_array_add(get(root,"outbounds"),via);
		json_object_object_add(out,"detour",json_object_new_string(via_tag));
		if (pinned && !literal_ip(str(via,"server")))
			json_object_object_add(via,"domain_resolver",json_object_new_string("entry"));
		if (!pinned && !literal_ip(str(out,"server")))
			json_object_object_add(out,"domain_resolver",json_object_new_string("adguard"));
	}
	/* Clone an isolated real-time UDP proxy channel on the same proxy node(s):
	 * - Keep a dedicated bounded multiplex pool on <tag>-udp when the exit
	 *   enables multiplex, while stripping multiplex from outer <via>-udp.
	 * - Only apply orthogonal routing_mark=65536 (bit 16) on native-UDP first
	 *   hops to avoid intra-TCP-stream reordering in BT10_SB_QOS. */
	if (outbound_supports_udp(src_out) &&
	    snprintf(udp_tag,sizeof(udp_tag),"%s-udp",tag) < (int)sizeof(udp_tag) &&
	    !has_outbound(root,udp_tag)) {
		Json *udp_out = runtime_node(src_out);
		if (!udp_out) return 0;
		if (!configure_udp_multiplex(udp_out,src_out)) {
			json_object_put(udp_out);
			return 0;
		}
		json_object_object_add(udp_out,"tag",json_object_new_string(udp_tag));
		if (pinned && !literal_ip(str(udp_out,"server")))
			json_object_object_add(udp_out,"domain_resolver",json_object_new_string("entry"));
		if (src_via) {
			if (snprintf(udp_via_tag,sizeof(udp_via_tag),"%s-udp",via_tag) >= (int)sizeof(udp_via_tag)) {
				json_object_put(udp_out);
				return 0;
			}
			Json *udp_via = runtime_node(src_via);
			if (!udp_via) {
				json_object_put(udp_out);
				return 0;
			}
			json_object_object_del(udp_via,"multiplex");
			json_object_object_add(udp_via,"tag",json_object_new_string(udp_via_tag));
			if (first_hop_is_native_udp(udp_via))
				json_object_object_add(udp_via,"routing_mark",json_object_new_int(BT10_SB_RT_MARK));
			json_object_object_add(udp_out,"detour",json_object_new_string(udp_via_tag));
			if (pinned && !literal_ip(str(udp_via,"server")))
				json_object_object_add(udp_via,"domain_resolver",json_object_new_string("entry"));
			if (!pinned && !literal_ip(str(udp_out,"server")))
				json_object_object_add(udp_out,"domain_resolver",json_object_new_string("adguard"));
			json_object_array_add(get(root,"outbounds"),udp_out);
			json_object_array_add(get(root,"outbounds"),udp_via);
		} else {
			if (first_hop_is_native_udp(udp_out))
				json_object_object_add(udp_out,"routing_mark",json_object_new_int(BT10_SB_RT_MARK));
			json_object_array_add(get(root,"outbounds"),udp_out);
		}
	}
	return 1;
}

/* L1-1: Isolate local DoH forwards (doh-0..3) from client multiplex head-of-line
 * blocking whenever the active exit or its chained relay enables multiplex. */
static int add_proxy_dns(Json *root, Json *pair)
{
	Json *src_out = get(pair,"outbound"), *src_via = get(pair,"relay");
	if (!mux_enabled(src_out) && (!src_via || !mux_enabled(src_via)))
		return 1;
	int pinned = count(get(get(root,"dns"),"servers")) > 1;
	Json *dns_out = runtime_node(src_out);
	if (!dns_out) return 0;
	json_object_object_del(dns_out,"multiplex");
	json_object_object_add(dns_out,"tag",json_object_new_string("proxy-dns"));
	if (pinned && !literal_ip(str(dns_out,"server")))
		json_object_object_add(dns_out,"domain_resolver",json_object_new_string("entry"));
	if (src_via) {
		if (mux_enabled(src_via)) {
			Json *dns_via = runtime_node(src_via);
			if (!dns_via) {
				json_object_put(dns_out);
				return 0;
			}
			json_object_object_del(dns_via,"multiplex");
			json_object_object_del(dns_via,"routing_mark");
			json_object_object_add(dns_via,"tag",json_object_new_string("relay-dns"));
			if (pinned && !literal_ip(str(dns_via,"server")))
				json_object_object_add(dns_via,"domain_resolver",json_object_new_string("entry"));
			json_object_object_add(dns_out,"detour",json_object_new_string("relay-dns"));
			if (!pinned && !literal_ip(str(dns_out,"server")))
				json_object_object_add(dns_out,"domain_resolver",json_object_new_string("adguard"));
			json_object_array_add(get(root,"outbounds"),dns_out);
			json_object_array_add(get(root,"outbounds"),dns_via);
		} else {
			json_object_object_add(dns_out,"detour",json_object_new_string("relay"));
			if (!pinned && !literal_ip(str(dns_out,"server")))
				json_object_object_add(dns_out,"domain_resolver",json_object_new_string("adguard"));
			json_object_array_add(get(root,"outbounds"),dns_out);
		}
	} else {
		json_object_array_add(get(root,"outbounds"),dns_out);
	}
	Json *rules = get(get(root,"route"),"rules");
	for (int i=0; i<count(rules); ++i) {
		Json *r = json_object_array_get_idx(rules,i);
		Json *in = get(r,"inbound");
		if (in && json_object_is_type(in,json_type_array) && count(in) > 0 &&
		    !strcmp(json_object_get_string(json_object_array_get_idx(in,0)),"doh-0")) {
			json_object_object_add(r,"outbound",json_object_new_string("proxy-dns"));
			break;
		}
	}
	return 1;
}

static void inspect_port_list(Json *p, int *has_443, int *has_other)
{
	if (!p) return;
	if (json_object_is_type(p, json_type_int)) {
		if (json_object_get_int(p) == 443) *has_443 = 1;
		else *has_other = 1;
	} else if (json_object_is_type(p, json_type_array)) {
		for (int i = 0; i < count(p); ++i) {
			Json *el = json_object_array_get_idx(p, i);
			if (json_object_is_type(el, json_type_int)) {
				if (json_object_get_int(el) == 443) *has_443 = 1;
				else *has_other = 1;
			}
		}
	}
}

static void inspect_port_range(Json *pr, int *has_443, int *has_other)
{
	if (!pr) return;
	int n = json_object_is_type(pr, json_type_array) ? count(pr) : 1;
	for (int i = 0; i < n; ++i) {
		Json *el = json_object_is_type(pr, json_type_array) ? json_object_array_get_idx(pr, i) : pr;
		if (!el || !json_object_is_type(el, json_type_string)) continue;
		const char *s = json_object_get_string(el);
		const char *colon = strchr(s, ':');
		if (!colon) continue;
		int lo = (colon == s) ? 0 : atoi(s);
		int hi = colon[1] ? atoi(colon + 1) : 65535;
		if (lo <= 443 && 443 <= hi) *has_443 = 1;
		if (lo < 443 || hi > 443) *has_other = 1;
	}
}

/* Split any proxy-bound rule so non-443 UDP uses the same node's isolated
 * "<tag>-udp" shadow outbound while UDP/443 (HTTP/3 QUIC bulk) and all TCP
 * remain on "<tag>". Never uses "invert": true. Takes ownership of rule. */
static int append_proxy_rule_split(Json *root, Json *rules, Json *rule)
{
	char udp_tag[40];
	const char *out_tag = str(rule, "outbound");
	const char *net = str(rule, "network");
	if (!udp_outbound_tag(root, out_tag, udp_tag, sizeof(udp_tag)) ||
	    (*net && strcmp(net, "udp") != 0)) {
		json_object_array_add(rules, rule);
		return 1;
	}
	int has_port = get(rule, "port") != NULL || get(rule, "port_range") != NULL;
	int has_443 = 0, has_other = 0;
	if (has_port) {
		inspect_port_list(get(rule, "port"), &has_443, &has_other);
		inspect_port_range(get(rule, "port_range"), &has_443, &has_other);
		if (!has_other) {
			json_object_array_add(rules, rule);
			return 1;
		}
	}
	if (!has_port || has_443) {
		Json *r443 = parse(encode(rule));
		Json *p443 = json_object_new_array();
		if (!r443 || !p443) {
			if (r443) json_object_put(r443);
			if (p443) json_object_put(p443);
			json_object_put(rule);
			return 0;
		}
		json_object_array_add(p443, json_object_new_int(443));
		json_object_object_del(r443, "port_range");
		json_object_object_add(r443, "network", json_object_new_string("udp"));
		json_object_object_add(r443, "port", p443);
		json_object_object_add(r443, "outbound", json_object_new_string(out_tag));
		json_object_array_add(rules, r443);
	}
	if (!strcmp(net, "udp")) {
		json_object_object_add(rule, "outbound", json_object_new_string(udp_tag));
		json_object_array_add(rules, rule);
		return 1;
	}
	Json *rudp = parse(encode(rule));
	if (!rudp) {
		json_object_put(rule);
		return 0;
	}
	json_object_object_add(rudp, "network", json_object_new_string("udp"));
	json_object_object_add(rudp, "outbound", json_object_new_string(udp_tag));
	json_object_array_add(rules, rudp);
	json_object_array_add(rules, rule);
	return 1;
}

static int append_final_udp_split(Json *root)
{
	Json *route = get(root, "route"), *rules = get(route, "rules");
	const char *final_tag = str(route, "final");
	char udp_tag[40];
	if (!udp_outbound_tag(root, final_tag, udp_tag, sizeof(udp_tag)))
		return 1;
	Json *r443 = parse("{\"network\":\"udp\",\"port\":[443],\"action\":\"route\"}");
	Json *rudp = parse("{\"network\":\"udp\",\"action\":\"route\"}");
	if (!r443 || !rudp) {
		if (r443) json_object_put(r443);
		if (rudp) json_object_put(rudp);
		return 0;
	}
	json_object_object_add(r443, "outbound", json_object_new_string(final_tag));
	json_object_object_add(rudp, "outbound", json_object_new_string(udp_tag));
	json_object_array_add(rules, r443);
	json_object_array_add(rules, rudp);
	return 1;
}

static int set_route(Json *root, Json *route, int active, int target, const char *name, const char *dir)
{
	char path[512],tag[32];
	if (snprintf(path,sizeof(path),"%s/%s.srs",dir,name)>=(int)sizeof(path) || access(path,R_OK))
		return 0;
	Json *set=parse("{\"type\":\"local\",\"format\":\"binary\"}");
	if (!set) return 0;
	json_object_object_add(set,"tag",json_object_new_string(name));
	json_object_object_add(set,"path",json_object_new_string(path));
	json_object_array_add(get(route,"rule_set"),set);
	Json *choice=json_object_new_object();
	if (!choice) return 0;
	node_tag(tag,sizeof(tag),target,active,0);
	json_object_object_add(choice,"rule_set",json_object_new_string(name));
	/* A custom suffix enables sniffing. Never let the newly visible name
	 * change which unrelated transparent flows match the old domain feeds. */
	if (!strcmp(name,"dw-cn") || !strcmp(name,SB_PROXY_FEED))
		json_object_object_add(choice,"inbound",json_object_new_string("mixed"));
	json_object_object_add(choice,"action",json_object_new_string("route"));
	json_object_object_add(choice,"outbound",json_object_new_string(tag));
	return append_proxy_rule_split(root,get(route,"rules"),choice);
}

static int is_network(const char *value)
{
	return strchr(value,'/') || literal_ip(value);
}

static const char tproxy_sniff_tcp[] =
	"{\"inbound\":\"tproxy\",\"network\":\"tcp\",\"action\":\"sniff\","
	"\"sniffer\":[\"http\",\"tls\"],\"timeout\":\"100ms\"}";
static const char tproxy_sniff_quic[] =
	"{\"inbound\":\"tproxy\",\"network\":\"udp\",\"port\":[443],\"action\":\"sniff\","
	"\"sniffer\":[\"quic\"],\"timeout\":\"100ms\"}";

/* Insert narrowed tproxy sniff rules (TCP http/tls 100ms + UDP/443 quic 100ms)
 * strictly BEFORE route resolve when regional custom domain rules require
 * sniffing, sparing non-443 game UDP from sniff goroutine/buffer allocation. */
static int ensure_tproxy_sniff_before_resolve(Json *route)
{
	Json *old = get(route, "rules");
	Json *rules, *sniff_tcp, *sniff_quic;
	int i, inserted = 0;

	if (!old)
		return 0;
	for (i = 0; i < count(old); ++i) {
		Json *r = json_object_array_get_idx(old, i);
		if (!strcmp(str(r, "action"), "sniff") && !strcmp(str(r, "inbound"), "tproxy"))
			return 1;
	}
	rules = json_object_new_array();
	sniff_tcp = parse(tproxy_sniff_tcp);
	sniff_quic = parse(tproxy_sniff_quic);
	if (!rules || !sniff_tcp || !sniff_quic) {
		if (rules) json_object_put(rules);
		if (sniff_tcp) json_object_put(sniff_tcp);
		if (sniff_quic) json_object_put(sniff_quic);
		return 0;
	}
	for (i = 0; i < count(old); ++i) {
		Json *r = json_object_array_get_idx(old, i);
		if (!inserted && !strcmp(str(r, "action"), "resolve")) {
			json_object_array_add(rules, sniff_tcp);
			json_object_array_add(rules, sniff_quic);
			inserted = 1;
		}
		json_object_array_add(rules, json_object_get(r));
	}
	if (!inserted) {
		json_object_array_add(rules, sniff_tcp);
		json_object_array_add(rules, sniff_quic);
	}
	json_object_object_add(route, "rules", rules);
	return 1;
}

/* These rules follow the forced DoH route, DNS/private guards and AGH lookup.
 * Sniff metadata on transparent flows only. Never rewrite the destination or
 * trust an HTTP Host header in place of the explicit mixed-proxy address. */
static int custom_routes(Json *root, Json *profile, Json *custom, int *direct, int regional)
{
	Json *route=get(root,"route"), *rules=get(route,"rules");
	if (mode_of(profile)&SB_TRANSPARENT) {
		for (int i=0; i<count(custom); ++i) {
			if (is_network(str(json_object_array_get_idx(custom,i),"value"))) continue;
			if (regional) {
				if (!ensure_tproxy_sniff_before_resolve(route)) return 0;
				rules = get(route, "rules");
			} else {
				Json *sniff_tcp=parse(tproxy_sniff_tcp);
				Json *sniff_quic=parse(tproxy_sniff_quic);
				if (!sniff_tcp || !sniff_quic) {
					if (sniff_tcp) json_object_put(sniff_tcp);
					if (sniff_quic) json_object_put(sniff_quic);
					return 0;
				}
				json_object_array_add(rules,sniff_tcp);
				json_object_array_add(rules,sniff_quic);
			}
			break;
		}
	}
	for (int i=0; i<count(custom); ++i) {
		Json *item=json_object_array_get_idx(custom,i);
		const char *value=str(item,"value");
		int proxy=number(item,"target")==-1;
		Json *rule=json_object_new_object();
		if (!rule) return 0;
		if (is_network(value)) {
			json_object_object_add(rule,"ip_cidr",json_object_new_string(value));
		} else {
			/* An absolute DNS name can include a final root dot. */
			char fqdn[255];
			snprintf(fqdn,sizeof(fqdn),"%s.",value);
			Json *suffixes=json_object_new_array();
			json_object_array_add(suffixes,json_object_new_string(value));
			json_object_array_add(suffixes,json_object_new_string(fqdn));
			json_object_object_add(rule,"domain_suffix",suffixes);
		}
		json_object_object_add(rule,"action",json_object_new_string("route"));
		json_object_object_add(rule,"outbound",json_object_new_string(proxy ? "proxy" : "direct"));
		if (!append_proxy_rule_split(root,rules,rule)) return 0;
		if (!proxy) *direct=1;
	}
	return 1;
}

/* Regional split-tunnel direct DNS: resolve explicitly direct domains via
 * the router's live WAN ISP DNS (bypassing proxy DoH) so domestic CDN targets
 * return optimal local IPs and hit kernel bt10_sb_direct4/6 ipset bypass.
 * Uses orthogonal routing_mark=131072 (0x00020000, bit 17) instead of
 * detour="direct" (sing-box 1.14.10 rejects detour to an empty direct outbound
 * at Start()) and bypasses firewall.c OUTPUT :53 local redirection.
 * Global mode never calls this; fallback stays fail-closed on "adguard". */
static int add_regional_direct_dns(Json *root, Json *custom, int cn, int fallback,
                                   const char *lan_ip)
{
	struct {
		struct bt10_wan_dns_ctx ctx;
		struct bt10_wan_dns_list list;
	} *w;
	const char *wan_ip;
	Json *dns = get(root, "dns");
	Json *servers = get(dns, "servers");
	Json *route = get(root, "route");
	Json *drules, *srv, *rrules;
	int i, has_custom_direct_dom = 0;

	for (i = 0; i < count(custom); ++i) {
		Json *item = json_object_array_get_idx(custom, i);
		if (!is_network(str(item, "value")) && number(item, "target") == 0) {
			has_custom_direct_dom = 1;
			break;
		}
	}
	if (cn != 0 && !has_custom_direct_dom)
		return 1;

	w = calloc(1, sizeof(*w));
	if (!w)
		return 0;
	bt10_wan_dns_add_lan_v4(&w->ctx, lan_ip);
	bt10_wan_dns_parse_file(SB_ROOT "/tmp/resolv.dnsmasq", &w->ctx, &w->list);
	wan_ip = bt10_wan_dns_first(&w->list);
	if (!wan_ip) {
		free(w);
		return 1;
	}

	srv = parse("{\"type\":\"udp\",\"tag\":\"wan_direct\",\"server_port\":53,\"routing_mark\":131072}");
	if (!srv) {
		free(w);
		return 0;
	}
	json_object_object_add(srv, "server", json_object_new_string(wan_ip));
	free(w);
	json_object_array_add(servers, srv);

	drules = json_object_new_array();
	if (!drules)
		return 0;
	for (i = 0; i < count(custom); ++i) {
		Json *item = json_object_array_get_idx(custom, i);
		const char *val = str(item, "value");
		int proxy = number(item, "target") == -1;
		char fqdn[255];
		Json *r, *suffixes;
		if (is_network(val))
			continue;
		r = json_object_new_object();
		suffixes = json_object_new_array();
		if (!r || !suffixes) {
			if (r) json_object_put(r);
			if (suffixes) json_object_put(suffixes);
			json_object_put(drules);
			return 0;
		}
		snprintf(fqdn, sizeof(fqdn), "%s.", val);
		json_object_array_add(suffixes, json_object_new_string(val));
		json_object_array_add(suffixes, json_object_new_string(fqdn));
		json_object_object_add(r, "domain_suffix", suffixes);
		json_object_object_add(r, "action", json_object_new_string("route"));
		json_object_object_add(r, "server", json_object_new_string(proxy ? "adguard" : "wan_direct"));
		json_object_array_add(drules, r);
	}
	if (fallback != 0) {
		Json *r = parse("{\"rule_set\":[\"" SB_PROXY_FEED "\"],\"action\":\"route\",\"server\":\"adguard\"}");
		if (!r) {
			json_object_put(drules);
			return 0;
		}
		json_object_array_add(drules, r);
	}
	if (cn == 0) {
		Json *r = parse("{\"rule_set\":[\"dw-cn\"],\"action\":\"route\",\"server\":\"wan_direct\"}");
		if (!r) {
			json_object_put(drules);
			return 0;
		}
		json_object_array_add(drules, r);
	}
	json_object_object_add(dns, "rules", drules);

	/* Allow route resolve action to evaluate dns.rules (dns.final stays "adguard"). */
	rrules = get(route, "rules");
	for (i = 0; i < count(rrules); ++i) {
		Json *r = json_object_array_get_idx(rrules, i);
		if (!strcmp(str(r, "action"), "resolve")) {
			json_object_object_del(r, "server");
			break;
		}
	}
	return 1;
}

/* The global mode honors explicit exceptions but never loads regional sets. */
static int add_routes(Json *root, Json *profile, const char *lan_ip)
{
	Json *policy = get(profile,"routing"), *nodes = get(profile,"nodes");
	Json *route = get(root,"route"), *rules = get(policy,"rules");
	int active = number(profile,"active");
	char tag[32];
	int regional=json_object_get_boolean(get(policy,"enabled"));
	int needs_direct=regional && referenced(policy,0);
	if (!custom_routes(root,profile,get(policy,"custom"),&needs_direct,regional)) return 0;
	if (needs_direct) {
		Json *direct = parse("{\"type\":\"direct\",\"tag\":\"direct\"}");
		if (!direct) return 0;
		json_object_array_add(get(root,"outbounds"),direct);
	}
	if (!regional) return append_final_udp_split(root);
	for (int i=0; i<count(nodes); ++i) {
		Json *node = json_object_array_get_idx(nodes,i);
		int id = number(node,"id");
		if (id!=active && referenced(policy,id) && !add_pair(root,node,id,active)) return 0;
	}
	int fallback=number(policy,"fallback"), cn=fallback;
	node_tag(tag,sizeof(tag),fallback,active,0);
	json_object_object_add(route,"final",json_object_new_string(tag));
	json_object_object_add(route,"rule_set",json_object_new_array());
	const char *extra=feeds_slot(feeds_active(1).slot);
	struct geo_marker active_db=geo_active(1);
	const char *dir=active_db.slot<0 ? SB_GEO_DIR : geo_slot(active_db.slot);
	/* Resolve before matching. Any proxy match wins over direct, including
	 * mixed A/AAAA answers. Within each group explicit regions take priority,
	 * then CN evidence, then the non-CN domain list. No extra user policy. */
	for (int direct=0; direct<=1; ++direct) {
		for (int i=0; i<count(rules); ++i) {
			Json *rule=json_object_array_get_idx(rules,i);
			const char *country=str(rule,"country");
			int target=number(rule,"target");
			if (!strcmp(country,"CN")) cn=target;
			if ((target==0)==direct && !set_route(root,route,active,target,country,dir)) return 0;
		}
		if ((cn==0)==direct) {
			for (const char *p=SB_CN_FEEDS; *p; p=set_next(p)) {
				char name[16];
				snprintf(name,sizeof(name),"%.*s",(int)strcspn(p," "),p);
				if (!set_route(root,route,active,cn,name,extra)) return 0;
			}
		}
		if ((fallback==0)==direct && !set_route(root,route,active,fallback,SB_PROXY_FEED,extra)) return 0;
	}
	if (!append_final_udp_split(root))
		return 0;
	if (get(profile,"nodes") && json_object_get_boolean(get(profile,"enabled")) && needs_direct) {
		if (!add_regional_direct_dns(root, get(policy,"custom"), cn, fallback, lan_ip))
			return 0;
	}
	return 1;
}

/* A single draft is used for node checks and connection probes. Such probes
 * must never succeed via a direct fallback or another region's proxy. */
static Json *runtime(Json *profile, const char *ip)
{
	struct in_addr addr;
	int mode = mode_of(profile), active = number(profile,"active");
	Json *pair = get(profile,"nodes") ? find_node(profile,active) : profile;
	if (!pair || !ip || inet_pton(AF_INET,ip,&addr)!=1 || !addr.s_addr ||
	    (ntohl(addr.s_addr)>>24)==127 || IN_MULTICAST(ntohl(addr.s_addr))) return NULL;
	Json *root = parse(base_config);
	if (!root) return NULL;
	if (mode & SB_MIXED) listener(root,"mixed",ip,number(profile,"port"));
	if (mode & SB_TRANSPARENT) listener(root,"tproxy","::",SB_TRANSPARENT_PORT);
	/* Draft validation, probes and the home server must not own these ports. */
	int has_doh = 0;
	if (get(profile,"nodes") && json_object_get_boolean(get(profile,"enabled"))) {
		if (!entry_addresses(profile,0,0)) {
			json_object_put(root);
			return NULL;
		}
		doh_listeners(root,profile);
		has_doh = 1;
	}
	if (!add_pair(root,pair,-1,active) || (has_doh && !add_proxy_dns(root,pair)) || !add_routes(root,profile,ip)) {
		json_object_put(root);
		return NULL;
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
static int check_config(Json *config)
{
	char tmp[] = SB_RUNTIME "/check.XXXXXX";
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

static int check(Json *profile, const char *ip)
{
	return check_config(runtime(profile,ip));
}

#include "server.h"

static void redact(Json *out)
{
	if (get(out,"password"))
		json_object_object_add(out,"password",json_object_new_string(MASK));
	Json *obfs=get(out,"obfs"), *headers=get(get(out,"transport"),"headers");
	if (get(obfs,"password")) json_object_object_add(obfs,"password",json_object_new_string(MASK));
	if (headers) {
		/* An arbitrary vendor-specific header can carry a credential. */
		json_object_object_foreach(headers,k,v) {
			(void)v;
			if (strcasecmp(k,"Host")) json_object_object_add(headers,k,json_object_new_string(MASK));
		}
	}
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
	       same(get(old,"server_ports"),get(out,"server_ports")) &&
	       same(get(old,"obfs"),get(out,"obfs")) && same(get(old,"tls"),get(out,"tls")) &&
	       same(get(old,"transport"),get(out,"transport")) &&
	       same(get(old,"bt10_cert_sha256"),get(out,"bt10_cert_sha256"));
}

static int restore_secret(Json *obj, Json *old, const char *key, int *reused)
{
	if (strcmp(str(obj,key),MASK)) return 1;
	if (!get(old,key)) return 0;
	*reused=1;
	json_object_object_add(obj,key,json_object_get(get(old,key)));
	return 1;
}

static int reuse_credentials(Json *out, Json *old, int *reused)
{
	if (!restore_secret(out,old,"password",reused) || !restore_secret(out,old,"uuid",reused) ||
	    !restore_secret(get(out,"obfs"),get(old,"obfs"),"password",reused)) return 0;
	Json *headers=get(get(out,"transport"),"headers");
	if (headers) {
		Json *previous=get(get(old,"transport"),"headers");
		json_object_object_foreach(headers,k,v) {
			(void)v;
			if (strcasecmp(k,"Host") && !restore_secret(headers,previous,k,reused)) return 0;
		}
	}
	/* Never pass a restored credential to a different endpoint. Compare
	 * the complete transport after restoring any masked header arrays. */
	return !*reused || same_peer(out,old);
}

static Json *status_response(Json *profile, const char *ip, int running)
{
	Json *response = json_object_new_object();
	if (!profile) profile = new_catalog(NULL);
	else json_object_get(profile);
	Json *nodes = get(profile,"nodes");
	for (int i=0; i<count(nodes); ++i) {
		Json *node = json_object_array_get_idx(nodes,i);
		redact(get(node,"outbound"));
		if (get(node,"relay")) redact(get(node,"relay"));
	}
	Json *selected = find_node(profile,number(profile,"active"));
	Json *out = get(selected,"outbound");
	copy_key(response,selected,"relay");
	copy_key(response,profile,"nodes");
	copy_key(response,profile,"active");
	copy_key(response,profile,"routing");
	copy_key(response,profile,"revision");
	json_object_object_add(response,"servers",srv_status(ip));
	json_object_object_add(response,"regions",region_list());
	json_object_object_add(response,"geo",geo_info(0));
	json_object_object_add(response,"feeds",geo_info(1));
#ifdef SB_MANAGED_CORE
	Json *core=core_info();
	json_object_object_add(response,"core",core);
	json_object_object_add(response,"version",json_object_new_string(str(core,"version")));
#else
	/* An externally supplied SB_BINARY has no managed version metadata. */
	json_object_object_add(response,"version",json_object_new_string(""));
#endif
	json_object_object_add(response,"running",json_object_new_boolean(running));
	json_object_object_add(response,"failed",json_object_new_boolean(!running && !access(SB_RUNTIME "/failed",F_OK)));
	json_object_object_add(response,"lan_ip",json_object_new_string(srv_lan_ip(ip) ? ip : ""));
	json_object_object_add(response,"enabled",json_object_new_boolean(json_object_get_boolean(get(profile,"enabled"))));
	json_object_object_add(response,"mode",json_object_new_string(profile ? str(profile,"mode") : "both"));
	json_object_object_add(response,"port",json_object_new_int(profile ? json_object_get_int(get(profile,"port")) : 7890));
	json_object_object_add(response,"outbound",out ? json_object_get(out) : NULL);
	json_object_put(profile);
	return response;
}

#include "probe.h"
#include "probe_job.h"

/* Resolve an explicit selection under the catalog lock. Only a complete
 * standalone outbound can be copied. No ID or reference survives the save,
 * so later edits and deletions cannot create a cycle or change this route. */
static const char *prepare_draft(Json *p, Json *saved, Json *catalog, int selected)
{
	if (selected) {
		Json *value = NULL;
		if (!integer(get(p,"relay_id"),1,SB_MAX_ID) ||
		    json_object_object_get_ex(p,"relay",&value))
			return "Invalid relay selection";
		Json *source=find_node(catalog,number(p,"relay_id"));
		if (!source || source==saved || get(source,"relay") || !client_outbound(get(source,"outbound")))
			return "Invalid relay selection";
		Json *snapshot=parse(encode(get(source,"outbound")));
		if (!snapshot) return "Invalid relay selection";
		json_object_object_del(p,"relay_id");
		json_object_object_add(p,"relay",snapshot);
	}
	if (!fields(p,"enabled mode port outbound relay") || !valid_service(p) || !valid_pair(p))
		return "Invalid node, mode, port or unsupported option";
	const char *err = chain_error(p,1);
	if (!err) err=entry_error(p);
	if (err) return err;
	Json *out = get(p,"outbound"), *relay = get(p,"relay");
	int reused=0, via_reused=0;
	if (!reuse_credentials(out,get(saved,"outbound"),&reused) ||
	    (relay && !selected && !reuse_credentials(relay,get(saved,"relay"),&via_reused)))
		return "Re-enter credentials after changing the node or TLS settings";
	/* The browser cannot compare the masked credentials of two entries
	 * even when both use the same host, port and TLS configuration. */
	if (relay && reused && (selected || !same_peer(relay,get(saved,"relay"))))
		return "Re-enter outbound credentials after changing the relay";
	/* A stored legacy pair may still be tested or passed unchanged when
	 * saving service settings. A draft must never introduce one. */
	if ((!client_outbound(out) || (relay && !client_outbound(relay))) &&
	    (!same(out,get(saved,"outbound")) || !same(relay,get(saved,"relay"))))
		return "Only VLESS and Hysteria 2 are supported for new or edited nodes";
	return NULL;
}

static const char *apply_change(Json *catalog, Json *p, const char *action, int running, int *id,
                                int *affected, int *draft_check)
{
	int active = number(catalog,"active");
	Json *policy = get(catalog,"routing");
	int n = count(get(catalog,"nodes"));
	*affected = 1;
	if (!strcmp(action,"save")) {
		if (!*id) {
			if (n>=SB_NODE_LIMIT) return "Node limit reached";
			*id = number(catalog,"revision")+1;
		}
		*affected = !active || *id==active ||
			(json_object_get_boolean(get(policy,"enabled")) && referenced(policy,*id)) ||
			mode_of(catalog)!=mode_of(p) || number(catalog,"port")!=number(p,"port") ||
			json_object_get_boolean(get(catalog,"enabled"))!=json_object_get_boolean(get(p,"enabled"));
		change_node(catalog,*id,p);
		copy_key(catalog,p,"enabled");
		copy_key(catalog,p,"mode");
		copy_key(catalog,p,"port");
		/* The full runtime deliberately omits unused nodes. Validate those
		 * independently so an invalid standby can never reach JFFS. */
		*draft_check = *id!=number(catalog,"active") &&
			!(json_object_get_boolean(get(policy,"enabled")) && referenced(policy,*id));
	} else if (!strcmp(action,"routing") && fields(p,"action routing")) {
		Json *next=get(p,"routing");
		if (!valid_regions(catalog,next)) return "Invalid region or target";
		/* A cached older WebUI only edits regions. Clearing a list requires []. */
		if (!get(next,"bypass")) copy_key(next,policy,"bypass");
		if (!get(next,"custom")) copy_key(next,policy,"custom");
		if (!valid_bypass(get(next,"bypass"))) return "Invalid device list";
		if (!valid_custom(get(next,"custom"))) return "Invalid custom rule";
		copy_key(catalog,p,"routing");
	} else if (!strcmp(action,"select") && fields(p,"action id") && get(p,"id") && *id) {
		put_number(catalog,"active",*id);
	} else if ((!strcmp(action,"delete") && fields(p,"action id")) ||
	           (!strcmp(action,"delete_many") && fields(p,"action ids"))) {
		unsigned char selected[SB_NODE_LIMIT];
		Json *nodes=get(catalog,"nodes");
		int wanted=select_items(nodes,p,selected,SB_NODE_LIMIT);
		if (!wanted) return "Invalid node or action";
		for (int i=0;i<n;i++) {
			if (!selected[i]) continue;
			int key=number(json_object_array_get_idx(nodes,i),"id");
			if (referenced(policy,key)) return "Node is used by routing";
			if (key==active && wanted<n) return "Switch to another node first";
			if (key==active && (running || json_object_get_boolean(get(catalog,"enabled"))))
				return "Stop the proxy first";
		}
		remove_items(catalog,"nodes",selected);
		if (wanted==n) put_number(catalog,"active",0);
		*affected = 0;
	} else if (word(action,"start stop restart") && fields(p,"action")) {
		int enabled = strcmp(action,"stop") != 0;
		if (enabled && !active) return "Save a node first";
		json_object_object_add(catalog,"enabled",json_object_new_boolean(enabled));
	} else return "Invalid node or action";
	return NULL;
}

char *sb_request(const char *body, const char *lan_ip, int running,
                 int http_port, int https_port, int *notify)
{
	const char *err = NULL;
	char *response;
	char action[16];
	int lock = -1, affected = 0, draft_check = 0, id = 0;
	Json *catalog = NULL, *p = NULL, *result = NULL;
	*notify = 0;
	if (!body) {
		catalog = read_profile();
		result = status_response(catalog,lan_ip,running);
		if (!catalog && (access(SB_PROFILE,F_OK)==0 || sb_dns_mode()<0)) {
			json_object_object_add(result,"unreadable",json_object_new_boolean(1));
			json_object_object_add(result,"enabled",json_object_new_boolean(sb_dns_mode()<0));
		}
		goto done;
	}
	if (strlen(body) > SB_REQUEST_MAX || !(p = parse(body)) ||
	    !text_ok(get(p,"action"),sizeof(action)-1) ||
	    (strlen(body)>ITEM_REQUEST_MAX && !word(str(p,"action"),"routing save test check"))) {
		err = "Invalid JSON request";
		goto done;
	}
	strcpy(action,str(p,"action")); /* Validated length above. */
	if (!strcmp(action,"cert_pin")) {
		/* A third-party URI may pin only the leaf. Derive the SPKI from
		 * one supplied public certificate, without fetching or saving it. */
		if (!fields(p,"action revision certificate") ||
		    !srv_pem_ok(p,"certificate","-----BEGIN CERTIFICATE-----\n","-----END CERTIFICATE-----\n")) {
			err = "Invalid public certificate";
			goto done;
		}
		BIO *bio = BIO_new_mem_buf(str(p,"certificate"),-1);
		X509 *cert = bio ? PEM_read_bio_X509(bio,NULL,NULL,NULL) : NULL;
		char pin[45], fingerprint[96];
		if (cert && X509_get0_pubkey(cert) && srv_pins(cert,pin,fingerprint)) {
			result = json_object_new_object();
			json_object_object_add(result,"pin",json_object_new_string(pin));
			json_object_object_add(result,"fingerprint",json_object_new_string(fingerprint));
		} else {
			err = "Invalid public certificate";
		}
		X509_free(cert);
		BIO_free(bio);
		goto done;
	}
	if (!strcmp(action,"result")) {
		result = probe_result(p,&err);
		goto done;
	}
	if (!private_dir(SB_RUNTIME) || (lock=open(SB_RUNTIME "/lock",
	    O_RDWR|O_CREAT|O_CLOEXEC|O_NOFOLLOW,0600))<0 || flock(lock,LOCK_EX|LOCK_NB)) {
		err = "Service busy or runtime directory unavailable";
		goto done;
	}
#ifdef SB_MANAGED_CORE
	if (word(action,"core_install core_check core_upgrade")) {
		err=core_action(p,action);
		if (!err) result=status_response(catalog=read_profile(),lan_ip,running);
		goto done;
	}
	if (access(SB_BINARY,X_OK) && word(action,"start restart check test save select srv_save srv_start geo_update feeds_update")) {
		err="Install sing-box first";
		goto done;
	}
#endif
	/* A notification retry may only apply the exact saved revision. Derive
	 * the event under the same lock as writes, without replaying a change. */
	if (word(action,"notify srv_notify")) {
		int server = !strcmp(action,"srv_notify");
		const char *key = server ? "srv_revision" : "revision";
		if (!fields(p,server ? "action srv_revision" : "action revision") ||
		    !integer(get(p,key),1,SB_MAX_ID)) {
			err = server ? "Invalid server request" : "Invalid node or action";
			goto done;
		}
		catalog = server ? srv_read() : read_profile();
		if (!catalog) {
			err = server ? "Server profile unreadable" : "Profile is unreadable";
			goto done;
		}
		if (number(p,key) != number(catalog,"revision")) {
			err = server ? "Server changed, reload first" : "Configuration changed, reload first";
			goto done;
		}
		if (server) {
			struct sb_server_plan plan;
			srv_plan(catalog,&plan);
			*notify = plan.count ? 2 : -2;
		} else {
			*notify = json_object_get_boolean(get(catalog,"enabled")) ? 1 : -1;
		}
		result = json_object_new_object();
		copy_key(result,p,key);
		goto done;
	}
	if (!strncmp(action,"srv_",4)) {
		result=srv_request(p,lan_ip,http_port,https_port,notify,&err);
		goto done;
	}
	catalog = read_profile();
	if (!catalog) {
		if (!strcmp(action,"stop") && fields(p,"action revision")) {
			if (!dns_flag(DNS_STOPPED)) err = "Service busy or runtime directory unavailable";
			else *notify = -1;
			goto done;
		}
		if (!access(SB_PROFILE,F_OK)) {
			err = "Profile is unreadable";
			goto done;
		}
		catalog = new_catalog(NULL);
	}
	int revision = number(catalog,"revision");
	Json *value = NULL;
	int multi = count(get(catalog,"nodes"))>1;
	int selected = json_object_object_get_ex(p,"relay_id",&value);
	if ((json_object_object_get_ex(p,"revision",&value)
	     ? !integer(value,revision,revision)
	     : selected || !strcmp(action,"delete_many") || (multi && word(action,"save select delete routing start restart")))) {
		err = "Configuration changed, reload first";
		goto done;
	}
	json_object_object_del(p,"revision");
	if (word(action,"geo_update feeds_update")) {
		err = fields(p,"action") ? geo_launch(0,!strcmp(action,"feeds_update")) : "Invalid update request";
		goto done;
	}
	if ((json_object_object_get_ex(p,"id",&value)
	     ? !integer(value,0,SB_MAX_ID)
	     : selected || (multi && word(action,"save check test share")))) {
		err = "Invalid node or action";
		goto done;
	}
	id = get(p,"id") ? number(p,"id") : number(catalog,"active");
	Json *saved = find_node(catalog,id);
	if (id && !saved) {
		err = "Node not found";
		goto done;
	}
	if (!strcmp(action,"share")) {
		const char *target = str(p,"target");
		if (!fields(p,"action target id") || !text_ok(get(p,"target"),8) ||
		    !word(target,"outbound relay") || !get(saved,target)) {
			err = "No saved node to share";
		} else {
			result = json_object_new_object();
			copy_key(result,saved,"id");
			json_object_object_add(result,"node",json_object_get(get(saved,target)));
		}
		goto done;
	}
	if (word(action,"test check save")) {
		json_object_object_del(p,"action");
		json_object_object_del(p,"id");
		err = prepare_draft(p,saved,catalog,selected);
		if (err) goto done;
		if (!strcmp(action,"test")) {
			result = start_probe(p,lan_ip,&err);
			goto done;
		}
		if (!strcmp(action,"check")) {
			int port = number(p,"port");
			if ((mode_of(p)&SB_MIXED) && (port == http_port || port == https_port))
				err = "Port is used by router management";
			else if ((mode_of(p)&SB_MIXED) && srv_port_reserved(port))
				err = "Server port already in use";
			else if (!check(p,lan_ip)) err = "sing-box check failed. Verify node and TLS settings";
			goto done;
		}
	}
	if (revision>=SB_MAX_ID) {
		err = "Invalid node or action";
		goto done;
	}
	err = apply_change(catalog,p,action,running,&id,&affected,&draft_check);
	if (err) goto done;
	put_number(catalog,"revision",++revision);
	/* Standby CRUD must not tear down unrelated proxy connections. */
	if (affected) put_number(catalog,"generation",revision);
	if (!valid_catalog(catalog)) {
		err = "Invalid node or action";
		goto done;
	}
	int port = number(catalog,"port");
	int enabled = json_object_get_boolean(get(catalog,"enabled"));
	if (enabled && (mode_of(catalog)&SB_MIXED) && (port == http_port || port == https_port)) {
		err = "Port is used by router management";
		goto done;
	}
	if (affected && strcmp(action,"stop") && (mode_of(catalog)&SB_MIXED) && srv_port_reserved(port)) {
		err = "Server port already in use";
		goto done;
	}
	if (!enabled) json_object_object_del(catalog,"entry");
	else if (affected && !supports_network(get(find_node(catalog,number(catalog,"active")),"outbound"),"tcp")) {
		err = "Active outbound must support TCP for AdGuard Home";
		goto done;
	} else if (affected && !entry_addresses(catalog,1,word(action,"start restart"))) {
		err = "Cannot bootstrap proxy endpoint";
		goto done;
	}
	if ((draft_check && !check(p,lan_ip)) ||
	    (affected && strcmp(action,"stop") && number(catalog,"active") && !check(catalog,lan_ip))) {
		err = "sing-box check failed. Verify node and TLS settings";
		goto done;
	}
	if (!access(DNS_STOPPED,F_OK) && unlink(DNS_STOPPED)) {
		err = "Service busy or runtime directory unavailable";
		goto done;
	}
	if (strlen(encode(catalog)) > PROFILE_MAX || !private_dir(SB_DIR) || replace(SB_PROFILE,catalog)) {
		err = "Could not save profile to JFFS";
		goto done;
	}
	if (enabled) dns_flag(DNS_REQUIRED);
	else unlink(DNS_REQUIRED);
	if (affected) *notify = enabled ? 1 : -1;
	result = json_object_new_object();
	put_number(result,"revision",revision);
	if (!strcmp(action,"save")) put_number(result,"id",id);
done:
	if (lock >= 0) close(lock);
	if (!result) result = json_object_new_object();
	json_object_object_add(result,"ok",json_object_new_boolean(!err));
	json_object_object_add(result,"error",json_object_new_string(err ? err : ""));
	response = strdup(encode(result));
	json_object_put(result);
	if (catalog) json_object_put(catalog);
	if (p) json_object_put(p);
	return response;
}

void sb_notify_failed(char **reply)
{
	Json *result = *reply ? parse(*reply) : NULL;
	/* An emergency stop of an unreadable profile can request an event
	 * without committing anything. Preserve its original error. */
	if (!result || json_object_get_boolean(get(result,"ok"))) {
		free(*reply);
		if (result && (get(result,"revision") || get(result,"srv_revision"))) {
			json_object_object_add(result,"ok",json_object_new_boolean(0));
			json_object_object_add(result,"saved",json_object_new_boolean(1));
			json_object_object_add(result,"error",json_object_new_string("Saved, service notification failed"));
			*reply = strdup(encode(result));
		} else {
			*reply = strdup("{\"ok\":false,\"error\":\"Service notification failed\"}");
		}
	}
	if (result) json_object_put(result);
}

#ifdef SB_MANAGED_CORE
static void sb_drain_stream(FILE *stream, int len)
{
	unsigned char *trash;
	unsigned long left = len > 0 ? (unsigned long)len : 0UL;
	if (!stream || !left || left > (unsigned long)SB_REQUEST_MAX)
		return;
	trash = malloc(4096);
	if (!trash)
		return;
	while (left > 0) {
		size_t want = left < 4096UL ? (size_t)left : 4096UL;
		size_t got = fread(trash, 1, want, stream);
		if (got == 0 || feof(stream) || ferror(stream))
			break;
		left -= (unsigned long)got;
	}
	free(trash);
}
#endif

char *sb_core_upload(FILE *stream, int len, const char *lan_ip, int running)
{
#ifndef SB_MANAGED_CORE
	(void)stream;
	(void)len;
	(void)lan_ip;
	(void)running;
	return strdup("{\"ok\":false,\"error\":\"Core upload unavailable\"}");
#else
	const char *err = NULL;
	const char *tmp = SB_CORE_UPLOAD ".tmp";
	int gate = -1, fd = -1, out = -1;
	Json *catalog = NULL, *result = NULL;
	char *response;

	if (!stream || len <= 0 || (unsigned long)len > SB_CORE_UPLOAD_MAX) {
		err = "Invalid core archive size";
		goto done;
	}
	if (!private_dir(SB_RUNTIME) || !private_dir(CORE_RUN)) {
		sb_drain_stream(stream, len);
		err = "Core update unavailable";
		goto done;
	}
	gate = core_enter(CORE_GATE);
	if (gate < 0) {
		sb_drain_stream(stream, len);
		err = "Core update busy";
		goto done;
	}
	fd = core_enter(CORE_LOCK);
	if (fd >= 0)
		unlink(CORE_REQUEST);
	close(gate);
	gate = -1;
	if (fd < 0) {
		sb_drain_stream(stream, len);
		err = "Core update busy";
		goto done;
	}
	unlink(tmp);
	unlink(SB_CORE_UPLOAD);
	out = open(tmp, O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC, 0600);
	if (out < 0) {
		sb_drain_stream(stream, len);
		err = "Core upload storage unavailable";
		goto done;
	}
	{
		unsigned char *buf = malloc(32768);
		unsigned long left = (unsigned long)len;
		int io_ok = (buf != NULL);
		while (io_ok && left > 0) {
			size_t want = left < 32768UL ? (size_t)left : 32768UL;
			size_t got = fread(buf, 1, want, stream);
			if (got == 0) {
				io_ok = 0;
				break;
			}
			left -= (unsigned long)got;
			size_t pos = 0;
			while (io_ok && pos < got) {
				ssize_t w = write(out, buf + pos, got - pos);
				if (w < 0 && errno == EINTR)
					continue;
				if (w <= 0) {
					io_ok = 0;
					break;
				}
				pos += (size_t)w;
			}
			if (left > 0 && (feof(stream) || ferror(stream))) {
				io_ok = 0;
				break;
			}
		}
		free(buf);
		if (!io_ok || ferror(stream) || fsync(out) != 0 || fchmod(out, 0600) != 0)
			io_ok = 0;
		if (close(out) != 0)
			io_ok = 0;
		out = -1;
		if (!io_ok || rename(tmp, SB_CORE_UPLOAD) != 0) {
			unlink(tmp);
			unlink(SB_CORE_UPLOAD);
			err = "Core upload transfer failed";
			goto done;
		}
	}
	if (!core_spawn_locked(fd, "--install-file", SB_CORE_UPLOAD, NULL)) {
		unlink(SB_CORE_UPLOAD);
		err = "Core update unavailable";
		goto done;
	}
	result = status_response(catalog = read_profile(), lan_ip, running);
done:
	if (out >= 0) {
		close(out);
		unlink(tmp);
	}
	if (gate >= 0)
		close(gate);
	if (fd >= 0)
		close(fd);
	if (!result)
		result = json_object_new_object();
	json_object_object_add(result, "ok", json_object_new_boolean(!err));
	json_object_object_add(result, "error", json_object_new_string(err ? err : ""));
	response = strdup(encode(result));
	json_object_put(result);
	if (catalog)
		json_object_put(catalog);
	return response;
#endif
}
