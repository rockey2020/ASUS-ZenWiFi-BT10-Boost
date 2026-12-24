#ifndef BT10_CORE_UNPACK_H
#define BT10_CORE_UNPACK_H
#include "fetch.h"

/* dest must be a new staging path inside a private directory. No executable
 * is published before the XZ archive and ELF program match both digests.
 * Returns 0 on success, -1 on I/O or resource failure, -2 on invalid input. */
int core_unpack(const char *archive, const char *dest, const struct core_asset *asset);

#endif
