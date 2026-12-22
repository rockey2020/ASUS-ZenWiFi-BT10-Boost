#ifndef BT10_GEO_CONVERT_H
#define BT10_GEO_CONVERT_H

/* Return 0 only for a complete database. The caller owns the private staging
 * directory and must discard it on failure or checksum mismatch. If supplied,
 * digest receives DB-IP's SHA-1 over the uncompressed CSV, including newlines. */
int geo_convert(const char *gzip_path, const char *empty_output_dir,
                unsigned char digest[20]);

#endif
