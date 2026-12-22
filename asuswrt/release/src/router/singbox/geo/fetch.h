#ifndef BT10_GEO_FETCH_H
#define BT10_GEO_FETCH_H

/* Fetch a monthly DB-IP Country Lite archive into a new file. On success,
 * compare expected_sha1 with the digest of the uncompressed CSV before use.
 * Returns 0 on success, -1 on network/I/O failure, -2 for invalid metadata. */
int geo_fetch(const char *version, const char *gzip_path, unsigned char expected_sha1[20]);

#endif
