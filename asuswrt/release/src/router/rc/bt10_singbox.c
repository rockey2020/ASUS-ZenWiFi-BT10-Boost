/* Independent sing-box client and server for BT10. Only PID 1 may change the process.
 * No proxy credentials or user-controlled strings go into iptables or argv. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include "rc.h"
#include "../singbox/config.h"
#include "../singbox/wan_dns.h"
#include <arpa/inet.h>
#include <dirent.h>
#include <errno.h>
#include <fcntl.h>
#include <ifaddrs.h>
#include <json.h>
#include <net/if.h>
#include <sched.h>
#include <signal.h>
#include <stdint.h>
#include <sys/resource.h>
#include <sys/stat.h>
#include <sys/wait.h>
#include <time.h>
#include <zlib.h>

#define SB_RULES SB_RUNTIME "/rules"
#define SB_RETRY SB_RUNTIME "/reload"
#define SB_LOCK "bt10_singbox"
#define SB_IN "BT10_SB_IN"
#define SB_ACL "BT10_SB_ACL"
#define SB_TP "BT10_SB_TP"
#define SB_QOS "BT10_SB_QOS"
#define SB_OUT "BT10_SB_OUT"
#define SB_MARK "0x00040000/0x00040000"
#define SB_MARK_VAL 0x00040000U
#define SB_RT_MARK "0x00010000/0x00010000"
#define SB_TABLE "17890"
#define SB_MAX_PREFIX 32
#define SB_FAILED SB_RUNTIME "/failed"
#ifndef SB_IPSET_BIN
#define SB_IPSET_BIN "/usr/sbin/ipset"
#endif
#define SB_READY_CACHE_SEC 60
#define SB_SET_D4 "bt10_sb_direct4"
#define SB_SET_D6 "bt10_sb_direct6"
#define SB_SET_P4 "bt10_sb_proxy4"
#define SB_SET_P6 "bt10_sb_proxy6"
#define SB_SET_D4_TMP "bt10_sb_d4_tmp"
#define SB_SET_D6_TMP "bt10_sb_d6_tmp"
#define SB_SET_P4_TMP "bt10_sb_p4_tmp"
#define SB_SET_P6_TMP "bt10_sb_p6_tmp"
#define SB_IPSET_D4 1
#define SB_IPSET_D6 2
#define SB_IPSET_P4 4
#define SB_IPSET_P6 8
#define SB_SRS_MAX_COMPRESSED (12U * 1024U * 1024U)
#define SB_SRS_MAX_EXPANDED   (16U * 1024U * 1024U)
#define SB_SRS_MAX_RULES      4096U
#define SB_SRS_MAX_RANGES     2000000U
#define SB_SRS_MAX_DEPTH      16

/* Local, volatile record. Changes to the profile use atomic replacement. */
struct sb_instance {
	pid_t pid; /* First field is also read by httpd. */
	ino_t revision;
	int mode, port, v6, routes, count, geo_version;
	char feeds[13];
	char prefix[SB_MAX_PREFIX][INET6_ADDRSTRLEN + 8];
	struct in_addr ip, mask;
	struct sb_bypass bypass;
	int ipset_flags;
	char wan_dns[192];
	int qos_applied;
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
	if (!sb_addresses(s))
		return 0;
	s->wan_dns[0] = '\0';
	if (s->geo_version) {
		struct {
			struct bt10_wan_dns_ctx ctx;
			struct bt10_wan_dns_list list;
		} *w = calloc(1, sizeof(*w));
		if (w) {
			int i;
			bt10_wan_dns_add_lan_net_u32(&w->ctx,
			                             ntohl(s->ip.s_addr),
			                             ntohl(s->mask.s_addr));
			for (i = 0; i < s->count; i++)
				bt10_wan_dns_add_local_v6(&w->ctx, s->prefix[i]);
			bt10_wan_dns_parse_file(SB_ROOT "/tmp/resolv.dnsmasq", &w->ctx, &w->list);
			bt10_wan_dns_format(&w->list, s->wan_dns, sizeof(s->wan_dns));
			free(w);
		}
	}
	return 1;
}

static int sb_same(const struct sb_instance *a, const struct sb_instance *b)
{
	return !memcmp(&a->bypass, &b->bypass, sizeof(a->bypass)) &&
	       !memcmp(a->feeds, b->feeds, sizeof(a->feeds)) && a->geo_version == b->geo_version &&
	       a->v6 == b->v6 && a->count == b->count && !memcmp(a->prefix, b->prefix, sizeof(a->prefix)) &&
	       a->revision == b->revision && a->mode == b->mode && a->port == b->port &&
	       a->ip.s_addr == b->ip.s_addr && a->mask.s_addr == b->mask.s_addr &&
	       !strcmp(a->wan_dns, b->wan_dns);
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
 * global IPv6 prefixes), specials, DNS/DoT/DoQ, DHCP(v6) and IPsec control.
 * Never read or write ct->mark (disjoint from tdts_udb.ko); use per-packet
 * skb->mark bit 18 exclusively via TPROXY --tproxy-mark (and never -m socket
 * --transparent for UDP). */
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
		fprintf(fp, "-A " SB_TP " -m addrtype --dst-type BROADCAST,MULTICAST -j RETURN\n");
		for (i = 0; bypass[i]; ++i)
			fprintf(fp, "-A " SB_TP " -d %s -j RETURN\n", bypass[i]);
	}
	fprintf(fp, "-A " SB_TP " -p tcp -m multiport --dports 53,853 -j RETURN\n");
	fprintf(fp, "-A " SB_TP " -p udp -m multiport --dports 53,67,68,500,546,547,853,4500 -j RETURN\n");
	sb_devices(fp, s, SB_TP, "RETURN");
	/* Proxy ipset rules MUST precede direct ipset RETURN for strict precedence. */
	if (v6 ? (s->ipset_flags & SB_IPSET_P6) : (s->ipset_flags & SB_IPSET_P4)) {
		const char *pset = v6 ? SB_SET_P6 : SB_SET_P4;
		fprintf(fp, "-A " SB_TP " -m set --match-set %s dst -p tcp -j TPROXY --on-port %d --tproxy-mark " SB_MARK "\n",
		        pset, SB_TRANSPARENT_PORT);
		fprintf(fp, "-A " SB_TP " -m set --match-set %s dst -p udp -j TPROXY --on-port %d --tproxy-mark " SB_MARK "\n",
		        pset, SB_TRANSPARENT_PORT);
	}
	if (v6 ? (s->ipset_flags & SB_IPSET_D6) : (s->ipset_flags & SB_IPSET_D4)) {
		const char *dset = v6 ? SB_SET_D6 : SB_SET_D4;
		fprintf(fp, "-A " SB_TP " -m set --match-set %s dst -j RETURN\n", dset);
	}
	fprintf(fp, "-A " SB_TP " -p tcp -j TPROXY --on-port %d --tproxy-mark " SB_MARK "\n", SB_TRANSPARENT_PORT);
	fprintf(fp, "-A " SB_TP " -p udp -j TPROXY --on-port %d --tproxy-mark " SB_MARK "\n", SB_TRANSPARENT_PORT);
}

static void sb_emit_out_v4_lan_guard(FILE *fp, const struct sb_instance *s)
{
	uint32_t ip_h = ntohl(s->ip.s_addr);
	uint32_t mask_h = ntohl(s->mask.s_addr);
	char net_str[INET_ADDRSTRLEN];

	if (mask_h && !(~mask_h & (~mask_h + 1U))) {
		struct in_addr net_a = { .s_addr = htonl(ip_h & mask_h) };
		int pfx = __builtin_popcount(mask_h);
		if (pfx >= 1 && pfx <= 32 && inet_ntop(AF_INET, &net_a, net_str, sizeof(net_str))) {
			fprintf(fp, "-A " SB_OUT " -s %s/%d -j RETURN\n", net_str, pfx);
			return;
		}
	}
	if (ip_h && inet_ntop(AF_INET, &s->ip, net_str, sizeof(net_str))) {
		fprintf(fp, "-A " SB_OUT " -s %s/32 -j RETURN\n", net_str);
		return;
	}
	{
		struct in_addr nv_ip, nv_mask;
		if (inet_pton(AF_INET, nvram_safe_get("lan_ipaddr"), &nv_ip) == 1) {
			if (inet_pton(AF_INET, nvram_safe_get("lan_netmask"), &nv_mask) == 1) {
				uint32_t nm = ntohl(nv_mask.s_addr);
				if (nm && !(~nm & (~nm + 1U))) {
					struct in_addr na = { .s_addr = htonl(ntohl(nv_ip.s_addr) & nm) };
					int pfx = __builtin_popcount(nm);
					if (pfx >= 1 && pfx <= 32 && inet_ntop(AF_INET, &na, net_str, sizeof(net_str))) {
						fprintf(fp, "-A " SB_OUT " -s %s/%d -j RETURN\n", net_str, pfx);
						return;
					}
				}
			}
			if (inet_ntop(AF_INET, &nv_ip, net_str, sizeof(net_str)))
				fprintf(fp, "-A " SB_OUT " -s %s/32 -j RETURN\n", net_str);
		}
	}
}

static void sb_emit_out_v6_pfx_fallback(FILE *fp, const char *raw)
{
	char addr_buf[INET6_ADDRSTRLEN], norm[INET6_ADDRSTRLEN];
	struct in6_addr a6;
	const char *slash;
	const char *plen_s;
	char *end = NULL;
	long plen;

	if (!raw || !*raw)
		return;
	slash = strchr(raw, '/');
	if (slash) {
		size_t alen = (size_t)(slash - raw);
		if (alen == 0 || alen >= sizeof(addr_buf))
			return;
		memcpy(addr_buf, raw, alen);
		addr_buf[alen] = '\0';
		plen_s = slash + 1;
	} else {
		if (strlen(raw) >= sizeof(addr_buf))
			return;
		strcpy(addr_buf, raw);
		plen_s = nvram_safe_get("ipv6_prefix_length");
	}
	if (!plen_s || !*plen_s || inet_pton(AF_INET6, addr_buf, &a6) != 1)
		return;
	plen = strtol(plen_s, &end, 10);
	if (!end || *end != '\0' || plen < 1 || plen > 128)
		return;
	if (inet_ntop(AF_INET6, &a6, norm, sizeof(norm)))
		fprintf(fp, "-A " SB_OUT " -s %s/%ld -j RETURN\n", norm, plen);
}

/* WAN egress (sch_fq q->internal 0:7 for native-UDP first hops only, bounded
 * <=600B @ 400pps burst 64) and LAN/Wi-Fi downlink (mangle POSTROUTING -o br0,
 * zero ip_route_me_harder() OUTPUT re-routing, DSCP CS4 -> AC_VI, excluding
 * local/LAN/private sources and DNS/QUIC-443/mDNS/SSDP, bounded <=512B @
 * 250pps burst 64 per dstip) priority chains. */
static void sb_qos_rules(FILE *fp, const struct sb_instance *s, int v6)
{
	const char *suf = v6 ? "6" : "4";
	fprintf(fp, "-A " SB_QOS " -o lo -j RETURN\n");
	fprintf(fp, "-A " SB_QOS " -o br0 -j RETURN\n");
	fprintf(fp, "-A " SB_QOS " -m mark --mark " SB_RT_MARK
	        " -m length --length 0:600 -m hashlimit --hashlimit 400/sec"
	        " --hashlimit-burst 64 --hashlimit-mode srcip --hashlimit-name sb_rt%s"
	        " -j CLASSIFY --set-class 0:7\n", suf);
	fprintf(fp, "-A " SB_OUT " ! -p udp -j RETURN\n");
	if (v6) {
		int i, emitted = 0;
		fprintf(fp, "-A " SB_OUT " -s ::1/128 -j RETURN\n");
		fprintf(fp, "-A " SB_OUT " -s fe80::/10 -j RETURN\n");
		fprintf(fp, "-A " SB_OUT " -s fc00::/7 -j RETURN\n");
		fprintf(fp, "-A " SB_OUT " -s ff00::/8 -j RETURN\n");
		for (i = 0; i < s->count && i < SB_MAX_PREFIX; i++) {
			if (s->prefix[i][0]) {
				fprintf(fp, "-A " SB_OUT " -s %s -j RETURN\n", s->prefix[i]);
				emitted = 1;
			}
		}
		if (!emitted) {
			const char *p = nvram_safe_get("lan6_prefix");
			if (!p || !*p)
				p = nvram_safe_get("ipv6_prefix");
			sb_emit_out_v6_pfx_fallback(fp, p);
		}
	} else {
		sb_emit_out_v4_lan_guard(fp, s);
		fprintf(fp, "-A " SB_OUT " -s 127.0.0.0/8 -j RETURN\n");
		fprintf(fp, "-A " SB_OUT " -s 169.254.0.0/16 -j RETURN\n");
		fprintf(fp, "-A " SB_OUT " -s 10.0.0.0/8 -j RETURN\n");
		fprintf(fp, "-A " SB_OUT " -s 172.16.0.0/12 -j RETURN\n");
		fprintf(fp, "-A " SB_OUT " -s 192.168.0.0/16 -j RETURN\n");
	}
	fprintf(fp, "-A " SB_OUT " -p udp -m multiport --sports 53,443,5353,1900 -j RETURN\n");
	fprintf(fp, "-A " SB_OUT " -p udp -m length --length 0:512 -m hashlimit --hashlimit 250/sec"
	        " --hashlimit-burst 64 --hashlimit-mode dstip --hashlimit-name sb_lan_rt%s"
	        " -j DSCP --set-dscp-class CS4\n", suf);
}

static void sb_clear_qos(int v6)
{
	char *cmd = v6 ? "ip6tables" : "iptables";
	int n = 0;
	while (n++ < 4 && eval(cmd, "-t", "mangle", "-D", "POSTROUTING", "-j", SB_QOS) == 0)
		;
	eval(cmd, "-t", "mangle", "-F", SB_QOS);
	eval(cmd, "-t", "mangle", "-X", SB_QOS);
	n = 0;
	while (n++ < 4 && eval(cmd, "-t", "mangle", "-D", "POSTROUTING", "-o", "br0", "-j", SB_OUT) == 0)
		;
	/* Defensively remove any legacy mangle OUTPUT jump from earlier firmware. */
	n = 0;
	while (n++ < 4 && eval(cmd, "-t", "mangle", "-D", "OUTPUT", "-o", "br0", "-j", SB_OUT) == 0)
		;
	eval(cmd, "-t", "mangle", "-F", SB_OUT);
	eval(cmd, "-t", "mangle", "-X", SB_OUT);
}

static int sb_apply_qos(const struct sb_instance *s, int v6)
{
	char *cmd = v6 ? "ip6tables" : "iptables";
	FILE *fp;
	int ret, n = 0;

	if (!(s->mode & SB_TRANSPARENT))
		return 0;
	if (v6 && !s->v6)
		return 0;
	/* Defensively strip any residual legacy OUTPUT jump before mounting POSTROUTING. */
	while (n++ < 4 && eval(cmd, "-t", "mangle", "-D", "OUTPUT", "-o", "br0", "-j", SB_OUT) == 0)
		;
	if (!(fp = fopen(SB_RULES, "w")))
		return -1;
	fprintf(fp, "*mangle\n:" SB_QOS " - [0:0]\n:" SB_OUT " - [0:0]\n");
	sb_qos_rules(fp, s, v6);
	if (eval(cmd, "-t", "mangle", "-C", "POSTROUTING", "-j", SB_QOS))
		fprintf(fp, "-A POSTROUTING -j " SB_QOS "\n");
	if (eval(cmd, "-t", "mangle", "-C", "POSTROUTING", "-o", "br0", "-j", SB_OUT))
		fprintf(fp, "-A POSTROUTING -o br0 -j " SB_OUT "\n");
	fprintf(fp, "COMMIT\n");
	ret = ferror(fp);
	if (fclose(fp) || ret)
		ret = -1;
	else
		ret = eval(v6 ? "ip6tables-restore" : "iptables-restore", "--noflush", SB_RULES);
	unlink(SB_RULES);
	if (ret)
		sb_clear_qos(v6);
	return ret;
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

/* Heap-streaming sing-box .srs (v1/v2/v3) IP-CIDR parser & atomic ipset loader.
 * Keeps stack frames small (< 1 KiB), zero VLA/alloca, zero /tmp staging files. */
typedef int (*sb_cidr_cb)(void *ctx, int v6, const char *cidr);

struct sb_srs_stream {
	z_stream zs;
	unsigned char in[4096];
	unsigned char out[4096];
	size_t out_pos;
	size_t out_len;
	size_t total_in;
	size_t total_out;
	int fd;
	int z_init;
	int z_done;
	int in_eof;
};

static int sb_srs_fill(struct sb_srs_stream *st)
{
	while (st->out_pos == st->out_len) {
		int zrc;
		size_t produced;

		if (st->z_done)
			return 0;
		if (st->zs.avail_in == 0 && !st->in_eof) {
			ssize_t r;
			do {
				r = read(st->fd, st->in, sizeof(st->in));
			} while (r < 0 && errno == EINTR);
			if (r < 0)
				return -1;
			if (r == 0) {
				st->in_eof = 1;
			} else {
				if ((size_t)r > SB_SRS_MAX_COMPRESSED - st->total_in)
					return -1;
				st->total_in += (size_t)r;
				st->zs.next_in = st->in;
				st->zs.avail_in = (uInt)r;
			}
		}
		st->zs.next_out = st->out;
		st->zs.avail_out = (uInt)sizeof(st->out);
		zrc = inflate(&st->zs, Z_NO_FLUSH);
		produced = sizeof(st->out) - st->zs.avail_out;
		if (produced > SB_SRS_MAX_EXPANDED - st->total_out)
			return -1;
		st->total_out += produced;
		st->out_pos = 0;
		st->out_len = produced;
		if (zrc == Z_STREAM_END) {
			st->z_done = 1;
			return st->out_len > 0 ? 1 : 0;
		}
		if (zrc != Z_OK)
			return -1;
		if (produced == 0 && st->in_eof && st->zs.avail_in == 0)
			return -1;
	}
	return 1;
}

static int sb_srs_read_bytes(struct sb_srs_stream *st, unsigned char *dst, size_t n)
{
	while (n > 0) {
		size_t avail, take;
		int rc;

		if (st->out_pos == st->out_len) {
			rc = sb_srs_fill(st);
			if (rc <= 0)
				return -1;
		}
		avail = st->out_len - st->out_pos;
		take = n < avail ? n : avail;
		memcpy(dst, st->out + st->out_pos, take);
		st->out_pos += take;
		dst += take;
		n -= take;
	}
	return 0;
}

static int sb_srs_finish(struct sb_srs_stream *st)
{
	unsigned char extra;
	ssize_t r;

	if (st->out_pos != st->out_len)
		return -1;
	while (!st->z_done) {
		int rc = sb_srs_fill(st);
		if (rc != 0)
			return -1;
	}
	if (st->zs.avail_in != 0)
		return -1;
	if (!st->in_eof) {
		do {
			r = read(st->fd, &extra, 1);
		} while (r < 0 && errno == EINTR);
		if (r != 0)
			return -1;
	}
	return 0;
}

static int sb_srs_read_u8(struct sb_srs_stream *st, unsigned char *v)
{
	return sb_srs_read_bytes(st, v, 1);
}

static int sb_srs_read_uvarint(struct sb_srs_stream *st, uint64_t *out)
{
	uint64_t x = 0;
	unsigned s = 0;
	int i;

	for (i = 0; i < 10; i++) {
		unsigned char b = 0;
		if (sb_srs_read_u8(st, &b))
			return -1;
		if (b < 0x80U) {
			if (i == 9 && b > 1U)
				return -1;
			*out = x | ((uint64_t)b << s);
			return 0;
		}
		x |= (uint64_t)(b & 0x7fU) << s;
		s += 7U;
	}
	return -1;
}

static int sb_srs_read_be64(struct sb_srs_stream *st, uint64_t *out)
{
	unsigned char b[8];
	uint64_t v = 0;
	int i;

	if (sb_srs_read_bytes(st, b, sizeof(b)))
		return -1;
	for (i = 0; i < 8; i++)
		v = (v << 8) | (uint64_t)b[i];
	*out = v;
	return 0;
}

static int sb_emit_range_v4(const unsigned char from[4], const unsigned char to[4],
                            sb_cidr_cb cb, void *ctx)
{
	uint32_t cur = ((uint32_t)from[0] << 24) | ((uint32_t)from[1] << 16) |
	               ((uint32_t)from[2] << 8) | (uint32_t)from[3];
	uint32_t end = ((uint32_t)to[0] << 24) | ((uint32_t)to[1] << 16) |
	               ((uint32_t)to[2] << 8) | (uint32_t)to[3];
	char cidr[32];

	if (cur > end)
		return -1;
	if (cur == 0U && end == 0xFFFFFFFFU)
		return -1;
	for (;;) {
		unsigned tz = (cur == 0U) ? 32U : (unsigned)__builtin_ctz(cur);
		uint32_t rem = end - cur;
		unsigned k = tz;
		unsigned prefix;
		uint32_t step;

		while (k > 0U) {
			uint32_t span = (k == 32U) ? 0xFFFFFFFFU : ((1U << k) - 1U);
			if (span <= rem)
				break;
			k--;
		}
		prefix = 32U - k;
		if (prefix == 0U)
			return -1;
		snprintf(cidr, sizeof(cidr), "%u.%u.%u.%u/%u",
		         (cur >> 24) & 0xFFU, (cur >> 16) & 0xFFU,
		         (cur >> 8) & 0xFFU, cur & 0xFFU, prefix);
		if (cb(ctx, 0, cidr))
			return -1;
		step = 1U << k;
		if (cur > 0xFFFFFFFFU - step)
			break;
		cur += step;
		if (cur > end)
			break;
	}
	return 0;
}

static uint64_t sb_be64_bytes(const unsigned char b[8])
{
	uint64_t v = 0;
	int i;
	for (i = 0; i < 8; i++)
		v = (v << 8) | (uint64_t)b[i];
	return v;
}

static void sb_store_be64(unsigned char b[8], uint64_t v)
{
	int i;
	for (i = 7; i >= 0; i--) {
		b[i] = (unsigned char)(v & 0xFFU);
		v >>= 8;
	}
}

static unsigned sb_u128_ctz(uint64_t hi, uint64_t lo)
{
	if (lo != 0ULL)
		return (unsigned)__builtin_ctzll(lo);
	if (hi != 0ULL)
		return 64U + (unsigned)__builtin_ctzll(hi);
	return 128U;
}

static int sb_u128_span_le(unsigned k, uint64_t rem_hi, uint64_t rem_lo)
{
	uint64_t s_hi, s_lo;
	if (k == 0U) {
		s_hi = 0ULL; s_lo = 0ULL;
	} else if (k < 64U) {
		s_hi = 0ULL; s_lo = (1ULL << k) - 1ULL;
	} else if (k == 64U) {
		s_hi = 0ULL; s_lo = ~0ULL;
	} else if (k < 128U) {
		s_hi = (1ULL << (k - 64U)) - 1ULL; s_lo = ~0ULL;
	} else {
		s_hi = ~0ULL; s_lo = ~0ULL;
	}
	return (s_hi < rem_hi) || (s_hi == rem_hi && s_lo <= rem_lo);
}

static int sb_u128_add_pow2(uint64_t *hi, uint64_t *lo, unsigned k)
{
	if (k >= 128U)
		return 1;
	if (k < 64U) {
		uint64_t step = 1ULL << k;
		uint64_t old_lo = *lo;
		*lo = old_lo + step;
		if (*lo < old_lo) {
			if (*hi == ~0ULL)
				return 1;
			(*hi)++;
		}
	} else {
		uint64_t step = 1ULL << (k - 64U);
		if (*hi > ~0ULL - step)
			return 1;
		*hi += step;
	}
	return 0;
}

static int sb_emit_range_v6(const unsigned char from[16], const unsigned char to[16],
                            sb_cidr_cb cb, void *ctx)
{
	uint64_t cur_hi = sb_be64_bytes(from);
	uint64_t cur_lo = sb_be64_bytes(from + 8);
	uint64_t end_hi = sb_be64_bytes(to);
	uint64_t end_lo = sb_be64_bytes(to + 8);
	unsigned char raw[16];
	char ip[INET6_ADDRSTRLEN], cidr[INET6_ADDRSTRLEN + 16];

	if (cur_hi > end_hi || (cur_hi == end_hi && cur_lo > end_lo))
		return -1;
	if (cur_hi == 0ULL && cur_lo == 0ULL && end_hi == ~0ULL && end_lo == ~0ULL)
		return -1;
	for (;;) {
		unsigned tz = sb_u128_ctz(cur_hi, cur_lo);
		uint64_t rem_lo = end_lo - cur_lo;
		uint64_t rem_hi = end_hi - cur_hi - (end_lo < cur_lo ? 1ULL : 0ULL);
		unsigned k = tz;
		unsigned prefix;

		while (k > 0U && !sb_u128_span_le(k, rem_hi, rem_lo))
			k--;
		prefix = 128U - k;
		if (prefix == 0U)
			return -1;
		sb_store_be64(raw, cur_hi);
		sb_store_be64(raw + 8, cur_lo);
		if (!inet_ntop(AF_INET6, raw, ip, sizeof(ip)))
			return -1;
		snprintf(cidr, sizeof(cidr), "%s/%u", ip, prefix);
		if (cb(ctx, 1, cidr))
			return -1;
		if (sb_u128_add_pow2(&cur_hi, &cur_lo, k))
			break;
		if (cur_hi > end_hi || (cur_hi == end_hi && cur_lo > end_lo))
			break;
	}
	return 0;
}

static int sb_srs_parse_ipset(struct sb_srs_stream *st, sb_cidr_cb cb, void *ctx)
{
	unsigned char ver = 0;
	uint64_t count = 0, i;

	if (sb_srs_read_u8(st, &ver) || ver != 1U)
		return -1;
	if (sb_srs_read_be64(st, &count) || count > SB_SRS_MAX_RANGES)
		return -1;
	for (i = 0; i < count; i++) {
		uint64_t flen = 0, tlen = 0;
		unsigned char from[16], to[16];

		if (sb_srs_read_uvarint(st, &flen) || (flen != 4ULL && flen != 16ULL))
			return -1;
		if (sb_srs_read_bytes(st, from, (size_t)flen))
			return -1;
		if (sb_srs_read_uvarint(st, &tlen) || tlen != flen)
			return -1;
		if (sb_srs_read_bytes(st, to, (size_t)tlen))
			return -1;
		if (memcmp(from, to, (size_t)flen) > 0)
			return -1;
		if (flen == 4ULL) {
			if (sb_emit_range_v4(from, to, cb, ctx))
				return -1;
		} else {
			if (sb_emit_range_v6(from, to, cb, ctx))
				return -1;
		}
	}
	return 0;
}

/* Returns 0 on pure-IP non-inverted rule, 1 on unsupported/inverted/non-IP
 * rule (fail-safe), or -1 on corrupt/truncated stream / callback failure. */
static int sb_srs_parse_rule(struct sb_srs_stream *st, int depth,
                             sb_cidr_cb cb, void *ctx, int *has_ip)
{
	unsigned char rule_type = 0;

	if (depth > SB_SRS_MAX_DEPTH)
		return -1;
	if (sb_srs_read_u8(st, &rule_type))
		return -1;
	if (rule_type == 0U) {
		int got_ip = 0;
		for (;;) {
			unsigned char item = 0;
			if (sb_srs_read_u8(st, &item))
				return -1;
			if (item == 0x06U) { /* ruleItemIPCIDR */
				if (got_ip)
					return 1;
				if (sb_srs_parse_ipset(st, cb, ctx))
					return -1;
				got_ip = 1;
			} else if (item == 0xFFU) { /* ruleItemFinal */
				unsigned char invert = 0;
				if (sb_srs_read_u8(st, &invert) || invert > 1U)
					return -1;
				if (invert || !got_ip)
					return 1;
				*has_ip = 1;
				return 0;
			} else {
				/* Non-IP item (domain, port, source_ip_cidr, etc.) -> fail-safe. */
				return 1;
			}
		}
	} else if (rule_type == 1U) {
		unsigned char mode = 0, invert = 0;
		uint64_t sub_count = 0, i;

		if (sb_srs_read_u8(st, &mode) || mode > 1U)
			return -1;
		if (sb_srs_read_uvarint(st, &sub_count) || sub_count == 0ULL || sub_count > 64ULL)
			return -1;
		if (mode == 0U && sub_count != 1ULL)
			return 1;
		for (i = 0; i < sub_count; i++) {
			int rc = sb_srs_parse_rule(st, depth + 1, cb, ctx, has_ip);
			if (rc != 0)
				return rc;
		}
		if (sb_srs_read_u8(st, &invert) || invert > 1U)
			return -1;
		return invert ? 1 : 0;
	}
	return -1;
}

/* Stream-parse a sing-box binary .srs file (v1/v2/v3) using heap buffers only.
 * Returns 0 if pure-IP valid, 1 if non-pure-IP/inverted (fail-safe), -1 on error. */
static int sb_srs_stream_file(const char *path, sb_cidr_cb cb, void *ctx)
{
	struct stat sb;
	unsigned char hdr[4];
	struct sb_srs_stream *st = NULL;
	uint64_t rule_count = 0, i;
	int fd = -1, rc = -1, has_ip = 0;
	ssize_t r;

	if (!path || !*path || !cb)
		return -1;
	fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0)
		return -1;
	if (fstat(fd, &sb) || !S_ISREG(sb.st_mode) ||
	    sb.st_size <= 4 || (uint64_t)sb.st_size > SB_SRS_MAX_COMPRESSED)
		goto out;
	do {
		r = read(fd, hdr, sizeof(hdr));
	} while (r < 0 && errno == EINTR);
	if (r != 4 || memcmp(hdr, "SRS", 3) != 0 || hdr[3] < 1U || hdr[3] > 3U)
		goto out;

	st = calloc(1, sizeof(*st));
	if (!st)
		goto out;
	st->fd = fd;
	st->total_in = 4;
	if (inflateInit(&st->zs) != Z_OK)
		goto out;
	st->z_init = 1;

	if (sb_srs_read_uvarint(st, &rule_count) ||
	    rule_count == 0ULL || rule_count > SB_SRS_MAX_RULES)
		goto out;
	for (i = 0; i < rule_count; i++) {
		rc = sb_srs_parse_rule(st, 0, cb, ctx, &has_ip);
		if (rc != 0)
			goto out;
	}
	if (sb_srs_finish(st)) {
		rc = -1;
		goto out;
	}
	rc = has_ip ? 0 : 1;
out:
	if (st) {
		if (st->z_init)
			inflateEnd(&st->zs);
		free(st);
	}
	if (fd >= 0)
		close(fd);
	return rc;
}

static void sb_ipset_destroy_all(void)
{
	static const char *const sets[] = {
		SB_SET_D4, SB_SET_D6, SB_SET_P4, SB_SET_P6,
		SB_SET_D4_TMP, SB_SET_D6_TMP, SB_SET_P4_TMP, SB_SET_P6_TMP,
		NULL
	};
	int i;

	if (access(SB_IPSET_BIN, X_OK) != 0)
		return;
	for (i = 0; sets[i]; i++)
		eval(SB_IPSET_BIN, "destroy", (char *)sets[i]);
}

struct sb_ipset_session {
	pid_t pid;
	FILE *fp;
	int allow_v6;
	int cur_proxy;
	unsigned cnt_d4, cnt_d6, cnt_p4, cnt_p6;
	uint8_t half_d4, half_d6, half_p4, half_p6;
	sigset_t old_mask;
	struct sigaction old_pipe;
	struct sigaction old_chld;
	int sig_saved;
};

static int sb_ipset_commit(struct sb_ipset_session *sess, int commit);

static int sb_ipset_cb(void *vctx, int v6, const char *cidr)
{
	struct sb_ipset_session *sess = (struct sb_ipset_session *)vctx;
	const char *set_name, *sl;
	uint8_t *half_mask;

	if (!cidr || !*cidr)
		return -1;
	sl = strchr(cidr, '/');
	if (sl && strcmp(sl, "/0") == 0)
		return -1;
	if (sess->cur_proxy) {
		set_name = v6 ? SB_SET_P6_TMP : SB_SET_P4_TMP;
		half_mask = v6 ? &sess->half_p6 : &sess->half_p4;
	} else {
		set_name = v6 ? SB_SET_D6_TMP : SB_SET_D4_TMP;
		half_mask = v6 ? &sess->half_d6 : &sess->half_d4;
	}
	if (!v6) {
		if (!strcmp(cidr, "0.0.0.0/1"))
			*half_mask |= 0x01U;
		else if (!strcmp(cidr, "128.0.0.0/1"))
			*half_mask |= 0x02U;
	} else {
		if (!strcmp(cidr, "::/1"))
			*half_mask |= 0x01U;
		else if (!strcmp(cidr, "8000::/1"))
			*half_mask |= 0x02U;
	}
	if ((*half_mask & 0x03U) == 0x03U)
		return -1;
	if (v6 && !sess->allow_v6)
		return 0;
	if (sess->cur_proxy) {
		if (v6) sess->cnt_p6++; else sess->cnt_p4++;
	} else {
		if (v6) sess->cnt_d6++; else sess->cnt_d4++;
	}
	if (fprintf(sess->fp, "add %s %s\n", set_name, cidr) < 0 || ferror(sess->fp))
		return -1;
	return 0;
}

static int sb_ipset_emit_literal(struct sb_ipset_session *sess, const char *raw)
{
	char addr[INET6_ADDRSTRLEN], norm[INET6_ADDRSTRLEN + 16];
	const char *slash;
	int af, v6;
	unsigned maxbits, prefix, byte_len, full_bytes, rem_bits;
	struct in6_addr bin;
	unsigned char *bytes;

	if (!raw || !*raw || strlen(raw) >= sizeof(norm))
		return -1;
	if (strspn(raw, "0123456789abcdefABCDEF:./") != strlen(raw))
		return -1;
	slash = strchr(raw, '/');
	if (slash) {
		size_t alen = (size_t)(slash - raw);
		if (!alen || alen >= sizeof(addr) || !slash[1] ||
		    strspn(slash + 1, "0123456789") != strlen(slash + 1) ||
		    strlen(slash + 1) > 3)
			return -1;
		memcpy(addr, raw, alen);
		addr[alen] = 0;
	} else {
		if (strlen(raw) >= sizeof(addr))
			return -1;
		strcpy(addr, raw);
	}
	v6 = strchr(addr, ':') != NULL;
	af = v6 ? AF_INET6 : AF_INET;
	maxbits = v6 ? 128U : 32U;
	if (inet_pton(af, addr, &bin) != 1)
		return -1;
	prefix = slash ? (unsigned)atoi(slash + 1) : maxbits;
	if (prefix == 0U || prefix > maxbits)
		return -1;
	/* Canonicalize host bits so non-canonical /1 literals cannot evade half_mask. */
	byte_len = v6 ? 16U : 4U;
	full_bytes = prefix / 8U;
	rem_bits = prefix % 8U;
	bytes = (unsigned char *)&bin;
	if (full_bytes < byte_len) {
		if (rem_bits) {
			bytes[full_bytes] &= (unsigned char)(0xFFU << (8U - rem_bits));
			full_bytes++;
		}
		if (full_bytes < byte_len)
			memset(bytes + full_bytes, 0, byte_len - full_bytes);
	}
	if (!inet_ntop(af, &bin, addr, sizeof(addr)))
		return -1;
	snprintf(norm, sizeof(norm), "%s/%u", addr, prefix);
	return sb_ipset_cb(sess, v6, norm);
}

static int sb_ipset_start(struct sb_ipset_session *sess, int allow_v6)
{
	int pfd[2];
	struct sigaction ign, dfl;
	sigset_t chld_mask;
	pid_t pid;

	memset(sess, 0, sizeof(*sess));
	sess->pid = -1;
	sess->allow_v6 = allow_v6;
	if (access(SB_IPSET_BIN, X_OK) != 0)
		return -1;
	memset(&ign, 0, sizeof(ign));
	ign.sa_handler = SIG_IGN;
	sigemptyset(&ign.sa_mask);
	memset(&dfl, 0, sizeof(dfl));
	dfl.sa_handler = SIG_DFL;
	sigemptyset(&dfl.sa_mask);
	sigemptyset(&chld_mask);
	sigaddset(&chld_mask, SIGCHLD);
	if (sigaction(SIGPIPE, &ign, &sess->old_pipe) != 0)
		return -1;
	/* Block SIGCHLD before switching handler to SIG_DFL so PID 1's handle_reap
	 * cannot steal the child before waitpid, while pending SIGCHLD for other
	 * children is safely delivered once old_chld and old_mask are restored. */
	if (sigprocmask(SIG_BLOCK, &chld_mask, &sess->old_mask) != 0) {
		sigaction(SIGPIPE, &sess->old_pipe, NULL);
		return -1;
	}
	if (sigaction(SIGCHLD, &dfl, &sess->old_chld) != 0) {
		sigprocmask(SIG_SETMASK, &sess->old_mask, NULL);
		sigaction(SIGPIPE, &sess->old_pipe, NULL);
		return -1;
	}
	sess->sig_saved = 1;
	if (pipe(pfd) != 0) {
		sb_ipset_commit(sess, 0);
		return -1;
	}
	pid = fork();
	if (pid < 0) {
		close(pfd[0]);
		close(pfd[1]);
		sb_ipset_commit(sess, 0);
		return -1;
	}
	if (pid == 0) {
		static const int reset_sigs[] = {
			SIGPIPE, SIGCHLD, SIGTERM, SIGINT, SIGQUIT, SIGHUP, SIGUSR1, SIGUSR2
		};
		struct sigaction child_dfl;
		sigset_t empty;
		int nullfd, fd;
		size_t si;
		char *argv[] = { "ipset", "restore", "-!", NULL };

		close(pfd[1]);
		if (dup2(pfd[0], STDIN_FILENO) < 0)
			_exit(126);
		if (pfd[0] > STDERR_FILENO)
			close(pfd[0]);
		nullfd = open("/dev/null", O_WRONLY);
		if (nullfd >= 0) {
			dup2(nullfd, STDOUT_FILENO);
			dup2(nullfd, STDERR_FILENO);
			if (nullfd > STDERR_FILENO)
				close(nullfd);
		}
		for (fd = 3; fd < 1024; fd++)
			close(fd);
		memset(&child_dfl, 0, sizeof(child_dfl));
		child_dfl.sa_handler = SIG_DFL;
		sigemptyset(&child_dfl.sa_mask);
		for (si = 0; si < sizeof(reset_sigs) / sizeof(reset_sigs[0]); si++)
			sigaction(reset_sigs[si], &child_dfl, NULL);
		sigemptyset(&empty);
		sigprocmask(SIG_SETMASK, &empty, NULL);
		execv(SB_IPSET_BIN, argv);
		_exit(127);
	}
	close(pfd[0]);
	sess->pid = pid;
	sess->fp = fdopen(pfd[1], "w");
	if (!sess->fp) {
		close(pfd[1]);
		kill(sess->pid, SIGKILL);
		sb_ipset_commit(sess, 0);
		return -1;
	}
	if (fprintf(sess->fp,
	            "create " SB_SET_D4_TMP " hash:net family inet hashsize 4096 maxelem 524288 -exist\n"
	            "flush " SB_SET_D4_TMP "\n"
	            "create " SB_SET_P4_TMP " hash:net family inet hashsize 4096 maxelem 524288 -exist\n"
	            "flush " SB_SET_P4_TMP "\n") < 0 ||
	    (allow_v6 && fprintf(sess->fp,
	            "create " SB_SET_D6_TMP " hash:net family inet6 hashsize 4096 maxelem 524288 -exist\n"
	            "flush " SB_SET_D6_TMP "\n"
	            "create " SB_SET_P6_TMP " hash:net family inet6 hashsize 4096 maxelem 524288 -exist\n"
	            "flush " SB_SET_P6_TMP "\n") < 0) ||
	    ferror(sess->fp)) {
		sb_ipset_commit(sess, 0);
		return -1;
	}
	return 0;
}

static int sb_ipset_commit(struct sb_ipset_session *sess, int commit)
{
	int status = 0, i, ok = 0;

	if (sess->fp) {
		if (commit) {
			if (sess->cnt_d4) {
				fprintf(sess->fp,
				        "create " SB_SET_D4 " hash:net family inet hashsize 4096 maxelem 524288 -exist\n"
				        "swap " SB_SET_D4_TMP " " SB_SET_D4 "\n");
			}
			if (sess->cnt_p4) {
				fprintf(sess->fp,
				        "create " SB_SET_P4 " hash:net family inet hashsize 4096 maxelem 524288 -exist\n"
				        "swap " SB_SET_P4_TMP " " SB_SET_P4 "\n");
			}
			if (sess->allow_v6 && sess->cnt_d6) {
				fprintf(sess->fp,
				        "create " SB_SET_D6 " hash:net family inet6 hashsize 4096 maxelem 524288 -exist\n"
				        "swap " SB_SET_D6_TMP " " SB_SET_D6 "\n");
			}
			if (sess->allow_v6 && sess->cnt_p6) {
				fprintf(sess->fp,
				        "create " SB_SET_P6 " hash:net family inet6 hashsize 4096 maxelem 524288 -exist\n"
				        "swap " SB_SET_P6_TMP " " SB_SET_P6 "\n");
			}
		}
		fprintf(sess->fp,
		        "destroy " SB_SET_D4_TMP "\n"
		        "destroy " SB_SET_P4_TMP "\n");
		if (sess->allow_v6) {
			fprintf(sess->fp,
			        "destroy " SB_SET_D6_TMP "\n"
			        "destroy " SB_SET_P6_TMP "\n");
		}
		if (fflush(sess->fp) == 0 && !ferror(sess->fp))
			ok = 1;
		if (fclose(sess->fp) != 0)
			ok = 0;
		sess->fp = NULL;
	}
	if (sess->pid > 0) {
		pid_t r = 0;
		for (i = 0; i < 1500; i++) {
			do {
				r = waitpid(sess->pid, &status, WNOHANG);
			} while (r < 0 && errno == EINTR);
			if (r != 0)
				break;
			usleep(10000);
		}
		if (r == 0) {
			kill(sess->pid, SIGKILL);
			do {
				r = waitpid(sess->pid, &status, 0);
			} while (r < 0 && errno == EINTR);
			ok = 0;
		} else if (r != sess->pid || !WIFEXITED(status) || WEXITSTATUS(status) != 0) {
			ok = 0;
		}
		sess->pid = -1;
	}
	if (sess->sig_saved) {
		sigaction(SIGPIPE, &sess->old_pipe, NULL);
		sigaction(SIGCHLD, &sess->old_chld, NULL);
		sigprocmask(SIG_SETMASK, &sess->old_mask, NULL);
		sess->sig_saved = 0;
	}
	return (commit && ok) ? 0 : -1;
}

static struct json_object *sb_jget(struct json_object *o, const char *k)
{
	struct json_object *v = NULL;
	if (o && json_object_is_type(o, json_type_object))
		json_object_object_get_ex(o, k, &v);
	return v;
}

static const char *sb_jstr(struct json_object *o, const char *k)
{
	struct json_object *v = sb_jget(o, k);
	return (v && json_object_is_type(v, json_type_string)) ? json_object_get_string(v) : NULL;
}

static int sb_rule_applies_tproxy(struct json_object *rule)
{
	struct json_object *in = sb_jget(rule, "inbound");
	int i, n;

	if (!in)
		return 1;
	if (json_object_is_type(in, json_type_string))
		return !strcmp(json_object_get_string(in), "tproxy");
	if (json_object_is_type(in, json_type_array)) {
		n = (int)json_object_array_length(in);
		if (n == 0)
			return 1;
		for (i = 0; i < n; i++) {
			struct json_object *el = json_object_array_get_idx(in, i);
			if (el && json_object_is_type(el, json_type_string) &&
			    !strcmp(json_object_get_string(el), "tproxy"))
				return 1;
		}
		return 0;
	}
	return 1;
}

/* Strict whitelist check: returns 1 iff rule applies to TPROXY and matches
 * purely by destination IP (exactly one of ip_cidr or rule_set) with no
 * extra constraint keys (port, protocol, domain*, source_*, invert, etc.). */
static int sb_rule_is_pure_ip_tproxy(struct json_object *rule)
{
	const char *outbound;
	int has_cidr = 0, has_rs = 0;

	if (!rule || !json_object_is_type(rule, json_type_object))
		return 0;
	if (!sb_rule_applies_tproxy(rule))
		return 0;
	outbound = sb_jstr(rule, "outbound");
	if (!outbound || !*outbound)
		return 0;
	json_object_object_foreach(rule, k, v) {
		if (!strcmp(k, "outbound") || !strcmp(k, "inbound")) {
			continue;
		} else if (!strcmp(k, "action")) {
			if (!v || !json_object_is_type(v, json_type_string) ||
			    strcmp(json_object_get_string(v), "route") != 0)
				return 0;
		} else if (!strcmp(k, "ip_cidr")) {
			has_cidr = 1;
		} else if (!strcmp(k, "rule_set")) {
			has_rs = 1;
		} else {
			return 0;
		}
	}
	return (has_cidr ^ has_rs) ? 1 : 0;
}

static const char *sb_find_ruleset_path(struct json_object *rsets, const char *tag)
{
	int i, n;

	if (!rsets || !tag || !json_object_is_type(rsets, json_type_array))
		return NULL;
	n = (int)json_object_array_length(rsets);
	for (i = 0; i < n; i++) {
		struct json_object *rs = json_object_array_get_idx(rsets, i);
		const char *t = sb_jstr(rs, "tag");
		const char *type = sb_jstr(rs, "type");
		const char *fmt = sb_jstr(rs, "format");
		const char *path = sb_jstr(rs, "path");
		if (t && !strcmp(t, tag) && type && !strcmp(type, "local") &&
		    fmt && !strcmp(fmt, "binary") && path && *path)
			return path;
	}
	return NULL;
}

static int sb_json_is_port_443(struct json_object *v)
{
	if (!v)
		return 0;
	if (json_object_is_type(v, json_type_int))
		return json_object_get_int(v) == 443;
	if (json_object_is_type(v, json_type_array) && json_object_array_length(v) == 1) {
		struct json_object *el = json_object_array_get_idx(v, 0);
		return el && json_object_is_type(el, json_type_int) &&
		       json_object_get_int(el) == 443;
	}
	return 0;
}

/* Recognizes policy-equivalent non-direct UDP split rules generated by
 * config.c for the shadow "<tag>-udp" outbound:
 *   1) Pure-IP twin: {ip_cidr|rule_set, network:"udp", [port:[443]], outbound:proxy*}
 *   2) Tail fallback: {network:"udp", [port:[443]], outbound:proxy*}
 * Returns 1 if valid, setting *has_ip_sel accordingly. */
static int sb_rule_is_udp_split_tproxy(struct json_object *rule, int *has_ip_sel)
{
	const char *outbound;
	int has_net_udp = 0, has_cidr = 0, has_rs = 0;

	if (!rule || !json_object_is_type(rule, json_type_object))
		return 0;
	if (!sb_rule_applies_tproxy(rule))
		return 0;
	outbound = sb_jstr(rule, "outbound");
	if (!outbound || !*outbound || !strcmp(outbound, "direct"))
		return 0;
	json_object_object_foreach(rule, k, v) {
		if (!strcmp(k, "outbound") || !strcmp(k, "inbound")) {
			continue;
		} else if (!strcmp(k, "action")) {
			if (!v || !json_object_is_type(v, json_type_string) ||
			    strcmp(json_object_get_string(v), "route") != 0)
				return 0;
		} else if (!strcmp(k, "network")) {
			if (!v || !json_object_is_type(v, json_type_string) ||
			    strcmp(json_object_get_string(v), "udp") != 0)
				return 0;
			has_net_udp = 1;
		} else if (!strcmp(k, "port")) {
			if (!sb_json_is_port_443(v))
				return 0;
		} else if (!strcmp(k, "ip_cidr")) {
			has_cidr = 1;
		} else if (!strcmp(k, "rule_set")) {
			has_rs = 1;
		} else {
			return 0;
		}
	}
	if (!has_net_udp || (has_cidr && has_rs))
		return 0;
	if (has_ip_sel)
		*has_ip_sel = (has_cidr || has_rs);
	return 1;
}

static int sb_has_matching_pure_ip_proxy(struct json_object *rules, struct json_object *split_rule)
{
	struct json_object *want_cidr = sb_jget(split_rule, "ip_cidr");
	struct json_object *want_rs = sb_jget(split_rule, "rule_set");
	const char *want_s = want_cidr ? json_object_to_json_string_ext(want_cidr, JSON_C_TO_STRING_PLAIN)
	                               : (want_rs ? json_object_to_json_string_ext(want_rs, JSON_C_TO_STRING_PLAIN) : NULL);
	int i, n;

	if (!want_s)
		return 0;
	n = (int)json_object_array_length(rules);
	for (i = 0; i < n; i++) {
		struct json_object *r = json_object_array_get_idx(rules, i);
		const char *out;
		struct json_object *cand;
		if (!sb_rule_is_pure_ip_tproxy(r))
			continue;
		out = sb_jstr(r, "outbound");
		if (!out || !strcmp(out, "direct"))
			continue;
		cand = want_cidr ? sb_jget(r, "ip_cidr") : sb_jget(r, "rule_set");
		if (cand && !strcmp(json_object_to_json_string_ext(cand, JSON_C_TO_STRING_PLAIN), want_s))
			return 1;
	}
	return 0;
}

/* Validate whether a rendered sing-box config is eligible for 100% policy-
 * equivalent kernel ipset direct bypass. Returns 1 if eligible, 0 otherwise. */
static int sb_config_allows_bypass(struct json_object *cfg)
{
	struct json_object *route = sb_jget(cfg, "route");
	struct json_object *rsets = sb_jget(route, "rule_set");
	struct json_object *rules = sb_jget(route, "rules");
	int i, n, direct_sources = 0, seen_tail_udp_split = 0;

	/* Global proxy mode has no route.rule_set array: never bypass in kernel. */
	if (!rsets || !json_object_is_type(rsets, json_type_array) ||
	    json_object_array_length(rsets) <= 0 ||
	    !rules || !json_object_is_type(rules, json_type_array))
		return 0;

	n = (int)json_object_array_length(rules);
	for (i = 0; i < n; i++) {
		struct json_object *rule = json_object_array_get_idx(rules, i);
		const char *action, *outbound;
		int is_direct, has_ip_sel = 0;

		if (!rule || !json_object_is_type(rule, json_type_object))
			return 0;
		if (!sb_rule_applies_tproxy(rule))
			continue;
		action = sb_jstr(rule, "action");
		if (action && (!strcmp(action, "resolve") || !strcmp(action, "sniff") ||
		               !strcmp(action, "reject")))
			continue;
		if (action && strcmp(action, "route") != 0)
			return 0;
		outbound = sb_jstr(rule, "outbound");
		if (!outbound || !*outbound)
			return 0;
		is_direct = !strcmp(outbound, "direct");
		if (is_direct && seen_tail_udp_split)
			return 0;
		if (sb_rule_is_pure_ip_tproxy(rule)) {
			if (is_direct)
				direct_sources++;
			continue;
		}
		if (!is_direct && sb_rule_is_udp_split_tproxy(rule, &has_ip_sel)) {
			if (has_ip_sel) {
				if (!sb_has_matching_pure_ip_proxy(rules, rule))
					return 0;
			} else {
				seen_tail_udp_split = 1;
			}
			continue;
		}
		/* Any other non-pure-IP rule (domain, port, protocol, invert, etc.)
		 * targeting a non-direct outbound disables kernel bypass so
		 * user-space sing-box evaluates the exact policy. */
		if (!is_direct)
			return 0;
	}
	return direct_sources > 0;
}

static int sb_stream_rule_item(struct sb_ipset_session *sess, struct json_object *rsets,
                               struct json_object *rule)
{
	struct json_object *cidr = sb_jget(rule, "ip_cidr");
	struct json_object *rs = sb_jget(rule, "rule_set");
	int i, n;

	if (cidr) {
		if (json_object_is_type(cidr, json_type_string))
			return sb_ipset_emit_literal(sess, json_object_get_string(cidr));
		if (json_object_is_type(cidr, json_type_array)) {
			n = (int)json_object_array_length(cidr);
			for (i = 0; i < n; i++) {
				struct json_object *el = json_object_array_get_idx(cidr, i);
				if (!el || !json_object_is_type(el, json_type_string) ||
				    sb_ipset_emit_literal(sess, json_object_get_string(el)))
					return -1;
			}
			return 0;
		}
		return -1;
	}
	if (rs) {
		if (json_object_is_type(rs, json_type_string)) {
			const char *p = sb_find_ruleset_path(rsets, json_object_get_string(rs));
			return p ? sb_srs_stream_file(p, sb_ipset_cb, sess) : -1;
		}
		if (json_object_is_type(rs, json_type_array)) {
			n = (int)json_object_array_length(rs);
			for (i = 0; i < n; i++) {
				struct json_object *el = json_object_array_get_idx(rs, i);
				const char *p;
				int rc;
				if (!el || !json_object_is_type(el, json_type_string))
					return -1;
				p = sb_find_ruleset_path(rsets, json_object_get_string(el));
				if (!p)
					return -1;
				rc = sb_srs_stream_file(p, sb_ipset_cb, sess);
				if (rc != 0)
					return rc;
			}
			return 0;
		}
		return -1;
	}
	return -1;
}

static struct json_object *sb_load_json_file(const char *path)
{
	struct stat st;
	struct json_tokener *tok;
	struct json_object *obj = NULL;
	char *buf;
	ssize_t n, total = 0;
	int fd = open(path, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);

	if (fd < 0)
		return NULL;
	if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_size <= 0 || st.st_size > 262144) {
		close(fd);
		return NULL;
	}
	buf = malloc((size_t)st.st_size + 1);
	if (!buf) {
		close(fd);
		return NULL;
	}
	while (total < st.st_size) {
		n = read(fd, buf + total, (size_t)(st.st_size - total));
		if (n < 0 && errno == EINTR)
			continue;
		if (n <= 0)
			break;
		total += n;
	}
	close(fd);
	if (total != st.st_size || memchr(buf, 0, (size_t)total)) {
		free(buf);
		return NULL;
	}
	buf[total] = 0;
	tok = json_tokener_new_ex(12);
	if (tok) {
		obj = json_tokener_parse_ex(tok, buf, (int)total + 1);
		if (json_tokener_get_error(tok) != json_tokener_success ||
		    !obj || !json_object_is_type(obj, json_type_object)) {
			if (obj)
				json_object_put(obj);
			obj = NULL;
		}
		json_tokener_free(tok);
	}
	free(buf);
	return obj;
}

static void sb_ipset_prepare(struct sb_instance *s)
{
	struct json_object *cfg = NULL, *route, *rsets, *rules;
	struct sb_ipset_session *sess = NULL;
	int i, n, ok = 0;

	s->ipset_flags = 0;
	if (!(s->mode & SB_TRANSPARENT) || access(SB_IPSET_BIN, X_OK) != 0)
		return;
	cfg = sb_load_json_file(SB_CONFIG);
	if (!cfg || !sb_config_allows_bypass(cfg))
		goto done;
	route = sb_jget(cfg, "route");
	rsets = sb_jget(route, "rule_set");
	rules = sb_jget(route, "rules");
	sess = calloc(1, sizeof(*sess));
	if (!sess || sb_ipset_start(sess, s->v6) != 0)
		goto done;

	ok = 1;
	n = (int)json_object_array_length(rules);
	for (i = 0; i < n && ok; i++) {
		struct json_object *rule = json_object_array_get_idx(rules, i);
		const char *outbound;

		if (!sb_rule_is_pure_ip_tproxy(rule))
			continue;
		outbound = sb_jstr(rule, "outbound");
		sess->cur_proxy = (strcmp(outbound, "direct") != 0);
		if (sb_stream_rule_item(sess, rsets, rule) != 0)
			ok = 0;
	}
	if (ok && (sess->cnt_d4 > 0 || (s->v6 && sess->cnt_d6 > 0)) &&
	    sb_ipset_commit(sess, 1) == 0) {
		if (sess->cnt_d4) s->ipset_flags |= SB_IPSET_D4;
		if (s->v6 && sess->cnt_d6) s->ipset_flags |= SB_IPSET_D6;
		if (sess->cnt_p4) s->ipset_flags |= SB_IPSET_P4;
		if (s->v6 && sess->cnt_p6) s->ipset_flags |= SB_IPSET_P6;
	} else {
		sb_ipset_commit(sess, 0);
		sb_ipset_destroy_all();
		s->ipset_flags = 0;
	}
done:
	free(sess);
	if (cfg)
		json_object_put(cfg);
}

static int sb_launch(char *const argv[], pid_t *out_pid)
{
	pid_t pid = fork();

	if (pid < 0)
		return -1;
	if (pid > 0) {
		if (out_pid)
			*out_pid = pid;
		return 0;
	}
	setsid();
	{
		sigset_t empty;
		int sig, fd;
		for (sig = 1; sig < _NSIG; sig++)
			signal(sig, SIG_DFL);
		sigemptyset(&empty);
		sigprocmask(SIG_SETMASK, &empty, NULL);
		if ((fd = open("/dev/null", O_RDWR)) >= 0) {
			dup2(fd, STDIN_FILENO);
			dup2(fd, STDOUT_FILENO);
			dup2(fd, STDERR_FILENO);
			if (fd > STDERR_FILENO)
				close(fd);
		}
		for (fd = 3; fd < 1024; fd++)
			close(fd);
	}
	(void)setpriority(PRIO_PROCESS, 0, 2);
#ifdef __linux__
	{
		/* Pin to CPU1 + CPU3 (0xA), isolating from CPU0 (system/control)
		 * and CPU2 (5GHz heavy core). */
		cpu_set_t mask;
		CPU_ZERO(&mask);
		CPU_SET(1, &mask);
		CPU_SET(3, &mask);
		(void)sched_setaffinity(0, sizeof(mask), &mask);
	}
#endif
	{
		struct rlimit rl = { 4096, 4096 };
		(void)setrlimit(RLIMIT_NOFILE, &rl);
	}
	setenv("GOMAXPROCS", "2", 1);
	setenv("GOGC", "100", 1);
	setenv("GOMEMLIMIT", "256MiB", 1);
	execv(argv[0], argv);
	_exit(127);
}

/* Use a single otherwise unused bit (bit 18 = 0x00040000), outside the ASUS
 * 0xf7000000 multi-WAN mask, Adaptive QoS bits 0..2, and Bandwidth Limiter
 * bits 5..10. No OUTPUT rule, so neither local traffic nor the proxy's own
 * upstream can loop into the transparent listener. */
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
	sb_ipset_prepare(s);
	modprobe("xt_TPROXY");
	modprobe("xt_length");
	modprobe("xt_hashlimit");
	s->qos_applied = 0;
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
		if (!sb_apply_qos(s, v6))
			s->qos_applied |= 1 << v6;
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
			sb_clear_qos(v6);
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
	if (s->routes || s->ipset_flags)
		sb_ipset_destroy_all();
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
		    value == SB_MARK_VAL && mask == value && strstr(line, "iif br0 ") &&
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
		if ((s->qos_applied & (1 << v6)) &&
		    (eval(v6 ? "ip6tables" : "iptables", "-t", "mangle", "-C", "POSTROUTING",
		          "-j", SB_QOS) ||
		     eval(v6 ? "ip6tables" : "iptables", "-t", "mangle", "-C", "POSTROUTING",
		          "-o", "br0", "-j", SB_OUT)))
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
static void sb_ready_cache_invalidate(void);

void bt10_singbox_reapply(const char *path)
{
	struct sb_instance s;
	int v4, v6, m4, m6, all, routes, lock;

	if (!path)
		return;
	sb_ready_cache_invalidate();
	v4 = !strcmp(path, "/tmp/filter_rules") || !strcmp(path, "/tmp/filter.default");
	v6 = !strcmp(path, "/tmp/filter_rules_ipv6") || !strcmp(path, "/tmp/filter_ipv6.default");
	m4 = !strcmp(path, "/tmp/mangle_rules");
	m6 = !strcmp(path, "/tmp/mangle_rules_ipv6");
	all = !strcmp(path, "firewall");
	routes = !strcmp(path, "routes");

	if (all || v4 || routes)
		srv_reapply();
	if ((!all && !v4 && !v6 && !m4 && !m6 && !routes) || (lock = file_lock(SB_LOCK)) < 0)
		return;
	if (!sb_read(&s) || !sb_process(s.pid, SB_CONFIG))
		goto done;
	if (routes) {
		if ((s.routes & 1) && !sb_policy(0) && sb_rule(0, "add"))
			f_write_string(SB_RETRY, "1", 0, 0600);
		goto done;
	}
	if (all ? (sb_apply(&s, 0, 0) || sb_apply(&s, 1, 0) ||
	            sb_apply(&s, 0, 1) || sb_apply(&s, 1, 1)) :
	    (m4 || m6) ? sb_apply(&s, m6, 1) : sb_apply(&s, v6, 0)) {
		/* A filter reload may already have removed the mixed port ACL. */
		if ((all || v4 || v6) && s.bypass.count && (s.mode & SB_MIXED))
			sb_terminate(s.pid, SB_CONFIG);
		f_write_string(SB_RETRY, "1", 0, 0600);
	} else if (s.mode & SB_TRANSPARENT) {
		if (all || m4 || m6) {
			int qos_err = 0;
			modprobe("xt_length");
			modprobe("xt_hashlimit");
			if (all || m4) {
				if (sb_apply_qos(&s, 0))
					qos_err = 1;
			}
			if ((all || m6) && s.v6) {
				if (sb_apply_qos(&s, 1))
					qos_err = 1;
			}
			if (qos_err)
				f_write_string(SB_RETRY, "1", 0, 0600);
		}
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

static struct {
	pid_t pid;
	ino_t revision;
	int mode;
	int port;
	struct in_addr ip;
	time_t verified_at;
	int valid;
} sb_ready_cache;

static time_t sb_mono_sec(void)
{
	struct timespec ts;
	if (clock_gettime(CLOCK_MONOTONIC, &ts) == 0 && ts.tv_sec > 0)
		return ts.tv_sec;
	return 0;
}

static void sb_ready_cache_invalidate(void)
{
	memset(&sb_ready_cache, 0, sizeof(sb_ready_cache));
}

static int sb_ready_scan(const struct sb_instance *s)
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

/* Reuse verified steady-state readiness for 60s via CLOCK_MONOTONIC while
 * still checking lightweight kill(pid, 0) + sb_process() on every call. */
static int sb_ready(const struct sb_instance *s)
{
	time_t now;

	if (!s || s->pid <= 1 || kill(s->pid, 0) != 0 || !sb_process(s->pid, SB_CONFIG)) {
		sb_ready_cache_invalidate();
		return 0;
	}
	now = sb_mono_sec();
	if (now > 0 && sb_ready_cache.valid &&
	    sb_ready_cache.pid == s->pid &&
	    sb_ready_cache.revision == s->revision &&
	    sb_ready_cache.mode == s->mode &&
	    sb_ready_cache.port == s->port &&
	    sb_ready_cache.ip.s_addr == s->ip.s_addr &&
	    now >= sb_ready_cache.verified_at &&
	    (now - sb_ready_cache.verified_at) < SB_READY_CACHE_SEC)
		return 1;
	if (!sb_ready_scan(s)) {
		sb_ready_cache_invalidate();
		return 0;
	}
	if (now > 0) {
		sb_ready_cache.pid = s->pid;
		sb_ready_cache.revision = s->revision;
		sb_ready_cache.mode = s->mode;
		sb_ready_cache.port = s->port;
		sb_ready_cache.ip = s->ip;
		sb_ready_cache.verified_at = now;
		sb_ready_cache.valid = 1;
	} else {
		sb_ready_cache_invalidate();
	}
	return 1;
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
	sb_ready_cache_invalidate();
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
	struct sb_instance *pair = calloc(2, sizeof(*pair));
	struct sb_instance *s, *old;
	int i, lock;

	if (!pair)
		return;
	s = &pair[0];
	old = &pair[1];
	lock = file_lock(SB_LOCK);
	if (lock < 0) {
		free(pair);
		return;
	}
	sb_ready_cache_invalidate();
	if (!sb_wanted(s)) {
		sb_stop();
		goto done;
	}
	if (sb_read(old) && sb_same(old, s) && sb_ready_scan(old) && !f_exists(SB_RETRY))
		goto done;
	stop_bt10_adguard();
	sb_stop();
	if (!inet_ntop(AF_INET, &s->ip, ip, sizeof(ip)) || sb_render(ip) ||
	    sb_apply(s, 0, 0) || sb_apply(s, 1, 0) || sb_launch(argv, &s->pid))
		goto error;
	/* Cold boots can contend with ASUS services for several seconds. */
	for (i = 0; i < 100 && !sb_ready_scan(s); ++i) {
		pid_t wr;
		do {
			wr = waitpid(s->pid, NULL, WNOHANG);
		} while (wr < 0 && errno == EINTR);
		if (wr == s->pid || kill(s->pid, 0))
			break;
		usleep(50000);
	}
	if (!sb_ready_scan(s) || sb_enable(s) ||
	    f_write(SB_STATE ".next", s, sizeof(*s), FW_SILENT, 0600) != sizeof(*s) ||
	    rename(SB_STATE ".next", SB_STATE))
		goto error;
	bt10_tune_rt_threads();
	goto done;

error:
	sb_terminate(s->pid, SB_CONFIG);
	sb_clear(s);
	unlink(SB_STATE ".next");
	unlink(SB_CONFIG);
	f_write_string(SB_FAILED, "1", 0, 0600);
	syslog(LOG_ERR, "BT10: sing-box start failed, proxy rules removed");
done:
	file_unlock(lock);
	free(pair);
	start_bt10_adguard();
}

#ifdef SB_MANAGED_CORE
#include "bt10_core.h"
#endif

static int bt10_sb_rc_busy(void)
{
	const char *svc = nvram_safe_get("rc_service");

	return svc && *svc &&
	       (strstr(svc, "singbox") != NULL ||
	        strstr(svc, "sbcore") != NULL);
}

void check_bt10_singbox(void)
{
	static long retry_after, next_probe;
	struct sb_instance *pair, *want, *live;
	long now = uptime();
	int running;

	if (f_exists("/tmp/reboot"))
		return;
#ifdef SB_MANAGED_CORE
	if (bt10_adguard_enabled()) {
		if (f_exists(CORE_REQUEST) && core_busy()) {
			if (!bt10_sb_rc_busy())
				notify_rc("start_sbcore");
			return;
		}
		/* Version checks are independent of proxy and server activity. */
		sb_core_schedule(nvram_match("ntp_ready","1"));
		if (access(SB_BINARY,X_OK)) return;
	}
#endif
	srv_check();
	if (bt10_sb_rc_busy())
		return;
	pair = calloc(2, sizeof(*pair));
	if (!pair)
		return;
	want = &pair[0];
	live = &pair[1];
	running = sb_read(live);
	if (!sb_wanted(want)) {
		if (running || f_exists(SB_FAILED))
			notify_rc("stop_singbox");
		retry_after = 0;
	} else if (running && sb_same(want, live) && sb_ready(live) && !f_exists(SB_RETRY)) {
		retry_after = 0;
		if (want->geo_version && nvram_match("ntp_ready","1")) sb_geo_schedule(want->feeds[0]!=0);
		if (((live->mode & SB_TRANSPARENT) || live->bypass.count) && now >= next_probe) {
			if (!sb_healthy(live)) {
				next_probe = now + 30;
				if (f_write_string(SB_RETRY, "1", 0, 0600) > 0)
					notify_rc("start_singbox");
				else
					notify_rc("restart_singbox");
				retry_after = now + 30;
			} else {
				next_probe = now + 120;
			}
		}
	} else if (now >= retry_after) {
		retry_after = now + 30;
		notify_rc("start_singbox");
	}
	free(pair);
}
