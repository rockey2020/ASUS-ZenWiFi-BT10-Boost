#ifndef BT10_GEO_FEEDS_H
#define BT10_GEO_FEEDS_H

/* Stage a complete set, reusing verified local files. Return 1 if current,
 * 0 for a new candidate, -1 on network/I/O failure, -2 on invalid content.
 * The caller checks the candidate with sing-box before switching slots. */
int feeds_fetch(const char *stage, const char *active, int current_version, int *new_version);

#endif
