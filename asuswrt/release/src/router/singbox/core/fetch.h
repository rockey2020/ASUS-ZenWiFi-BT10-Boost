#ifndef BT10_CORE_FETCH_H
#define BT10_CORE_FETCH_H

struct core_asset {
	char version[32]; /* x.y.z */
	char digest[65];  /* lowercase SHA-256, without the algorithm prefix */
	unsigned long size;
};

/* Worker-only. 0 success, -1 transfer/I/O failure, -2 invalid metadata or data. */
int core_latest(struct core_asset *out);
/* fd must be an empty temporary file. The caller owns it, including cleanup
 * on failure. Progress reaches 100 only after the last byte is verified. */
int core_fetch(const struct core_asset *asset, int fd, void (*progress)(int));

/* Recovery only, when client DNS must remain blocked. No DNS lookups. */
int core_bootstrap(const struct core_asset *asset, int fd, void (*progress)(int));

#endif
