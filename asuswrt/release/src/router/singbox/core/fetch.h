#ifndef BT10_CORE_FETCH_H
#define BT10_CORE_FETCH_H

/* Minimum trusted version and the original R16 executable. */
#define CORE_BASE_VERSION "1.14.10"
#define CORE_BASE_PROGRAM "661a57d858cfd91d46ab56d03ff9454e1d42fea0706697fd217fbbc80c0d6165"
#define CORE_ARCHIVE_MAX (20UL * 1024 * 1024)

struct core_asset {
	char version[32]; /* x.y.z */
	char digest[65];  /* lowercase SHA-256, without the algorithm prefix */
	unsigned long size;
	char program[65]; /* SHA-256 of the unmodified executable */
};

/* Worker-only. 0 success, -1 transfer/I/O failure, -2 invalid metadata or data. */
/* During bootstrap use the same DNS-free transport as the archive. */
int core_latest(struct core_asset *out, int bootstrap);
/* fd must be an empty temporary file. The caller owns it, including cleanup
 * on failure. Progress reaches 100 only after the last byte is verified. */
int core_fetch(const struct core_asset *asset, int fd, void (*progress)(int));

/* Recovery only, when client DNS must remain blocked. No DNS lookups. */
int core_bootstrap(const struct core_asset *asset, int fd, void (*progress)(int));

#endif
