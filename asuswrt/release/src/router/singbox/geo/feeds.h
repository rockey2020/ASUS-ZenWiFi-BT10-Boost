#ifndef BT10_GEO_FEEDS_H
#define BT10_GEO_FEEDS_H

/* Download and verify all four SRS files into an empty private staging
 * directory. Returns 0 on success, -1 on I/O failure, -2 on invalid data.
 * The caller must check them with sing-box before publication. */
int feeds_fetch(const char *stage);

#endif
