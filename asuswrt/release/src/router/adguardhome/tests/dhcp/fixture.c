/* Host shims for the ASUS generators extracted by test.py. Never start services. */
#include <arpa/inet.h>
#include <net/ethernet.h>
#include <net/if.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define RTCONFIG_MULTILAN_CFG
#define RTCONFIG_IPV6
#define RTCONFIG_MULTICAST_IPTV
#define RTCONFIG_DNSMQ_USER
#define RTCONFIG_FINDASUS
#define RTCONFIG_DNSSEC
#define RTCONFIG_AMAS
#define ALL_SDN 254
#define LAN_IN_SDN_IDX 0
#define WLC_STATE_CONNECTED 3
#define IPV6_DISABLED 0
#define IPV6_NATIVE_DHCP 1
#define IPV6_MANUAL 2
#define IPV6_PASSTHROUGH 3
#define HAVE_DHCP6 2
#define dmresolv "/tmp/resolv.conf"
#define dmservers "/tmp/resolv.dnsmasq"
#define sdn_dnsmasq_pid_path "/var/run/dnsmasq-%d.pid"

static int router, node, dhcp, started;
#define is_routing_enabled() router
#define ipv6_enabled() 1
#define get_ipv6_service() IPV6_NATIVE_DHCP
#define get_ipv6_service_by_unit(unit) IPV6_NATIVE_DHCP
#define get_sdn_wan6_unit(...) 0
#define ipv6_nvname(name) name
#define ipv6_nvname_by_unit(name, unit) name
#define ipv6_address(ip) ip
#define INIT_MTLAN(n) NULL
#define FREE_MTLAN(...)
#define get_mtlan_by_idx(...)
#define mtlan_extend_prefix_by_subnet_idx(...) 64
#define getpid() 1
#define f_exists(f) 0
#define f_write(...)
#define TRACE_PT(...)
#define _dprintf(...)
#define start_stubby(...) do { if (started) abort(); } while (0)
#define write_etc_hosts()
#define stop_dnsmasq(k)
#define handle_sdn_feature(...)
#define notify_rc_and_wait_2min(...)
#define eval(...)
#define unlink(...)
#define repeater_mode() 0
#define rp_mode() 0
#define ether_atoe(...) 1
#define is_valid_hostname(h) 1
#define max(a,b) ((a) > (b) ? (a) : (b))
#define min(a,b) ((a) < (b) ? (a) : (b))
#define safe_atoi atoi
#define strlcpy(d,s,n) snprintf(d,n,"%s",s)
#define get_dhcp_pool(a,b,c) do { *(a)="192.168.10.4"; *(b)="192.168.10.254"; } while (0)

typedef struct {
	struct { int sdn_idx, ahs_sw; } sdn_t;
	struct {
		char *ifname, *addr, *dhcp_min, *dhcp_max, *netmask, *domain_name, *wins;
		int idx, v6_enable, v6_autoconf, dhcp_enable, dhcp_res, dhcp_res_idx, dhcp_lease;
		char *dns[2], *dns6[3], *dhcp6_min, *dhcp6_max;
	} nw_t;
} MTLAN_T;

static int vstrsep(char *s, char *sep, char **a, char **b, char **c, char **d)
{
	*a = strsep(&s, sep);
	*b = strsep(&s, sep);
	*c = strsep(&s, sep);
	*d = strsep(&s, sep);
	return *d ? 4 : 0;
}

static char *nvram_safe_get(const char *key)
{
	static const struct { char *key, *value; } values[] = {
		{"lan_ifname", "br0"}, {"lan_ipaddr", "192.168.10.1"}, {"lan_netmask", "255.255.255.0"},
		{"lan_domain", "home.arpa"}, {"dhcp_gateway_x", "192.168.10.2"}, {"dhcp_wins_x", "192.168.10.3"},
		{"dhcp_dns1_x", "198.51.100.1"}, {"dhcp_dns2_x", "198.51.100.2"}, {"dhcpd_dns_router", "1"},
		{"ipv6_dns1_x", "[2001:db8::1]"}, {"ipv6_radvd", "1"}, {"dhcp_lease", "3600"},
		{"dhcp_static_x", "1"}, {"dns_norebind", "1"}, {"dnssec_enable", "1"},
		{"dnsmq_user_domain", "spoof.example.org"}, {"dnsmq_user_ip", "198.51.100.9"},
		{"switch_wantag", "movistar"}, {"switch_stb_x", "8"}, {"dns_priv_override", "1"},
		{"dhcp_staticlist", "<00:11:22:33:44:01>192.168.10.20>198.51.100.8>desktop"
		                    "<00:11:22:33:44:02>192.168.10.21>2001:db8::8>tablet"},
		{"dhcpres1_rl", "<00:11:22:33:44:03>192.168.20.20>198.51.100.8>tv"
		                "<00:11:22:33:44:04>192.168.20.21>2001:db8::8>bridge"},
		{NULL, NULL}
	};
	if (!strcmp(key, "re_mode")) return node ? "1" : "0";
	if (!strcmp(key, "dhcp_enable_x")) return dhcp ? "1" : "0";
	for (int i = 0; values[i].key; ++i)
		if (!strcmp(values[i].key, key)) return values[i].value;
	return "";
}

#define nvram_get_int(k) atoi(nvram_safe_get(k))
#define nvram_match(k,v) (!strcmp(nvram_safe_get(k),v))
#define nvram_get nvram_safe_get
#define nvram_conf_safe_get nvram_safe_get
#define nvram_default_get nvram_safe_get
/* Drop /etc from generated paths. test.py runs each case in a fresh directory. */
#define fopen(name,mode) fopen(strrchr(name,'/') + 1, mode)
#include "generated.inc"

int bt10_sync_wan_dns_file(int notify) { (void)notify; return 0; }
void bt10_singbox_fallback_tproxy_if_pxdom(void) {}
void start_bt10_adguard(void) { started = 1; }
void stop_bt10_adguard(void) { started = 0; }

int main(int argc, char **argv)
{
	if (argc != 2) return 2;
	router = strcmp(argv[1], "ap") != 0;
	node = !strcmp(argv[1], "node");
	dhcp = strcmp(argv[1], "no-dhcp4") != 0;
	start_dnsmasq(LAN_IN_SDN_IDX);
	printf("%d\n", started);
	if (!router) return 0;

	MTLAN_T guest = {.sdn_t = {.sdn_idx = 1, .ahs_sw = 1}, .nw_t = {
		.ifname = "br1", .addr = "192.168.20.1", .netmask = "255.255.255.0",
		.dhcp_min = "192.168.20.4", .dhcp_max = "192.168.20.254", .dhcp_lease = 7200,
		.domain_name = "guest.arpa", .wins = "192.168.20.3", .idx = 1, .v6_enable = 1,
		.dhcp_enable = dhcp, .dhcp_res = 1, .dhcp_res_idx = 1,
		.dns = {"198.51.100.1", "198.51.100.2"}, .dns6 = {"[2001:db8::1]", "", ""}
	}};
	char path[128];
	return _gen_sdn_dnsmasq_conf(&guest, path, sizeof(path));
}
