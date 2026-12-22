#ifndef BT10_SINGBOX_CONFIG_H
#define BT10_SINGBOX_CONFIG_H

#include <sys/types.h>

#define SB_VERSION "1.14.10"
#define SB_MIXED 1
#define SB_TRANSPARENT 2
#define SB_TRANSPARENT_PORT 17890
#define SB_REQUEST_MAX 12288
#ifndef SB_ROOT
#define SB_ROOT ""
#endif
#define SB_RUNTIME SB_ROOT "/var/run/bt10-singbox"
#define SB_STATE SB_RUNTIME "/state"
#define SB_CONFIG SB_RUNTIME "/config.json"
#define SB_DIR SB_ROOT "/jffs/bt10-singbox"
#define SB_PROFILE SB_DIR "/profile.json"
#ifndef SB_BINARY
#define SB_BINARY "/usr/sbin/sing-box"
#endif

int sb_owned(pid_t pid);
int sb_settings(int *enabled, int *mode, int *port, ino_t *generation, int *geo_version, char *feeds);
void sb_geo_schedule(int feeds);
int sb_render(const char *lan_ip);

/* A NULL body is a read. Only a validated, persisted write requests an rc event.
 * Callers own the resulting JSON string and must free it. */
char *sb_request(const char *body, const char *lan_ip, int running,
                 int http_port, int https_port, int *notify);
#endif
