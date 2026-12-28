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
#include <sys/stat.h>
#include <errno.h>
#ifdef __linux__
#include <sched.h>
#endif
#include <sys/resource.h>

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
	char names[BT10_DNS_IF_MAX][IFNAMSIZ];
	int n, i, count = bt10_dns_interfaces(names);

	if (getifaddrs(&list) < 0)
		return -1;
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
			return -1;
		}
		used += n;
	}
	freeifaddrs(list);
	strcpy(out + used, "]");
	return 0;
}

static int current_listeners(const char *hosts, int proxy)
{
	char old[4098];
	return f_read_string(BINDINGS, old, sizeof(old)) > 1 &&
	       old[0] == (proxy ? 'P' : 'D') && !strcmp(old+1,hosts);
}

/* NTP may complete well after DNS starts.  The marker is in the private
 * RAM work directory and only applies to this boot.  Do not gate DNS on it. */
static void note_clock_sync(void)
{
	if (nvram_match("ntp_ready", "1") && access(WORK "/clock-ready", F_OK))
		f_write_string(WORK "/clock-ready", "1", 0, 0600);
}

static int prepare_config(const char *hosts, int proxy)
{
	const char key[] = "  bind_hosts: [127.0.0.1]";
	char buf[4096], *pos, *user, *dns;
	char name[33], hash[61], account[96], old[96];
	struct stat st;
	FILE *fp;
	int len, ok;

	if ((mkdir(WORK, 0700) && errno != EEXIST) || lstat(WORK, &st) ||
	    !S_ISDIR(st.st_mode) || st.st_uid != 0 || (st.st_mode & 0077))
		return -1;
	note_clock_sync();
	if (agh_credentials_read(name, hash))
		return -1;

	len = f_read_string(SHARE "/AdGuardHome.yaml", buf, sizeof(buf));
	if (len <= 0 || len >= (int)sizeof(buf) - 1 ||
	    (proxy && bt10_doh_proxy_config(buf,sizeof(buf))) || !(pos = strstr(buf, key)))
		return -1;
	user = strstr(buf, "\nusers:\n");
	dns = strstr(buf, "\ndns:\n");
	if (!user || !dns || user >= dns || dns >= pos)
		return -1;

	/* Revoke previous browser sessions on rotation, including a password
	 * change that keeps the same username. Keep sessions on LAN changes. */
	snprintf(account, sizeof(account), "%s\n%s\n", name, hash);
	if (f_read_string(WORK "/account", old, sizeof(old)) <= 0 || strcmp(old, account)) {
		if ((unlink(WORK "/data/sessions.db") && errno != ENOENT) ||
		    f_write_string(WORK "/account", account, 0, 0600) < 0)
			return -1;
	}
	const char *opt_cache = strstr(dns, "\n  cache_optimistic:") ? "" : "\n  cache_optimistic: true";
	*user = *pos = 0;
	if (!(fp = fopen(CONFIG ".new", "w")))
		return -1;
	ok = fprintf(fp, "%s\nusers:\n  - name: '%s'\n    password: '%s'%s  bind_hosts: %s%s%s",
	             buf, name, hash, dns, hosts, opt_cache, pos + strlen(key)) > 0;
	if (fclose(fp) || !ok || chmod(CONFIG ".new", 0600))
		return -1;
	return 0;
}

void stop_bt10_adguard(void)
{
	unlink(BINDINGS);
	if (pids("AdGuardHome"))
		killall_tk("AdGuardHome");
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
	    setenv("GOMAXPROCS", "2", 1))
		return 1;
#ifdef __linux__
	{
		cpu_set_t set;
		CPU_ZERO(&set);
		CPU_SET(0, &set);
		CPU_SET(3, &set);
		(void)sched_setaffinity(0, sizeof(set), &set);
	}
#endif
	(void)setpriority(PRIO_PROCESS, 0, -5);
	if (setgid(BT10_AGH_GID) == 0)
		execl("/usr/sbin/AdGuardHome", "AdGuardHome", "-c", CONFIG, "-w", WORK,
		      "--no-check-update", (char *)NULL);
	syslog(LOG_ERR, "AdGuard Home launcher: %s", strerror(errno));
	return 1;
}

void start_bt10_adguard(void)
{
	char *argv[] = { "/sbin/rc", "--bt10-adguard", NULL };
	char state[4097], *hosts=state+1;
	pid_t pid;
	int proxy;

	if (!bt10_adguard_enabled())
		return;
	proxy=sb_dns_mode();
	/* An enabled, starting or broken client must NEVER inherit direct
	 * upstream sockets. Wait for all owned loopback forwards. */
	if (proxy<0 || (proxy && !bt10_singbox_dns_ready())) {
		stop_bt10_adguard();
		return;
	}
	state[0]=proxy ? 'P' : 'D';
	if (listeners(hosts, sizeof(state)-1) < 0)
		goto error;
	if (pids("AdGuardHome") && current_listeners(hosts,proxy))
		return;
	stop_bt10_adguard();
	if (prepare_config(hosts,proxy) || proxy!=sb_dns_mode() ||
	    rename(CONFIG ".new", CONFIG) ||
	    f_write_string(BINDINGS, state, 0, 0600) < 0 ||
	    _eval(argv, NULL, 0, &pid))
		goto error;
	return;
error:
	stop_bt10_adguard();
	syslog(LOG_ERR, "AdGuard Home failed to start. DNS remains local.");
}

/* The watchdog also notices IPv6 prefix or guest network changes. */
void check_bt10_adguard(void)
{
	char hosts[4096];
	if (!bt10_adguard_enabled() || f_exists("/tmp/reboot")) return;
	int proxy=sb_dns_mode(), live=pids("AdGuardHome");
	if (live) note_clock_sync();
	if (proxy<0 || (proxy && !bt10_singbox_dns_ready())) {
		if (live) notify_rc("start_adguardhome"); /* Recheck at dispatch. */
		return;
	}
	if (!live || (listeners(hosts,sizeof(hosts))==0 && !current_listeners(hosts,proxy)))
		notify_rc("start_adguardhome");
}
