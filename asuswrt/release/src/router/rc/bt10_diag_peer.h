#ifndef BT10_DIAG_PEER_H
#define BT10_DIAG_PEER_H

#include <stdint.h>
#define DIAG_CAP_LIMIT (144*1024)
#define DIAG_RE_LIMIT (104*1024)

/* Addresses in network order, taken from cfg_server, never the POST body. */
struct diag_peer;
struct diag_peer *diag_peer_start(const char *mac, uint32_t ipv4, const char **reason);
int diag_peer_finish(struct diag_peer *p, char *buf, const char **reason);
uint32_t diag_peer_table_cap(const char *mac);
int diag_peer_daemon(void);
int diag_peer_sample(const char *mac, char *buf);
int diag_peer_sync_mumimo(const char *mac, uint32_t ipv4, const char *spec, int *applied);
#endif
