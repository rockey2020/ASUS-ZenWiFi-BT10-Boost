/* Userspace adapter for Linux 4.19 lib/xz (XZ Embedded, public domain).
 * Build only the streaming, fixed-memory decoder and the ARM BCJ filter. */
#ifndef BT10_CORE_XZ_CONFIG_H
#define BT10_CORE_XZ_CONFIG_H

#include <linux/xz.h>
#include <stdbool.h>
#include <stdlib.h>
#include <string.h>

#define XZ_DEC_PREALLOC
#define XZ_DEC_ARM
#define GFP_KERNEL 0
#define kmalloc(n, flags) malloc(n)
#define vmalloc(n) malloc(n)
#define kfree(p) free(p)
#define vfree(p) free(p)
#define memeq(a, b, n) (memcmp(a, b, n) == 0)
#define memzero(a, n) memset(a, 0, n)
#define min(a, b) ((a) < (b) ? (a) : (b))
#define min_t(t, a, b) min((t)(a), (t)(b))

#ifndef __always_inline
#define __always_inline inline __attribute__((always_inline))
#endif

#if __BYTE_ORDER__ != __ORDER_LITTLE_ENDIAN__
#error BT10 requires little-endian ARM
#endif

static inline uint32_t get_le32(const void *p)
{
	uint32_t v;
	memcpy(&v, p, sizeof(v));
	return v;
}
#endif
