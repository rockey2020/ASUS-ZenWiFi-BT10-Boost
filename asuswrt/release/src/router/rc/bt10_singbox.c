/* Independent sing-box client and server for BT10. Only PID 1 may change the process.
 * No proxy credentials or user-controlled strings go into iptables or argv. */
#include "rc.h"
#include "../singbox/config.h"
#include <arpa/inet.h>
#include <dirent.h>
#include <ifaddrs.h>
#include <net/if.h>
#include <sys/stat.h>
#include <sys/wait.h>

#define SB_RULES SB_RUNTIME "/rules"
#define SB_RETRY SB_RUNTIME "/reload"
#define SB_LOCK "bt10_singbox"
#define SB_IN "BT10_SB_IN"
#define SB_ACL "BT10_SB_ACL"
#define SB_TP "BT10_SB_TP"
#define SB_MARK "0x08000000/0x08000000"
#define SB_TABLE "17890"
#define SB_MAX_PREFIX 32
#define SB_FAILED SB_RUNTIME "/failed"

/* Local, volatile record. Changes to the profile use atomic replacement. */
struct sb_instance {
	pid_t pid; /* First field is also read by httpd. */
	ino_t revision;
	int mode, port, v6, routes, count, geo_version;
	char feeds[13];
	char prefix[SB_MAX_PREFIX][INET6_ADDRSTRLEN + 8];
	struct in_addr ip, mask;
	struct sb_bypass bypass;
};

static int sb_read(struct sb_instance *s)
{
	return f_read(SB_STATE, s, sizeof(*s)) == sizeof(*s) && s->pid > 1;
}

static int sb_lan(struct in_addr *address, struct in_addr *netmask)
{
	unsigned ip, mask;
	if (!bt10_adguard_enabled() || !nvram_match("lan_ifname", "br0") ||
	    inet_pton(AF_INET, nvram_safe_get("lan_ipaddr"), address) != 1 ||
	    inet_pton(AF_INET, nvram_safe_get("lan_netmask"), netmask) != 1)
		return 0;
	ip = ntohl(address->s_addr);
	mask = ntohl(netmask->s_addr);
	return mask && !(~mask & (~mask + 1)) && (ip & ~mask) &&
	       (ip & ~mask) != ~mask && (ip >> 24) && (ip >> 24) != 127 && (ip >> 24) < 224;
}

static int sb_on_bridge(const struct ifaddrs *it, struct in_addr ip, struct in_addr mask)
{
	return it->ifa_addr && it->ifa_netmask && (it->ifa_flags & IFF_UP) &&
	       it->ifa_addr->sa_family == AF_INET && !strcmp(it->ifa_name, "br0") &&
	       ((struct sockaddr_in *)it->ifa_addr)->sin_addr.s_addr == ip.s_addr &&
	       ((struct sockaddr_in *)it->ifa_netmask)->sin_addr.s_addr == mask.s_addr;
}

/* Require the configured address and netmask to belong to the live bridge.
 * Rebuild the IPv6 bypass list if a delegated prefix changes. */
static int sb_addresses(struct sb_instance *s)
{
	struct ifaddrs *list, *it;
	int lan = 0;

	if (getifaddrs(&list))
		return 0;
	s->v6 = (s->mode & SB_TRANSPARENT) && ipv6_enabled();
	for (it = list; it; it = it->ifa_next) {
		struct in6_addr *a, *m;
		char ip[INET6_ADDRSTRLEN];
		int bits = 0, i;
		if (!it->ifa_addr || !it->ifa_netmask || !(it->ifa_flags & IFF_UP))
			continue;
		if (sb_on_bridge(it, s->ip, s->mask))
			lan = 1;
		if (!s->v6 || it->ifa_addr->sa_family != AF_INET6)
			continue;
		a = &((struct sockaddr_in6 *)it->ifa_addr)->sin6_addr;
		m = &((struct sockaddr_in6 *)it->ifa_netmask)->sin6_addr;
		if ((a->s6_addr[0] & 0xe0) != 0x20)
			continue;
		for (i = 0; i < 16; i++)
			bits += __builtin_popcount(m->s6_addr[i]);
		if (s->count >= SB_MAX_PREFIX || bits < 1 || bits > 128 || !inet_ntop(AF_INET6, a, ip, sizeof(ip))) {
			lan = 0;
			break;
		}
		snprintf(s->prefix[s->count], sizeof(s->prefix[0]), "%s/%d", ip, bits);
		s->count++;
	}
	freeifaddrs(list);
	return lan;
}

static int sb_wanted(struct sb_instance *s)
{
	struct stat st;
	int enabled;

	if (stat(SB_PROFILE, &st) || !S_ISREG(st.st_mode) ||
	    sb_settings(&enabled, &s->mode, &s->port, &s->revision, &s->geo_version, s->feeds, &s->bypass) || !enabled ||
	    !sb_lan(&s->ip, &s->mask))
		return 0;
	if (!s->revision) s->revision = st.st_ino; /* Legacy single-node profile. */
	return sb_addresses(s);
}

static int sb_same(const struct sb_instance *a, const struct sb_instance *b)
{
	return !memcmp(&a->bypass, &b->bypass, sizeof(a->bypass)) &&
	       !memcmp(a->feeds, b->feeds, sizeof(a->feeds)) && a->geo_version == b->geo_version &&
	       a->v6 == b->v6 && a->count == b->count && !memcmp(a->prefix, b->prefix, sizeof(a->prefix)) &&
	       a->revision == b->revision && a->mode == b->mode && a->port == b->port &&
	       a->ip.s_addr == b->ip.s_addr && a->mask.s_addr == b->mask.s_addr;
}

/* Use the Ethernet source on br0, independent of DHCP or temporary IPv6
 * addresses. Only format six validated bytes, never profile text. */
static void sb_devices(FILE *fp, const struct sb_instance *s, const char *chain, const char *action)
{
	for (int i = 0; i < s->bypass.count; ++i) {
		const unsigned char *mac = s->bypass.mac[i];
		fprintf(fp, "-A %s -m mac --mac-source %02X:%02X:%02X:%02X:%02X:%02X -j %s\n",
		        chain, mac[0], mac[1], mac[2], mac[3], mac[4], mac[5], action);
	}
}

/* Source must arrive on the primary bridge. Skip local addresses (including
 * global IPv6 prefixes), specials, DNS/DoT/DoQ, DHCP(v6) and IPsec control. */
static void sb_intercept(FILE *fp, const struct sb_instance *s, int v6, const char *ip, const char *mask)
{
	static const char *const bypass[] = {
		"0.0.0.0/8", "10.0.0.0/8", "100.64.0.0/10", "127.0.0.0/8",
		"169.254.0.0/16", "172.16.0.0/12", "192.0.0.0/24", "192.0.2.0/24",
		"192.88.99.0/24", "192.168.0.0/16", "198.18.0.0/15",
		"198.51.100.0/24", "203.0.113.0/24", "224.0.0.0/4", "240.0.0.0/4", NULL
	};
	int i;

	if (v6) {
		fprintf(fp, "-A " SB_TP " ! -d 2000::/3 -j RETURN\n");
		fprintf(fp, "-A " SB_TP " -d 2001:db8::/32 -j RETURN\n");
		fprintf(fp, "-A " SB_TP " -d 2001::/23 -j RETURN\n");
		fprintf(fp, "-A " SB_TP " -d 2002::/16 -j RETURN\n");
		fprintf(fp, "-A " SB_TP " -s fe80::/10 -j RETURN\n");
		for (i = 0; i < s->count; i++)
			fprintf(fp, "-A " SB_TP " -d %s -j RETURN\n", s->prefix[i]);
	} else {
		fprintf(fp, "-A " SB_TP " ! -s %s/%s -j RETURN\n", ip, mask);
		fprintf(fp, "-A " SB_TP " -d %s/%s -j RETURN\n", ip, mask);
		fprintf(fp, "-A " SB_TP " -m addrtype --dst-type LOCAL -j RETURN\n");
		for (i = 0; bypass[i]; ++i)
			fprintf(fp, "-A " SB_TP " -d %s -j RETURN\n", bypass[i]);
	}
	fprintf(fp, "-A " SB_TP " -p tcp -m multiport --dports 53,853 -j RETURN\n");
	fprintf(fp, "-A " SB_TP " -p udp -m multiport --dports 53,67,68,500,546,547,853,4500 -j RETURN\n");
	sb_devices(fp, s, SB_TP, "RETURN");
	fprintf(fp, "-A " SB_TP " -p tcp -j TPROXY --on-port %d --tproxy-mark " SB_MARK "\n", SB_TRANSPARENT_PORT);
	fprintf(fp, "-A " SB_TP " -p udp -j TPROXY --on-port %d --tproxy-mark " SB_MARK "\n", SB_TRANSPARENT_PORT);
}

/* TPROXY retains the original destination. Never accept direct connections
 * to the transparent listener, even from a host on the main LAN. */
static void sb_input(FILE *fp, const struct sb_instance *s, int v6, const char *ip, const char *mask)
{
	const char *proto[] = { "tcp", "udp", NULL };
	int i;

	if (!v6 && (s->mode & SB_MIXED)) {
		/* Scan the device list only for connections to the mixed listener.
		 * Excluded clients must not be able to opt back in over HTTP/SOCKS. */
		if (s->bypass.count) {
			sb_devices(fp, s, SB_ACL, "DROP");
			fprintf(fp, "-A " SB_ACL " -j ACCEPT\n");
		}
		for (i = 0; proto[i]; ++i) {
			fprintf(fp, "-A " SB_IN " -i br0 -s %s/%s -d %s -p %s --dport %d -j %s\n",
			        ip, mask, ip, proto[i], s->port, s->bypass.count ? SB_ACL : "ACCEPT");
			fprintf(fp, "-A " SB_IN " -d %s -p %s --dport %d -j DROP\n", ip, proto[i], s->port);
		}
	}
	if (s->mode & SB_TRANSPARENT) {
		/* Always check access to the local mixed port before accepting marks. */
		fprintf(fp, "-A " SB_IN " -i br0 -m mark --mark " SB_MARK " -j ACCEPT\n");
		for (i = 0; proto[i]; ++i)
			fprintf(fp, "-A " SB_IN " -p %s --dport %d -j DROP\n", proto[i], SB_TRANSPARENT_PORT);
	}
}

/* --noflush only replaces the declared private chain. Append to mangle so
 * existing ASUS QoS and multi-WAN marks are preserved. */
static int sb_apply(const struct sb_instance *s, int v6, int mangle)
{
	char ip[INET_ADDRSTRLEN], mask[INET_ADDRSTRLEN];
	char *cmd = v6 ? "ip6tables" : "iptables";
	FILE *fp;
	int ret;

	if ((v6 || mangle) && !(s->mode & SB_TRANSPARENT))
		return 0;
	if (v6 && mangle && !s->v6)
		return 0;
	if (s->bypass.count < 0 || s->bypass.count > SB_BYPASS_MAX ||
	    s->count < 0 || s->count > SB_MAX_PREFIX ||
	    !inet_ntop(AF_INET, &s->ip, ip, sizeof(ip)) ||
	    !inet_ntop(AF_INET, &s->mask, mask, sizeof(mask)) ||
	    !(fp = fopen(SB_RULES, "w")))
		return -1;
	if (mangle) {
		fprintf(fp, "*mangle\n:" SB_TP " - [0:0]\n");
		sb_intercept(fp, s, v6, ip, mask);
		if (eval(cmd, "-t", "mangle", "-C", "PREROUTING", "-i", "br0", "-j", SB_TP))
			fprintf(fp, "-A PREROUTING -i br0 -j " SB_TP "\n");
	} else {
		fprintf(fp, "*filter\n:" SB_IN " - [0:0]\n");
		if (!v6 && (s->mode & SB_MIXED) && s->bypass.count)
			fprintf(fp, ":" SB_ACL " - [0:0]\n");
		sb_input(fp, s, v6, ip, mask);
		if (eval(cmd, "-C", "INPUT", "-j", SB_IN))
			fprintf(fp, "-I INPUT -j " SB_IN "\n");
	}
	fprintf(fp, "COMMIT\n");
	ret = ferror(fp);
	if (fclose(fp) || ret)
		ret = -1;
	else
		ret = eval(v6 ? "ip6tables-restore" : "iptables-restore", "--noflush", SB_RULES);
	unlink(SB_RULES);
	return ret;
}

/* Use a single otherwise unused bit, outside the ASUS 0xf7000000 multi-WAN
 * mask and traditional QoS fields. No OUTPUT rule, so neither local traffic nor the
 * proxy's own upstream can loop into the transparent listener. */
static int sb_route(int v6, char *action)
{
	return eval("ip", v6 ? "-6" : "-4", "route", action, "local", "default",
	            "dev", "lo", "table", SB_TABLE, "proto", "99");
}

static int sb_rule(int v6, char *action)
{
	return eval("ip", v6 ? "-6" : "-4", "rule", action, "pref", "60",
	            "iif", "br0", "fwmark", SB_MARK, "table", SB_TABLE);
}

static int sb_enable(struct sb_instance *s)
{
	int v6;
	if (!(s->mode & SB_TRANSPARENT))
		return 0;
	modprobe("xt_TPROXY");
	for (v6 = 0; v6 <= s->v6; v6++) {
		if (sb_route(v6, "add"))
			return -1;
		if (sb_rule(v6, "add")) {
			sb_route(v6, "del");
			return -1;
		}
		s->routes |= 1 << v6;
		if (sb_apply(s, v6, 1))
			return -1;
	}
	return 0;
}

static void sb_clear(const struct sb_instance *s)
{
	int v6;
	for (v6 = 0; v6 <= !!(s->mode & SB_TRANSPARENT); v6++) {
		char *cmd = v6 ? "ip6tables" : "iptables";
		if (s->routes & (1 << v6)) {
			eval(cmd, "-t", "mangle", "-D", "PREROUTING", "-i", "br0", "-j", SB_TP);
			eval(cmd, "-t", "mangle", "-F", SB_TP);
			eval(cmd, "-t", "mangle", "-X", SB_TP);
			sb_rule(v6, "del");
			sb_route(v6, "del");
		}
		eval(cmd, "-D", "INPUT", "-j", SB_IN);
		eval(cmd, "-F", SB_IN);
		eval(cmd, "-X", SB_IN);
		if (!v6 && (s->mode & SB_MIXED) && s->bypass.count) {
			eval(cmd, "-F", SB_ACL);
			eval(cmd, "-X", SB_ACL);
		}
	}
}

/* add_multi_routes can flush the policy database after start_firewall.
 * Read only our own selectors. Never flush or replace other policy tables. */
static int sb_policy(int v6)
{
	char line[512], *mark;
	unsigned pref, value, mask;
	int found = 0;
	FILE *fp = popen(v6 ? "/usr/sbin/ip -6 rule show" : "/usr/sbin/ip -4 rule show", "r");

	if (!fp)
		return 0;
	while (fgets(line, sizeof(line), fp)) {
		if (sscanf(line, "%u:", &pref) == 1 && pref == 60 &&
		    (mark = strstr(line, "fwmark ")) &&
		    sscanf(mark, "fwmark %x/%x", &value, &mask) == 2 &&
		    value == 0x08000000 && mask == value && strstr(line, "iif br0 ") &&
		    strstr(line, "lookup " SB_TABLE))
			found = 1;
	}
	pclose(fp);
	return found;
}

static int sb_healthy(const struct sb_instance *s)
{
	char line[256];
	int v6, found;
	FILE *fp;

	/* A firewall refresh can leave the jump intact but empty its target.
	 * Check both paths to the MAC list as well as its final verdict. */
	if ((s->mode & SB_MIXED) && s->bypass.count) {
		char ip[INET_ADDRSTRLEN], mask[INET_ADDRSTRLEN], lan[2*INET_ADDRSTRLEN], port[6];
		if (!inet_ntop(AF_INET,&s->ip,ip,sizeof(ip)) || !inet_ntop(AF_INET,&s->mask,mask,sizeof(mask)))
			return 0;
		snprintf(lan,sizeof(lan),"%s/%s",ip,mask);
		snprintf(port,sizeof(port),"%u",(unsigned short)s->port);
		if (eval("iptables","-C","INPUT","-j",SB_IN) || eval("iptables","-C",SB_ACL,"-j","ACCEPT"))
			return 0;
		for (int udp=0; udp<2; ++udp)
			if (eval("iptables","-C",SB_IN,"-i","br0","-s",lan,"-d",ip,"-p",udp ? "udp" : "tcp",
			         "--dport",port,"-j",SB_ACL))
				return 0;
	}
	if (!(s->mode & SB_TRANSPARENT))
		return 1;
	for (v6 = 0; v6 <= s->v6; v6++) {
		if (!sb_policy(v6) ||
		    eval(v6 ? "ip6tables" : "iptables", "-t", "mangle", "-C", SB_TP,
		         "-p", "tcp", "-m", "multiport", "--dports", "53,853", "-j", "RETURN") ||
		    eval(v6 ? "ip6tables" : "iptables", "-t", "mangle", "-C", "PREROUTING",
		         "-i", "br0", "-j", SB_TP))
			return 0;
		fp = popen(v6 ? "/usr/sbin/ip -6 route show table " SB_TABLE :
		                "/usr/sbin/ip -4 route show table " SB_TABLE, "r");
		if (!fp)
			return 0;
		found = 0;
		while (fgets(line, sizeof(line), fp))
			if (strstr(line, "local default dev lo"))
				found = 1;
		pclose(fp);
		if (!found)
			return 0;
	}
	return 1;
}

static void srv_reapply(void);
static void sb_terminate(pid_t pid, const char *config);

void bt10_singbox_reapply(const char *path)
{
	struct sb_instance s;
	int v4 = !strcmp(path, "/tmp/filter_rules") || !strcmp(path, "/tmp/filter.default");
	int v6 = !strcmp(path, "/tmp/filter_rules_ipv6") || !strcmp(path, "/tmp/filter_ipv6.default");
	int all = !strcmp(path, "firewall");
	int routes = !strcmp(path, "routes");
	int lock;

	if (all || v4 || routes)
		srv_reapply();
	if ((!all && !v4 && !v6 && !routes) || (lock = file_lock(SB_LOCK)) < 0)
		return;
	if (!sb_read(&s) || !sb_process(s.pid, SB_CONFIG))
		goto done;
	if (routes) {
		if ((s.routes & 1) && !sb_policy(0) && sb_rule(0, "add"))
			f_write_string(SB_RETRY, "1", 0, 0600);
		goto done;
	}
	if (all ? (sb_apply(&s, 0, 0) || sb_apply(&s, 1, 0) ||
	            sb_apply(&s, 0, 1) || sb_apply(&s, 1, 1)) : sb_apply(&s, v6, 0)) {
		/* A filter reload may already have removed the mixed port ACL. */
		if (s.bypass.count && (s.mode & SB_MIXED))
			sb_terminate(s.pid, SB_CONFIG);
		f_write_string(SB_RETRY, "1", 0, 0600);
	}
done:
	file_unlock(lock);
}

/* Check the listening socket inode belongs to this process. A port collision
 * with an ASUS service must never redirect traffic into that other listener. */
static int sb_has_socket(pid_t pid, unsigned long inode)
{
	char dir[48], path[80];
	struct dirent *e;
	struct stat st;
	DIR *dp;
	int found = 0;

	snprintf(dir, sizeof(dir), "/proc/%d/fd", (int)pid);
	if (!(dp = opendir(dir)))
		return 0;
	while ((e = readdir(dp)) != NULL) {
		if (e->d_name[0] < '0' || e->d_name[0] > '9')
			continue;
		snprintf(path, sizeof(path), "%s/%.20s", dir, e->d_name);
		if (!stat(path, &st) && S_ISSOCK(st.st_mode) && st.st_ino == inode) {
			found = 1;
			break;
		}
	}
	closedir(dp);
	return found;
}

static int sb_socket(pid_t pid, const char *table, const char *address, unsigned port, unsigned state)
{
	char line[512], addr[33];
	unsigned p, status;
	unsigned long inode;
	int found = 0;
	FILE *fp = fopen(table, "r");

	if (!fp)
		return 0;
	while (fgets(line, sizeof(line), fp)) {
		if (sscanf(line, "%*u: %32[0-9a-fA-F]:%x %*s %x %*s %*s %*s %*s %*s %lu",
		           addr, &p, &status, &inode) == 4 && status == state && p == port &&
		    !strcmp(addr, address) && sb_has_socket(pid, inode)) {
			found = 1;
			break;
		}
	}
	fclose(fp);
	return found;
}

static int sb_ready(const struct sb_instance *s)
{
	char addr[9];
	const char *any6 = "00000000000000000000000000000000";

	snprintf(addr, sizeof(addr), "%08X", s->ip.s_addr);
	if (!sb_process(s->pid, SB_CONFIG) || ((s->mode & SB_MIXED) &&
	    !sb_socket(s->pid, "/proc/net/tcp", addr, s->port, 10)))
		return 0;
	for (int i=0; i<SB_DOH_COUNT; ++i)
		if (!sb_socket(s->pid,"/proc/net/tcp","0100007F",SB_DOH_PORT+i,10))
			return 0;
	if (!(s->mode & SB_TRANSPARENT))
		return 1;
	return sb_socket(s->pid, "/proc/net/tcp6", any6, SB_TRANSPARENT_PORT, 10) &&
	       sb_socket(s->pid, "/proc/net/udp6", any6, SB_TRANSPARENT_PORT, 7);
}

int bt10_singbox_dns_ready(void)
{
	struct sb_instance s;
	return sb_read(&s) && sb_ready(&s);
}

static void sb_terminate(pid_t pid, const char *config)
{
	int i;
	if (!sb_process(pid, config))
		return;
	kill(pid, SIGTERM);
	for (i = 0; i < 20 && sb_process(pid, config); ++i)
		usleep(50000);
	if (sb_process(pid, config))
		kill(pid, SIGKILL);
}

#include "bt10_server.h"

static void sb_stop(void)
{
	struct sb_instance s;
	if (sb_read(&s)) {
		unlink(SB_STATE);
		sb_terminate(s.pid, SB_CONFIG);
		sb_clear(&s);
	}
	unlink(SB_RETRY);
	unlink(SB_FAILED);
	unlink(SB_CONFIG);
}

void stop_bt10_singbox(void)
{
	int lock = file_lock(SB_LOCK);
	if (lock >= 0) {
		sb_stop();
		file_unlock(lock);
	}
}

void start_bt10_singbox(void)
{
#ifdef SB_MANAGED_CORE
	if (bt10_adguard_enabled() && access(SB_BINARY,X_OK)) {
		sb_core_schedule(nvram_match("ntp_ready","1"));
		start_bt10_adguard();
		return;
	}
#endif
	char *argv[] = { SB_BINARY, "run", "-c", SB_CONFIG, NULL };
	char ip[INET_ADDRSTRLEN];
	struct sb_instance s = {0}, old;
	int i, lock = file_lock(SB_LOCK);

	if (lock < 0)
		return;
	if (!sb_wanted(&s)) {
		sb_stop();
		goto done;
	}
	if (sb_read(&old) && sb_same(&old, &s) && sb_ready(&old) && !f_exists(SB_RETRY))
		goto done;
	stop_bt10_adguard();
	sb_stop();
	if (!inet_ntop(AF_INET, &s.ip, ip, sizeof(ip)) || sb_render(ip) ||
	    sb_apply(&s, 0, 0) || sb_apply(&s, 1, 0) || _eval(argv, NULL, 0, &s.pid))
		goto error;
	/* Cold boots can contend with ASUS services for several seconds. */
	for (i = 0; i < 100 && !sb_ready(&s); ++i) {
		if (waitpid(s.pid, NULL, WNOHANG) == s.pid || kill(s.pid, 0))
			break;
		usleep(50000);
	}
	if (!sb_ready(&s) || sb_enable(&s) ||
	    f_write(SB_STATE ".next", &s, sizeof(s), FW_SILENT, 0600) != sizeof(s) ||
	    rename(SB_STATE ".next", SB_STATE))
		goto error;
	goto done;

error:
	sb_terminate(s.pid, SB_CONFIG);
	sb_clear(&s);
	unlink(SB_STATE ".next");
	unlink(SB_CONFIG);
	f_write_string(SB_FAILED, "1", 0, 0600);
	syslog(LOG_ERR, "BT10: sing-box start failed, proxy rules removed");
done:
	file_unlock(lock);
	start_bt10_adguard();
}

#ifdef SB_MANAGED_CORE
#include "bt10_core.h"
#endif

void check_bt10_singbox(void)
{
	static long retry_after, next_probe;
	struct sb_instance want = {0}, live;
	long now = uptime();
	int running;

	if (f_exists("/tmp/reboot"))
		return;
#ifdef SB_MANAGED_CORE
	if (bt10_adguard_enabled()) {
		if (f_exists(CORE_REQUEST) && core_busy()) {
			notify_rc("start_sbcore");
			return;
		}
		/* Version checks are independent of proxy and server activity. */
		sb_core_schedule(nvram_match("ntp_ready","1"));
		if (access(SB_BINARY,X_OK)) return;
	}
#endif
	srv_check();
	running = sb_read(&live);
	if (!sb_wanted(&want)) {
		if (running || f_exists(SB_FAILED))
			notify_rc("stop_singbox");
		retry_after = 0;
	} else if (running && sb_same(&want, &live) && sb_ready(&live) && !f_exists(SB_RETRY)) {
		retry_after = 0;
		if (want.geo_version && nvram_match("ntp_ready","1")) sb_geo_schedule(want.feeds[0]!=0);
		if (((live.mode & SB_TRANSPARENT) || live.bypass.count) && now >= next_probe) {
			next_probe = now + 30;
			if (!sb_healthy(&live)) {
				f_write_string(SB_RETRY, "1", 0, 0600);
				notify_rc("restart_singbox");
				retry_after = now + 30;
			}
		}
	} else if (now >= retry_after) {
		retry_after = now + 30;
		notify_rc("restart_singbox");
	}
}
