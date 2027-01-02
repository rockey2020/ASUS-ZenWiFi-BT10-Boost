/* AdGuard Home on the BT10 gateway. PID 1 serializes service changes. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "rc.h"
#include "../singbox/config.h"
#include "bt10_doh.h"
#include "../adguardhome/credentials.h"
#include <arpa/inet.h>
#include <ifaddrs.h>
#include <sched.h>
#include <signal.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <errno.h>
#include <stdint.h>
#include <stdlib.h>
#include <time.h>

#define SHARE "/usr/share/adguardhome"
#define WORK  "/var/run/adguardhome"
#define CONFIG WORK "/AdGuardHome.yaml"
#define BINDINGS WORK "/listeners"

/* IPTV may use a WAN bridge such as br101. Only accept active interfaces
 * from the LAN and SDN configuration, including SDNs that share br0. */
int bt10_dns_interfaces(char names[][IFNAMSIZ])
{
	MTLAN_T *net = (MTLAN_T *)INIT_MTLAN(sizeof(MTLAN_T));
	size_t i, count = 0;
	int j, n = 0;

	if (net)
		get_mtlan(net, &count);
	for (i = 0; i <= count && i <= MTLAN_MAXINUM; ++i) {
		const char *name = i ? net[i-1].nw_t.ifname : nvram_safe_get("lan_ifname");
		if (i && !net[i-1].enable)
			continue;
		if ((strncmp(name, "br", 2) || !name[2] ||
		     name[2 + strspn(name + 2, "0123456789")]) &&
		    strcmp(name, "tun22") && strcmp(name, "tun23"))
			continue;
		if (strlen(name) >= IFNAMSIZ)
			continue;
		for (j = 0; j < n && strcmp(name, names[j]); ++j)
			;
		if (j == n)
			strcpy(names[n++], name);
	}
	if (net)
		FREE_MTLAN(net);
	/* These names belong to VPN servers, not WAN tunnels (wgc*, tun1*).
	 * Preinstall rules on the reserved names, including before the first
	 * connection. Only interfaces actually up will supply bind addresses. */
#ifdef RTCONFIG_WIREGUARD
	strcpy(names[n++], "wgs1");
	strcpy(names[n++], "wgs2");
#endif
#ifdef RTCONFIG_OPENVPN
	strcpy(names[n++], "tun21");
	strcpy(names[n++], "tap21");
#endif
	return n;
}

/* Bind the actual LAN/SDN addresses, never a wildcard or a WAN interface.
 * Include the zone for link-local IPv6 addresses on different bridges. */
static int listeners(char *out, size_t size)
{
	struct ifaddrs *list, *it;
	char addr[INET6_ADDRSTRLEN];
	size_t used;
	char (*names)[IFNAMSIZ];
	int n, i, count;

	names = calloc(BT10_DNS_IF_MAX, sizeof(*names));
	if (!names)
		return -1;
	count = bt10_dns_interfaces(names);
	if (getifaddrs(&list) < 0) {
		free(names);
		return -1;
	}
	strcpy(out, "[127.0.0.1");
	used = strlen(out);
	for (it = list; it; it = it->ifa_next) {
		const char *name = it->ifa_name;
		const char *zone = "";
		struct sockaddr *sa = it->ifa_addr;
		int loop = !strcmp(name, "lo");
		if (!sa || !(it->ifa_flags & IFF_UP))
			continue;
		for (i = 0; i < count && strcmp(name, names[i]); ++i)
			;
		if (!loop && i == count)
			continue;
		if (sa->sa_family == AF_INET && !loop) {
			struct in_addr *a = &((struct sockaddr_in *)sa)->sin_addr;
			if (!a->s_addr || !inet_ntop(AF_INET, a, addr, sizeof(addr)))
				continue;
		} else if (sa->sa_family == AF_INET6) {
			struct in6_addr *a = &((struct sockaddr_in6 *)sa)->sin6_addr;
			if (IN6_IS_ADDR_UNSPECIFIED(a) || !inet_ntop(AF_INET6, a, addr, sizeof(addr)))
				continue;
			/* Skip tentative addresses while IPv6 duplicate detection runs.
			 * One unusable address would prevent all of AGH from starting. */
			int fd = socket(AF_INET6, SOCK_DGRAM, 0);
			if (fd < 0)
				continue;
			int ready = bind(fd, sa, sizeof(struct sockaddr_in6)) == 0;
			close(fd);
			if (!ready)
				continue;
			if (IN6_IS_ADDR_LINKLOCAL(a))
				zone = name;
		} else
			continue;

		n = snprintf(out + used, size - used, ", \"%s%s%s\"", addr, *zone ? "%" : "", zone);
		if (n < 0 || (size_t)n + 2 > size - used) {
			freeifaddrs(list);
			free(names);
			return -1;
		}
		used += n;
	}
	freeifaddrs(list);
	free(names);
	strcpy(out + used, "]");
	return 0;
}

static int current_listeners(const char *hosts, int proxy);
#include <dirent.h>
#include <fcntl.h>
#include <strings.h>
#include "../singbox/wan_dns.h"
#ifndef BT10_WAN_DNS_FILE
#define BT10_WAN_DNS_FILE "/tmp/resolv.dnsmasq"
#endif
#define WAN_DNS_STAMP WORK "/wan_dns"
#define IPSET_STAMP WORK "/ipset_stamp"
#define WAIT_COUNT WORK "/wait-count"
#ifndef SB_IPSET_CONF
#define SB_IPSET_CONF "/var/run/bt10-singbox/ipset.conf"
#endif
#define BT10_IPSET_CONF_MAX 131072
#ifndef BT10_PROC_ROOT
#define BT10_PROC_ROOT "/proc"
#endif
#ifndef BT10_PROC_NET_UDP
#define BT10_PROC_NET_UDP BT10_PROC_ROOT "/net/udp"
#endif
#ifndef BT10_AGH_WAIT_MS
#define BT10_AGH_WAIT_MS 12000ULL
#endif
#ifndef BT10_AGH_PXDOM_WAIT_MS
#define BT10_AGH_PXDOM_WAIT_MS 15000ULL
#endif
#ifndef BT10_AGH_WATCHDOG_GRACE
#define BT10_AGH_WATCHDOG_GRACE 3
#endif
#if !defined(__RC_H__) && !defined(bt10_singbox_pxdom_active)
static int bt10_singbox_pxdom_active(void) { return 0; }
#endif
#if !defined(__RC_H__) && !defined(bt10_singbox_pxdom_clear_degraded)
static void bt10_singbox_pxdom_clear_degraded(void) {}
#endif
#if !defined(__RC_H__) && !defined(bt10_singbox_fallback_tproxy_if_pxdom)
static void bt10_singbox_fallback_tproxy_if_pxdom(void) {}
#endif

#ifndef bt10_adguard_dns_listening
static int bt10_agh_pid_has_socket(const char *pid_str, unsigned long inode)
{
	char dir[256], path[300];
	struct dirent *e;
	struct stat st;
	DIR *dp;
	int found = 0;

	if (snprintf(dir, sizeof(dir), "%s/%s/fd", BT10_PROC_ROOT, pid_str) >= (int)sizeof(dir))
		return 0;
	dp = opendir(dir);
	if (!dp)
		return 0;
	while ((e = readdir(dp)) != NULL) {
		if (e->d_name[0] < '0' || e->d_name[0] > '9')
			continue;
		if (snprintf(path, sizeof(path), "%s/%.20s", dir, e->d_name) >= (int)sizeof(path))
			continue;
		if (!stat(path, &st) && S_ISSOCK(st.st_mode) && (unsigned long)st.st_ino == inode) {
			found = 1;
			break;
		}
	}
	closedir(dp);
	return found;
}

static int bt10_agh_owns_socket(unsigned long inode)
{
	DIR *dp;
	struct dirent *e;
	int found = 0;

	if (inode == 0UL)
		return 0;
	dp = opendir(BT10_PROC_ROOT);
	if (!dp)
		return 0;
	while ((e = readdir(dp)) != NULL) {
		char path[256], comm[32];
		FILE *fp;
		size_t len;

		if (e->d_name[0] < '1' || e->d_name[0] > '9' ||
		    strspn(e->d_name, "0123456789") != strlen(e->d_name))
			continue;
		if (snprintf(path, sizeof(path), "%s/%s/comm", BT10_PROC_ROOT, e->d_name) >= (int)sizeof(path))
			continue;
		fp = fopen(path, "r");
		if (!fp)
			continue;
		if (fgets(comm, sizeof(comm), fp)) {
			len = strlen(comm);
			while (len > 0 && (comm[len - 1] == '\n' || comm[len - 1] == '\r'))
				comm[--len] = '\0';
			if (!strcmp(comm, "AdGuardHome") && bt10_agh_pid_has_socket(e->d_name, inode))
				found = 1;
		}
		fclose(fp);
		if (found)
			break;
	}
	closedir(dp);
	return found;
}

int bt10_adguard_dns_listening(void)
{
	FILE *fp = fopen(BT10_PROC_NET_UDP, "r");
	char line[512], addr[33];
	unsigned port = 0, st = 0;
	unsigned long inode = 0;
	int found = 0;

	if (!fp)
		return 0;
	while (fgets(line, sizeof(line), fp)) {
		if (sscanf(line, "%*u: %32[0-9a-fA-F]:%x %*s %x %*s %*s %*s %*s %*s %lu",
		           addr, &port, &st, &inode) == 4 &&
		    port == 53U && st == 7U && inode > 0UL &&
		    !strcasecmp(addr, "0100007F") &&
		    bt10_agh_owns_socket(inode)) {
			found = 1;
			break;
		}
	}
	fclose(fp);
	return found;
}
#endif

static int current_ipset_stamp(int proxy, char *out, size_t size)
{
	struct stat st;
	unsigned char buf[1024];
	uint64_t fnv = 14695981039346656037ULL;
	ssize_t n, total = 0;
	int fd;

	if (out && size)
		snprintf(out, size, "-");
	if (!proxy || !bt10_singbox_pxdom_active())
		return 0;
	fd = open(SB_IPSET_CONF, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0)
		return 0;
	if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) ||
	    st.st_size <= 0 || st.st_size > BT10_IPSET_CONF_MAX || (st.st_mode & 0077) != 0) {
		close(fd);
		return 0;
	}
	for (;;) {
		ssize_t i;
		n = read(fd, buf, sizeof(buf));
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			break;
		total += n;
		if (total > BT10_IPSET_CONF_MAX) {
			close(fd);
			return 0;
		}
		for (i = 0; i < n; ++i) {
			fnv ^= (uint64_t)buf[i];
			fnv *= 1099511628211ULL;
		}
	}
	close(fd);
	if (n < 0 || total != (ssize_t)st.st_size)
		return 0;
	if (out && size) {
		snprintf(out, size, "1:%llu:%lld:%lld:%016llx",
		         (unsigned long long)st.st_ino,
		         (long long)st.st_mtime,
		         (long long)st.st_size,
		         (unsigned long long)fnv);
	}
	return 1;
}

static void current_wan_dns_str(const char *hosts, int proxy, char *out, size_t size)
{
	struct {
		struct bt10_wan_dns_ctx ctx;
		struct bt10_wan_dns_list list;
	} *w;

	if (!out || !size)
		return;
	if (proxy) {
		snprintf(out, size, "-");
		return;
	}
	w = calloc(1, sizeof(*w));
	if (!w) {
		snprintf(out, size, "-");
		return;
	}
	bt10_wan_dns_add_lan_net(&w->ctx,
	                         nvram_safe_get("lan_ipaddr"),
	                         nvram_safe_get("lan_netmask"));
	bt10_wan_dns_parse_hosts_lan(hosts, &w->ctx);
	bt10_wan_dns_parse_file(BT10_WAN_DNS_FILE, &w->ctx, &w->list);
	if (w->list.count > 0)
		bt10_wan_dns_format(&w->list, out, size);
	else
		snprintf(out, size, "-");
	free(w);
}

static int current_listeners(const char *hosts, int proxy)
{
	char *old = malloc(4098);
	int match;

	if (!old)
		return 0;
	match = f_read_string(BINDINGS, old, 4098) > 1 &&
	        old[0] == (proxy ? 'P' : 'D') && !strcmp(old + 1, hosts);
	if (match && !proxy) {
		char *want = malloc(384);
		if (!want) {
			match = 0;
		} else {
			char *have = want + 192;
			current_wan_dns_str(hosts, 0, want, 192);
			if (f_read_string(WAN_DNS_STAMP, have, 192) <= 0 || strcmp(have, want) != 0)
				match = 0;
			free(want);
		}
	} else if (match && proxy) {
		char *want = malloc(256);
		if (!want) {
			match = 0;
		} else {
			char *have = want + 128;
			int pxdom = bt10_singbox_pxdom_active();
			int active = current_ipset_stamp(1, want, 128);
			int hlen = f_read_string(IPSET_STAMP, have, 128);
			if (pxdom && !active) {
				match = 0;
			} else if (active) {
				if (hlen <= 0 || strcmp(have, want) != 0)
					match = 0;
			} else if (hlen > 0 && strcmp(have, "-") != 0) {
				match = 0;
			}
			free(want);
		}
	}
	free(old);
	return match;
}

/* NTP may complete well after DNS starts.  The marker is in the private
 * RAM work directory and only applies to this boot.  Do not gate DNS on it. */
static void note_clock_sync(void)
{
	if (nvram_match("ntp_ready", "1") && access(WORK "/clock-ready", F_OK))
		f_write_string(WORK "/clock-ready", "1", 0, 0600);
}

static int prepare_config_full(const char *hosts, int proxy,
                               char *wan_stamp, size_t wan_stamp_size,
                               char *ipset_stamp, size_t ipset_stamp_size)
{
	static const char key[] = "  bind_hosts: [127.0.0.1]";
	struct {
		char buf[4096];
		char record[32 + 1 + 60 + 1 + 1];
		char name[33];
		char hash[61];
		char account[96];
		char old[96];
		char ipset_local[128];
		struct bt10_wan_dns_ctx wan_ctx;
		struct bt10_wan_dns_list wan_list;
	} *w = NULL;
	char *pos, *user, *dns;
	const char *p;
	struct stat st;
	FILE *fp = NULL;
	int len, ok = 1, in_dns = 0, in_ecs = 0;
	int saw_opt = 0, saw_mode = 0, saw_ecs = 0, saw_ecs_custom = 0;
	int use_ipset = 0, wrote_ipset = 0;
	int last_had_nl = 1, rc = -1;

	if (wan_stamp && wan_stamp_size)
		snprintf(wan_stamp, wan_stamp_size, "-");
	if (ipset_stamp && ipset_stamp_size)
		snprintf(ipset_stamp, ipset_stamp_size, "-");
	if ((mkdir(WORK, 0700) && errno != EEXIST) || lstat(WORK, &st) ||
	    !S_ISDIR(st.st_mode) || st.st_uid != 0 || (st.st_mode & 0077))
		return -1;
	note_clock_sync();
	w = calloc(1, sizeof(*w));
	if (!w)
		return -1;
	{
		int pxdom_active = (proxy && bt10_singbox_pxdom_active());
		use_ipset = current_ipset_stamp(proxy, w->ipset_local, sizeof(w->ipset_local));
		/* Fail closed if pxdom is active in kernel/SB_STATE but ipset.conf is
		 * missing, unreadable, empty, or oversized so caller triggers full TPROXY. */
		if (pxdom_active && !use_ipset)
			goto out;
	}
	if (ipset_stamp && ipset_stamp_size)
		snprintf(ipset_stamp, ipset_stamp_size, "%s", w->ipset_local);
	/* Read credentials into heap buffer w->record with identical checks to
	 * agh_credentials_read() so start_bt10_adguard stays well under 512B stack
	 * with zero indexed stack stores. */
	{
		int cfd = -1;
		ssize_t cn, csize;
		const char *saved;

		if (!agh_private_dir())
			cfd = open(AGH_CREDENTIAL_PATH, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
		if (cfd < 0) {
			if (errno != ENOENT)
				goto out;
			strcpy(w->name, "admin");
			strcpy(w->hash, AGH_DEFAULT_HASH);
		} else {
			if (fstat(cfd, &st) || !S_ISREG(st.st_mode) || st.st_uid != geteuid() ||
			    (st.st_mode & 077) || st.st_nlink != 1 || st.st_size < 63 || st.st_size > 94) {
				close(cfd);
				goto out;
			}
			csize = (ssize_t)st.st_size;
			cn = read(cfd, w->record, sizeof(w->record));
			close(cfd);
			if (cn != csize || memchr(w->record, 0, (size_t)cn) ||
			    w->record[cn - 1] != '\n' || w->record[cn - 62] != '\n')
				goto out;
			w->record[cn - 1] = w->record[cn - 62] = 0;
			saved = w->record + cn - 61;
			if (!agh_username_valid(w->record) || strncmp(saved, "$2b$10$", 7) ||
			    strspn(saved + 7, "./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789") != 53)
				goto out;
			strcpy(w->name, w->record);
			strcpy(w->hash, saved);
		}
	}

	len = f_read_string(SHARE "/AdGuardHome.yaml", w->buf, sizeof(w->buf));
	if (len <= 0 || len >= (int)sizeof(w->buf) - 1 ||
	    (proxy && bt10_doh_proxy_config(w->buf, sizeof(w->buf))) ||
	    !(pos = strstr(w->buf, key)))
		goto out;
	user = strstr(w->buf, "\nusers:\n");
	dns = strstr(w->buf, "\ndns:\n");
	if (!user || !dns || user >= dns || dns >= pos)
		goto out;

	if (!proxy) {
		/* Single atomic parse reused for both AdGuardHome.yaml and WAN_DNS_STAMP. */
		bt10_wan_dns_add_lan_net(&w->wan_ctx,
		                         nvram_safe_get("lan_ipaddr"),
		                         nvram_safe_get("lan_netmask"));
		bt10_wan_dns_parse_hosts_lan(hosts, &w->wan_ctx);
		bt10_wan_dns_parse_file(BT10_WAN_DNS_FILE, &w->wan_ctx, &w->wan_list);
		if (wan_stamp && wan_stamp_size) {
			if (w->wan_list.count > 0)
				bt10_wan_dns_format(&w->wan_list, wan_stamp, wan_stamp_size);
			else
				snprintf(wan_stamp, wan_stamp_size, "-");
		}
	}

	/* Revoke previous browser sessions on rotation, including a password
	 * change that keeps the same username. Keep sessions on LAN changes. */
	snprintf(w->account, sizeof(w->account), "%s\n%s\n", w->name, w->hash);
	if (f_read_string(WORK "/account", w->old, sizeof(w->old)) <= 0 || strcmp(w->old, w->account)) {
		if ((unlink(WORK "/data/sessions.db") && errno != ENOENT) ||
		    f_write_string(WORK "/account", w->account, 0, 0600) < 0)
			goto out;
	}
	if (!(fp = fopen(CONFIG ".new", "w")))
		goto out;
	if (fwrite(w->buf, 1, (size_t)(user - w->buf), fp) != (size_t)(user - w->buf) ||
	    fprintf(fp, "\nusers:\n  - name: '%s'\n    password: '%s'\n", w->name, w->hash) < 0)
		ok = 0;

	/* Emit YAML from top-level dns: onward. In direct mode prepend validated
	 * live WAN ISP DNS and enforce parallel + cache_optimistic + ECS enabled.
	 * In proxy mode keep stamped DoH only and strictly disable ECS & use_custom. */
	p = dns + 1;
	while (*p && ok) {
		const char *nl = strchr(p, '\n');
		size_t llen = nl ? (size_t)(nl - p) : strlen(p);
		int has_nl = (nl != NULL);

		if (llen > 0 && p[0] != ' ' && p[0] != '\t' && p[0] != '#') {
			int is_dns = 0;
			if (llen >= 4 && strncmp(p, "dns:", 4) == 0) {
				size_t k = 4;
				while (k < llen && (p[k] == ' ' || p[k] == '\t'))
					k++;
				if (k == llen || p[k] == '#')
					is_dns = 1;
			}
			if (in_ecs && proxy && !saw_ecs_custom) {
				if (!last_had_nl && fputc('\n', fp) == EOF)
					ok = 0;
				if (ok && fputs("    use_custom: false\n", fp) == EOF)
					ok = 0;
				saw_ecs_custom = 1;
				last_had_nl = 1;
			}
			in_ecs = 0;
			if (is_dns) {
				in_dns = 1;
			} else {
				if (in_dns) {
					if (!last_had_nl && (!saw_opt || !saw_mode || !saw_ecs || (use_ipset && !wrote_ipset)) && fputc('\n', fp) == EOF)
						ok = 0;
					if (ok && !saw_mode && fputs(proxy ? "  upstream_mode: load_balance\n" : "  upstream_mode: parallel\n", fp) == EOF)
						ok = 0;
					if (ok && !saw_opt && fputs("  cache_optimistic: true\n", fp) == EOF)
						ok = 0;
					if (ok && !saw_ecs &&
					    fprintf(fp, proxy
					            ? "  edns_client_subnet:\n    enabled: false\n    use_custom: false\n"
					            : "  edns_client_subnet:\n    enabled: true\n") < 0)
						ok = 0;
					if (ok && use_ipset && !wrote_ipset &&
					    fprintf(fp, "  ipset_file: %s\n", SB_IPSET_CONF) < 0)
						ok = 0;
					saw_mode = saw_opt = saw_ecs = wrote_ipset = 1;
				}
				in_dns = 0;
			}
			if (ok && (fwrite(p, 1, llen, fp) != llen ||
			           (has_nl && fputc('\n', fp) == EOF)))
				ok = 0;
		} else {
			int leaving_ecs = in_ecs && llen >= 3 && p[0] == ' ' && p[1] == ' ' && p[2] != ' ';
			if (leaving_ecs) {
				if (proxy && !saw_ecs_custom) {
					if (!last_had_nl && fputc('\n', fp) == EOF)
						ok = 0;
					if (ok && fputs("    use_custom: false\n", fp) == EOF)
						ok = 0;
					saw_ecs_custom = 1;
					last_had_nl = 1;
				}
				in_ecs = 0;
			}
			if (!ok) {
				/* fall through to exit loop */
			} else if (in_dns && p == pos) {
				size_t klen = strlen(key);
				if (fprintf(fp, "  bind_hosts: %s", hosts) < 0 ||
				    (llen > klen && fwrite(p + klen, 1, llen - klen, fp) != llen - klen) ||
				    (has_nl && fputc('\n', fp) == EOF))
					ok = 0;
			} else if (in_dns && !proxy && w->wan_list.count > 0 &&
			           llen >= 17 && strncmp(p, "  upstream_dns: [", 17) == 0) {
				int i;
				const char *rest = p + 17;
				size_t rlen = llen - 17;
				if (fputs("  upstream_dns: [", fp) == EOF)
					ok = 0;
				for (i = 0; i < w->wan_list.count && ok; i++) {
					if (fprintf(fp, "\"%s\"", w->wan_list.addrs[i]) < 0)
						ok = 0;
					else if ((i + 1 < w->wan_list.count || (rlen > 0 && rest[0] != ']')) &&
					         fputs(", ", fp) == EOF)
						ok = 0;
				}
				if (ok && (fwrite(rest, 1, rlen, fp) != rlen ||
				           (has_nl && fputc('\n', fp) == EOF)))
					ok = 0;
			} else if (in_dns && llen >= 16 && strncmp(p, "  upstream_mode:", 16) == 0) {
				if (fputs(proxy ? "  upstream_mode: load_balance" : "  upstream_mode: parallel", fp) == EOF ||
				    (has_nl && fputc('\n', fp) == EOF))
					ok = 0;
				saw_mode = 1;
			} else if (in_dns && llen >= 13 && strncmp(p, "  ipset_file:", 13) == 0) {
				/* Managed dynamically at end of dns: section only when pxdom is active. */
				last_had_nl = 1;
				p = nl ? (nl + 1) : (p + llen);
				continue;
			} else if (in_dns && llen >= 21 && strncmp(p, "  edns_client_subnet:", 21) == 0) {
				in_ecs = 1;
				saw_ecs = 1;
				saw_ecs_custom = 0;
				if (fwrite(p, 1, llen, fp) != llen ||
				    (has_nl && fputc('\n', fp) == EOF))
					ok = 0;
			} else if (in_dns && in_ecs && llen >= 12 && strncmp(p, "    enabled:", 12) == 0) {
				if (fprintf(fp, "    enabled: %s", proxy ? "false" : "true") < 0 ||
				    (has_nl && fputc('\n', fp) == EOF))
					ok = 0;
			} else if (in_dns && in_ecs && llen >= 15 && strncmp(p, "    use_custom:", 15) == 0) {
				if (proxy) {
					if (!saw_ecs_custom) {
						if (fputs("    use_custom: false", fp) == EOF ||
						    (has_nl && fputc('\n', fp) == EOF))
							ok = 0;
					}
				} else {
					if (fwrite(p, 1, llen, fp) != llen ||
					    (has_nl && fputc('\n', fp) == EOF))
						ok = 0;
				}
				saw_ecs_custom = 1;
			} else if (in_dns && llen >= 19 && strncmp(p, "  cache_optimistic:", 19) == 0) {
				const char *val = p + 19;
				const char *end = p + llen;
				const char *vend;
				while (val < end && (*val == ' ' || *val == '\t'))
					val++;
				vend = val;
				while (vend < end && *vend != ' ' && *vend != '\t' && *vend != '#')
					vend++;
				if ((vend - val) == 5 && strncmp(val, "false", 5) == 0) {
					if (fputs("  cache_optimistic: true", fp) == EOF ||
					    (vend < end && fwrite(vend, 1, (size_t)(end - vend), fp) != (size_t)(end - vend)) ||
					    (has_nl && fputc('\n', fp) == EOF))
						ok = 0;
				} else {
					if (fwrite(p, 1, llen, fp) != llen ||
					    (has_nl && fputc('\n', fp) == EOF))
						ok = 0;
				}
				saw_opt = 1;
			} else {
				if (fwrite(p, 1, llen, fp) != llen ||
				    (has_nl && fputc('\n', fp) == EOF))
					ok = 0;
			}
		}
		last_had_nl = has_nl;
		p = nl ? (nl + 1) : (p + llen);
	}
	if (ok && in_ecs && proxy && !saw_ecs_custom) {
		if (!last_had_nl && fputc('\n', fp) == EOF)
			ok = 0;
		if (ok && fputs("    use_custom: false\n", fp) == EOF)
			ok = 0;
		saw_ecs_custom = 1;
		last_had_nl = 1;
	}
	if (ok && in_dns) {
		if (!last_had_nl && (!saw_opt || !saw_mode || !saw_ecs || (use_ipset && !wrote_ipset)) && fputc('\n', fp) == EOF)
			ok = 0;
		if (ok && !saw_mode && fputs(proxy ? "  upstream_mode: load_balance\n" : "  upstream_mode: parallel\n", fp) == EOF)
			ok = 0;
		if (ok && !saw_opt && fputs("  cache_optimistic: true\n", fp) == EOF)
			ok = 0;
		if (ok && !saw_ecs &&
		    fprintf(fp, proxy
		            ? "  edns_client_subnet:\n    enabled: false\n    use_custom: false\n"
		            : "  edns_client_subnet:\n    enabled: true\n") < 0)
			ok = 0;
		if (ok && use_ipset && !wrote_ipset &&
		    fprintf(fp, "  ipset_file: %s\n", SB_IPSET_CONF) < 0)
			ok = 0;
	}
	if (!ok || ferror(fp) || fflush(fp) != 0)
		ok = 0;
	if (fclose(fp) != 0)
		ok = 0;
	fp = NULL;
	if (!ok || chmod(CONFIG ".new", 0600) != 0) {
		unlink(CONFIG ".new");
		goto out;
	}
	rc = 0;
out:
	if (fp) {
		fclose(fp);
		unlink(CONFIG ".new");
	}
	free(w);
	return rc;
}

static int prepare_config_with_wan(const char *hosts, int proxy,
                                   char *wan_stamp, size_t wan_stamp_size)
{
	return prepare_config_full(hosts, proxy, wan_stamp, wan_stamp_size, NULL, 0);
}

static int __attribute__((unused)) prepare_config(const char *hosts, int proxy)
{
	return prepare_config_full(hosts, proxy, NULL, 0, NULL, 0);
}

void stop_bt10_adguard(void)
{
	unlink(BINDINGS);
	unlink(WAN_DNS_STAMP);
	unlink(IPSET_STAMP);
	unlink(WAIT_COUNT);
	if (pids("AdGuardHome"))
		killall_tk("AdGuardHome");
}

static void bt10_sleep_ms(unsigned int ms)
{
	struct timespec req, rem;

	req.tv_sec = (time_t)(ms / 1000u);
	req.tv_nsec = (long)(ms % 1000u) * 1000000L;
	while (nanosleep(&req, &rem) < 0 && errno == EINTR)
		req = rem;
}

static uint64_t bt10_mono_ms(void)
{
	struct timespec ts;
	static uint64_t fallback_ms = 0;

	if (clock_gettime(CLOCK_MONOTONIC, &ts) == 0 && ts.tv_sec >= 0 && ts.tv_nsec >= 0)
		return (uint64_t)ts.tv_sec * 1000ULL + (uint64_t)(ts.tv_nsec / 1000000L);
	fallback_ms += 10ULL;
	return fallback_ms;
}

/* Never change PID 1's group or exempt every uid 0 process from filtering. */
int bt10_adguard_exec(void)
{
	char state[3];
	if (f_read_string(BINDINGS, state, sizeof(state)) < 1 ||
	    (state[0] != 'P' && state[0] != 'D') ||
	    setenv("BT10_AGH_DIR", AGH_CREDENTIAL_DIR, 1) ||
	    setenv("BT10_AGH_CLOCK", WORK "/clock-ready", 1) ||
	    setenv("BT10_AGH_PROXY", state[0] == 'P' ? "1" : "0", 1) ||
	    setenv("GOMAXPROCS", "2", 1) ||
	    setenv("GOMEMLIMIT", "192MiB", 1))
		return 1;
#ifdef __linux__
	{
		/* Pin AdGuardHome to CPU0 + CPU2 (0x5), orthogonal to sing-box CPU1 + CPU3 (0xA). */
		cpu_set_t mask;
		CPU_ZERO(&mask);
		CPU_SET(0, &mask);
		CPU_SET(2, &mask);
		(void)sched_setaffinity(0, sizeof(mask), &mask);
	}
#endif
	{
		struct rlimit rl = { 4096, 4096 };
		(void)setrlimit(RLIMIT_NOFILE, &rl);
	}
	(void)setpriority(PRIO_PROCESS, 0, 2);
	if (setgid(BT10_AGH_GID) == 0)
		execl("/usr/sbin/AdGuardHome", "AdGuardHome", "-c", CONFIG, "-w", WORK,
		      "--no-check-update", (char *)NULL);
	syslog(LOG_ERR, "AdGuard Home launcher: %s", strerror(errno));
	return 1;
}

void start_bt10_adguard(void)
{
	static char *argv[] = { "/sbin/rc", "--bt10-adguard", NULL };
	pid_t pid = 0;
	char *state = NULL, *hosts, *wan_stamp = NULL, *ipset_stamp = NULL;
	const char *fail_reason = "setup error";
	int proxy, pxdom, iter, alive = 0;
	uint64_t deadline;

	if (!bt10_adguard_enabled())
		return;
	proxy=sb_dns_mode();
	/* An enabled, starting or broken client must NEVER inherit direct
	 * upstream sockets. Wait for all owned loopback forwards. */
	if (proxy<0 || (proxy && !bt10_singbox_dns_ready())) {
		stop_bt10_adguard();
		bt10_singbox_fallback_tproxy_if_pxdom();
		return;
	}
	state = malloc(4097 + 192 + 128);
	if (!state)
		goto error;
	hosts = state + 1;
	wan_stamp = state + 4097;
	ipset_stamp = state + 4097 + 192;
	state[0]=proxy ? 'P' : 'D';
	if (listeners(hosts, 4096) < 0)
		goto error;
	if (pids("AdGuardHome") && bt10_adguard_dns_listening() && current_listeners(hosts,proxy)) {
		free(state);
		unlink(WAIT_COUNT);
		if (proxy && bt10_singbox_pxdom_active())
			bt10_singbox_pxdom_clear_degraded();
		return;
	}
	stop_bt10_adguard();
	pxdom = (proxy && bt10_singbox_pxdom_active());
	if (prepare_config_full(hosts, proxy, wan_stamp, 192, ipset_stamp, 128) || proxy!=sb_dns_mode() ||
	    rename(CONFIG ".new", CONFIG) ||
	    f_write_string(BINDINGS, state, 0, 0600) < 0 ||
	    f_write_string(WAN_DNS_STAMP, wan_stamp, 0, 0600) < 0 ||
	    f_write_string(IPSET_STAMP, ipset_stamp, 0, 0600) < 0 ||
	    _eval(argv, NULL, 0, &pid))
		goto error;
	/* Bounded monotonic wait for launcher exec -> AdGuardHome -> 127.0.0.1:53
	 * listening (guarantees newIpsetHandler() completed without async crash). */
	deadline = bt10_mono_ms() + (pxdom ? BT10_AGH_PXDOM_WAIT_MS : BT10_AGH_WAIT_MS);
	for (iter = 0; iter < 2000; ++iter) {
		if (pids("AdGuardHome") && bt10_adguard_dns_listening()) {
			alive = 1;
			break;
		}
		if (pid > 1) {
			pid_t wr;
			do {
				errno = 0;
				wr = waitpid(pid, NULL, WNOHANG);
			} while (wr < 0 && errno == EINTR);
			if (wr == pid || (wr < 0 && errno == ECHILD)) {
				pid = 0;
				if (pids("AdGuardHome") && bt10_adguard_dns_listening()) {
					alive = 1;
					break;
				}
				fail_reason = "child exited before listening on 127.0.0.1:53";
				goto error;
			}
		}
		if (bt10_mono_ms() >= deadline)
			break;
		bt10_sleep_ms(20);
	}
	if (!alive && pids("AdGuardHome") && bt10_adguard_dns_listening())
		alive = 1;
	if (!alive) {
		fail_reason = "timeout waiting for 127.0.0.1:53";
		if (pid > 1) {
			pid_t wr;
			do {
				errno = 0;
				wr = waitpid(pid, NULL, WNOHANG);
			} while (wr < 0 && errno == EINTR);
			if (wr == pid || (wr < 0 && errno == ECHILD)) {
				pid = 0;
				fail_reason = "child exited before listening on 127.0.0.1:53";
			} else if (wr == 0) {
				uint64_t grace_deadline;
				kill(pid, SIGTERM);
				grace_deadline = bt10_mono_ms() + 100ULL;
				for (iter = 0; iter < 50; ++iter) {
					bt10_sleep_ms(10);
					do {
						errno = 0;
						wr = waitpid(pid, NULL, WNOHANG);
					} while (wr < 0 && errno == EINTR);
					if (wr == pid || (wr < 0 && errno == ECHILD)) {
						pid = 0;
						break;
					}
					if (bt10_mono_ms() >= grace_deadline)
						break;
				}
				if (pid > 1) {
					kill(pid, SIGKILL);
					for (iter = 0; iter < 5; ++iter) {
						do {
							errno = 0;
							wr = waitpid(pid, NULL, WNOHANG);
						} while (wr < 0 && errno == EINTR);
						if (wr == pid || (wr < 0 && errno == ECHILD)) {
							pid = 0;
							break;
						}
						bt10_sleep_ms(10);
					}
				}
			}
		}
		goto error;
	}
	free(state);
	unlink(WAIT_COUNT);
	if (proxy && pxdom && bt10_singbox_pxdom_active())
		bt10_singbox_pxdom_clear_degraded();
	return;
error:
	unlink(CONFIG ".new");
	free(state);
	stop_bt10_adguard();
	bt10_singbox_fallback_tproxy_if_pxdom();
	syslog(LOG_ERR, "AdGuard Home failed to start (%s). DNS remains local.", fail_reason);
}

static int bt10_dns_rc_busy(void)
{
	const char *svc = nvram_safe_get("rc_service");

	return svc && *svc &&
	       (strstr(svc, "singbox") != NULL ||
	        strstr(svc, "sbcore") != NULL ||
	        strstr(svc, "adguardhome") != NULL ||
	        strstr(svc, "dnsmasq") != NULL);
}

/* The watchdog also notices IPv6 prefix or guest network changes.
 * Never mutate iptables/ipset/SB_STATE from watchdog; delegate to PID 1. */
void check_bt10_adguard(void)
{
	char *hosts;
	if (!bt10_adguard_enabled() || f_exists("/tmp/reboot")) return;
	if (bt10_dns_rc_busy()) return;
	int proxy=sb_dns_mode(), live=pids("AdGuardHome");
	int listening=live && bt10_adguard_dns_listening();
	if (live) note_clock_sync();
	if (proxy<0 || (proxy && !bt10_singbox_dns_ready())) {
		unlink(WAIT_COUNT);
		if (live || bt10_singbox_pxdom_active())
			notify_rc("start_adguardhome"); /* Recheck & fallback in PID 1. */
		return;
	}
	if (!listening) {
		if (live) {
			char wbuf[16];
			int count = 0;
			if (f_read_string(WAIT_COUNT, wbuf, sizeof(wbuf)) > 0) {
				int v = atoi(wbuf);
				if (v > 0 && v < 100)
					count = v;
			}
			count++;
			if (count <= BT10_AGH_WATCHDOG_GRACE) {
				snprintf(wbuf, sizeof(wbuf), "%d", count);
				(void)f_write_string(WAIT_COUNT, wbuf, 0, 0600);
				return;
			}
		}
		unlink(WAIT_COUNT);
		notify_rc("start_adguardhome");
		return;
	}
	unlink(WAIT_COUNT);
	hosts = malloc(4096);
	if (!hosts)
		return;
	if (listeners(hosts, 4096) == 0 && !current_listeners(hosts, proxy))
		notify_rc("start_adguardhome");
	free(hosts);
}
