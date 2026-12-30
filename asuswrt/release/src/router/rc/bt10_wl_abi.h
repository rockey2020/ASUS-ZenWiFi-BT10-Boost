#ifndef BT10_WL_ABI_H
#define BT10_WL_ABI_H
/* Zero-initialized 32-byte read-only ioctl/iovar wrapper for Broadcom wl.ko / dhd.ko.
 * libshared.so:wl_ioctl() leaves 3 bytes of stack padding after wl_ioctl_t.set
 * (bytes 13..15) and omits the trailing dhd_ioctl_t.driver word (bytes 24..27)
 * read via 32-bit ldr in dhd_ioctl_entry(). libshared.so:wl_iovar_get() also
 * leaves its 256B smbuf uninitialized. Keep all bt10-diag, bt10-bhd, and
 * bt10-probe wireless queries local, read-only (set == 0), and fully zeroed. */
#include <errno.h>
#include <stddef.h>
#include <stdint.h>
#include <string.h>
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <net/if.h>
#include <linux/types.h>
#include <linux/sockios.h>
#include <linux/ethtool.h>
#ifndef OFFSETOF
#define OFFSETOF(T, M) offsetof(T, M)
#endif
#include <wlioctl.h>

struct bt10_wl_ioc_req {
	wl_ioctl_t ioc;
	uint32_t driver_pad[2];
};
_Static_assert(offsetof(struct bt10_wl_ioc_req, ioc) == 0, "wl_ioctl_t offset");
_Static_assert(sizeof(struct bt10_wl_ioc_req) >= 32, "32B zero-padded ioctl descriptor");
#ifdef __arm__
_Static_assert(sizeof(wl_ioctl_t) == 24, "ARMv7 wl_ioctl_t ABI");
_Static_assert(sizeof(struct bt10_wl_ioc_req) == 32, "ARMv7 32B dhd_ioctl_t ABI");
#endif

static int bt10_wl_drvinfo_ok(const char *name) __attribute__((noinline, unused));
static int bt10_wl_drvinfo_ok(const char *name)
{
	if (!name || !*name || strlen(name) >= IFNAMSIZ)
		return 0;
	int s = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (s < 0)
		return 0;
	struct ifreq ifr;
	struct ethtool_drvinfo info;
	memset(&ifr, 0, sizeof(ifr));
	memset(&info, 0, sizeof(info));
	info.cmd = ETHTOOL_GDRVINFO;
	memcpy(ifr.ifr_name, name, strlen(name) + 1);
	ifr.ifr_data = (caddr_t)&info;
	int rc = ioctl(s, SIOCETHTOOL, &ifr);
	close(s);
	if (rc < 0)
		return 0;
	info.driver[sizeof(info.driver) - 1] = 0;
	return !strncmp(info.driver, "wl", 2) || !strncmp(info.driver, "dhd", 3);
}

static int bt10_wl_ioctl(const char *name, int cmd, void *buf, int len) __attribute__((noinline, unused));
static int bt10_wl_ioctl(const char *name, int cmd, void *buf, int len)
{
	if (!name || !*name || strlen(name) >= IFNAMSIZ || len < 0 || (!buf && len > 0)) {
		errno = EINVAL;
		return -EINVAL;
	}
	int s = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (s < 0)
		return errno ? -errno : -1;
	struct ifreq ifr;
	struct bt10_wl_ioc_req req;
	memset(&ifr, 0, sizeof(ifr));
	memset(&req, 0, sizeof(req));
	req.ioc.cmd = (uint)cmd;
	req.ioc.buf = buf;
	req.ioc.len = (uint)len;
	req.ioc.set = 0;
	memcpy(ifr.ifr_name, name, strlen(name) + 1);
	ifr.ifr_data = (caddr_t)&req;
	int ret = ioctl(s, SIOCDEVPRIVATE, &ifr);
	int saved_errno = ret < 0 ? errno : 0;
	close(s);
	if (ret < 0) {
		errno = saved_errno;
		return saved_errno ? -saved_errno : -1;
	}
	return 0;
}

static int bt10_wl_iovar_getbuf(const char *ifname, const char *iovar,
                                const void *param, int paramlen,
                                void *bufptr, int buflen) __attribute__((unused));
static int bt10_wl_iovar_getbuf(const char *ifname, const char *iovar,
                                const void *param, int paramlen,
                                void *bufptr, int buflen)
{
	if (!ifname || !iovar || !bufptr || paramlen < 0 || buflen <= 0) {
		errno = EINVAL;
		return -EINVAL;
	}
	size_t namelen = strlen(iovar) + 1;
	if (namelen > (size_t)buflen || (size_t)paramlen > (size_t)buflen - namelen) {
		errno = EINVAL;
		return -EINVAL;
	}
	size_t iolen = namelen + (size_t)paramlen;
	if (paramlen > 0) {
		if (!param) {
			errno = EINVAL;
			return -EINVAL;
		}
		memmove((char *)bufptr + namelen, param, (size_t)paramlen);
	}
	memcpy(bufptr, iovar, namelen);
	if ((size_t)buflen > iolen)
		memset((char *)bufptr + iolen, 0, (size_t)buflen - iolen);
	return bt10_wl_ioctl(ifname, WLC_GET_VAR, bufptr, buflen);
}

static int bt10_wl_iovar_get(const char *ifname, const char *iovar,
                             void *bufptr, int buflen) __attribute__((noinline, unused));
static int bt10_wl_iovar_get(const char *ifname, const char *iovar,
                             void *bufptr, int buflen)
{
	char smbuf[WLC_IOCTL_SMLEN];
	if (!ifname || !iovar || !bufptr || buflen <= 0) {
		errno = EINVAL;
		return -EINVAL;
	}
	if ((size_t)buflen > sizeof(smbuf))
		return bt10_wl_iovar_getbuf(ifname, iovar, NULL, 0, bufptr, buflen);
	memset(smbuf, 0, sizeof(smbuf));
	int ret = bt10_wl_iovar_getbuf(ifname, iovar, NULL, 0, smbuf, (int)sizeof(smbuf));
	if (ret == 0)
		memcpy(bufptr, smbuf, (size_t)buflen);
	return ret;
}

static int bt10_wl_iovar_getint(const char *ifname, const char *iovar,
                                int *val) __attribute__((unused));
static int bt10_wl_iovar_getint(const char *ifname, const char *iovar, int *val)
{
	if (!val) {
		errno = EINVAL;
		return -EINVAL;
	}
	return bt10_wl_iovar_get(ifname, iovar, val, (int)sizeof(*val));
}

#define BT10_WL_LOCAL_WRAPPERS 1
#define wl_ioctl bt10_wl_ioctl
#define wl_iovar_getbuf bt10_wl_iovar_getbuf
#define wl_iovar_get bt10_wl_iovar_get
#define wl_iovar_getint bt10_wl_iovar_getint

#endif
