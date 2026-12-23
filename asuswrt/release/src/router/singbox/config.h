#ifndef BT10_SINGBOX_CONFIG_H
#define BT10_SINGBOX_CONFIG_H

#include <sys/types.h>

#define SB_VERSION "1.14.10"
#define SB_MIXED 1
#define SB_TRANSPARENT 2
#define SB_TRANSPARENT_PORT 17890
#define SB_DOH_PORT 17891
#define SB_DOH_COUNT 4
#define SB_SMART_DNS_PORT 17895
#define SB_HEALTH_PORT 17896
#define SB_HEALTH_UDP_PORT 17920
#define SB_DOH_RESERVED(p) (((p) >= SB_DOH_PORT && (p) <= SB_HEALTH_PORT) || \
                           ((p) >= SB_HEALTH_UDP_PORT && (p) < SB_HEALTH_UDP_PORT+SB_NODE_LIMIT))
#define SB_REQUEST_MAX 32768
#define SB_NODE_LIMIT 32
#define SB_BYPASS_MAX 64
struct sb_bypass {
	int count;
	unsigned char mac[SB_BYPASS_MAX][6];
	int guard, fast_count, fast_cn;
	struct { int proxy; char cidr[52]; } fast[64];
};
#ifndef SB_ROOT
#define SB_ROOT ""
#endif
#define SB_RUNTIME SB_ROOT "/var/run/bt10-singbox"
#define SB_STATE SB_RUNTIME "/state"
#define SB_CONFIG SB_RUNTIME "/config.json"
#define SB_DIR SB_ROOT "/jffs/bt10-singbox"
#define SB_PROFILE SB_DIR "/profile.json"
#ifndef SB_BINARY
#define SB_MANAGED_CORE 1
#define SB_BINARY SB_RUNTIME "/core/sing-box"
void sb_core_schedule(int synced);
#endif

#define SB_SERVER_MAX 8
#define SB_SERVER_DIR SB_RUNTIME "/server"
#define SB_SERVER_STATE SB_SERVER_DIR "/state"
#define SB_SERVER_CONFIG SB_SERVER_DIR "/config.json"
#define SB_SERVER_FAILED SB_SERVER_DIR "/failed"
#define SB_SERVER_PROFILE SB_DIR "/servers.json"
struct sb_server_port { int id, port, wan, tcp, udp; };
struct sb_server_plan {
	int revision, count;
	struct sb_server_port entries[SB_SERVER_MAX];
};
struct sb_server_live { pid_t pid; int revision; int wan_ready; };
int sb_server_settings(struct sb_server_plan *plan);
int sb_server_render(const struct sb_server_plan *plan, const char *lan_ip,
                     const char *wan_ip, const char *wan_if);

int sb_owned(pid_t pid);
int sb_process(pid_t pid, const char *config);
int sb_settings(int *enabled, int *mode, int *port, ino_t *generation, int *geo_version,
                char *feeds, struct sb_bypass *bypass);
void sb_geo_schedule(int feeds);
int sb_render(const char *lan_ip);
int sb_render_latency(const char *lan_ip, int enabled);
int sb_dns_mode(void);
int sb_smart_dns(void);
void sb_health_schedule(void);

/* A NULL body is a read. A retry requests an event without a second write.
 * Callers own the resulting JSON string and must free it. */
char *sb_request(const char *body, const char *lan_ip, int running,
                 int http_port, int https_port, int *notify);
void sb_notify_failed(char **reply);
#endif
