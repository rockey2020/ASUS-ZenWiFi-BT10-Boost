#ifndef BT10_DIAG_RUNTIME_H
#define BT10_DIAG_RUNTIME_H
/* Static GET-only wireless driver runtime snapshot (PKTFWD, RADIO_RT, ACS_RT).
 * Emits once per side (CAP / RE), strictly bounded to <= 3072 bytes, non-blocking
 * ACS query (<= 150 ms total), and never marks a diagnostic report partial. */
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <poll.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#ifndef DIAG_PKTFWD_WL
#define DIAG_PKTFWD_WL "/proc/pktfwd_wl/enable"
#endif
#ifndef DIAG_PKTFWD_DHD
#define DIAG_PKTFWD_DHD "/proc/pktfwd_dhd/enable"
#endif
#ifndef DIAG_BHD_ACCEL_PATH
#define DIAG_BHD_ACCEL_PATH "/var/run/bt10-backhaul-qos.accel"
#endif
#ifndef DIAG_ACS_HOST
#define DIAG_ACS_HOST "127.0.0.1"
#endif
#ifndef DIAG_ACS_PORT
#define DIAG_ACS_PORT 5916
#endif
#ifndef DIAG_ACS_TIMEOUT_MS
#define DIAG_ACS_TIMEOUT_MS 150
#endif
#ifndef DIAG_RUNTIME_MAX_BYTES
#define DIAG_RUNTIME_MAX_BYTES 3072
#endif
#ifndef DIAG_SYS_NET
#define DIAG_SYS_NET "/sys/class/net"
#endif
#ifndef DIAG_BR0_BRIF
#define DIAG_BR0_BRIF "/sys/class/net/br0/brif"
#endif

_Static_assert(WLC_GET_FAKEFRAG == 218, "WLC_GET_FAKEFRAG ABI");

struct bdrt_buf {
	char data[DIAG_RUNTIME_MAX_BYTES];
	size_t used;
};

static int bdrt_append(struct bdrt_buf *b, const char *fmt, ...) __attribute__((format(printf, 2, 3)));
static int bdrt_append(struct bdrt_buf *b, const char *fmt, ...)
{
	va_list ap;
	if (b->used >= sizeof(b->data) - 1)
		return 0;
	va_start(ap, fmt);
	int n = vsnprintf(b->data + b->used, sizeof(b->data) - b->used, fmt, ap);
	va_end(ap);
	if (n <= 0 || (size_t)n >= sizeof(b->data) - b->used) {
		b->data[b->used] = 0;
		return 0;
	}
	b->used += (size_t)n;
	return 1;
}

static long long bdrt_real_mono_ms(void)
{
	struct timespec ts;
	return clock_gettime(CLOCK_MONOTONIC, &ts) ? 0 :
		(long long)ts.tv_sec * 1000LL + ts.tv_nsec / 1000000;
}

/* Read standard Linux /proc/sys/net/core/netdev_* sysctls ONLY.
 * Hard defense: NEVER open or read any /proc/pktfwd_* path! Broadcom wl.ko and
 * dhd.ko pktfwd_enable_file_read_proc() call sprintf() directly on a __user
 * pointer without uaccess_save_and_enable() / copy_to_user(). Under Linux 4.19
 * CONFIG_CPU_SW_DOMAIN_PAN=y + CONFIG_PANIC_ON_OOPS=y, ANY read() triggers an
 * immediate ARMv7 MMU page domain fault -> Oops -> hard reboot. */
static int bdrt_read_proc_int(const char *path) __attribute__((unused));
static int bdrt_read_proc_int(const char *path)
{
	if (!path || strstr(path, "pktfwd") != NULL)
		return -1;
	FILE *f = fopen(path, "r");
	int v = -1;
	if (f) {
		if (fscanf(f, "%d", &v) != 1)
			v = -1;
		fclose(f);
	}
	return v;
}

/* Read bt10-bhd Mode B regular tmpfs state file (never /proc/pktfwd_*). */
static int bdrt_read_accel_state(int *dhd_orig, int *wl_orig)
{
	struct stat st;
	char buf[64];
	int d = -1, w = -1;
	*dhd_orig = -1;
	*wl_orig = -1;
	if (strstr(DIAG_BHD_ACCEL_PATH, "pktfwd") != NULL)
		return 0;
	int fd = open(DIAG_BHD_ACCEL_PATH, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
	if (fd < 0)
		return 0;
	ssize_t n = -1;
	if (!fstat(fd, &st) && S_ISREG(st.st_mode) && !st.st_uid && !(st.st_mode & 0077) &&
	    st.st_size > 0 && st.st_size < (off_t)sizeof(buf)) {
		n = read(fd, buf, (size_t)st.st_size);
	}
	close(fd);
	if (n <= 0)
		return 0;
	if ((size_t)n >= sizeof(buf))
		n = (ssize_t)(sizeof(buf) - 1);
	buf[n] = 0;
	if (sscanf(buf, "dhd=%d wl=%d", &d, &w) != 2 ||
	    d < -1 || d > 1 || w < -1 || w > 1)
		return 0;
	*dhd_orig = d;
	*wl_orig = w;
	return 1;
}

/* PAN-safe pktfwd status inference without ever opening/reading /proc/pktfwd_*.
 * access(..., F_OK) only invokes stat/faccessat and never enters proc .read. */
static int bdrt_infer_pktfwd(const char *path, const char *nv_key, int accel_active, int accel_orig)
{
	if (!path || access(path, F_OK) != 0)
		return -1;
	const char *v = nvram_get(nv_key);
	int val = (v && !strcmp(v, "0")) ? 0 : 1;
	if (accel_active && (accel_orig == 0 || accel_orig == 1))
		val = 0;
	return val;
}

static int bdrt_iovar_int(char *dev, char *iovar, int *out_val)
{
	int v = 0;
	if (!wl_iovar_getint(dev, iovar, &v)) {
		*out_val = v;
		return 0;
	}
	return -1;
}

static int bdrt_xtlv_enab(char *dev, char *iovar, uint16_t cmd_id, int *out_val)
{
	struct {
		uint16_t id;
		uint16_t len;
		uint16_t pad;
	} req = { cmd_id, 0, 0 };
	uint8_t resp[256];
	_Static_assert(sizeof(req) == 6, "impl103 XTLV GET header size");
	memset(resp, 0, sizeof(resp));
	if (!wl_iovar_getbuf(dev, iovar, &req, (int)sizeof(req), resp, (int)sizeof(resp))) {
		*out_val = (int)resp[0];
		return 0;
	}
	return -1;
}

static void bdrt_fmt_int(char *dst, size_t cap, int ok, int val, int hex)
{
	if (!ok)
		snprintf(dst, cap, "na");
	else if (hex)
		snprintf(dst, cap, "0x%x", (unsigned)val);
	else
		snprintf(dst, cap, "%d", val);
}

static int bdrt_radio_disabled(unsigned int u)
{
	char key[24];
	snprintf(key, sizeof(key), "wl%u_radio", u);
	const char *radio = nvram_get(key);
	return radio && !strcmp(radio, "0");
}

static int bdrt_bss_disabled(unsigned int u)
{
	char key[24];
	snprintf(key, sizeof(key), "wl%u_bss_enabled", u);
	const char *en = nvram_get(key);
	return en && !strcmp(en, "0");
}

static int bdrt_iface_is_up(const char *dev) __attribute__((noinline));
static int bdrt_iface_is_up(const char *dev)
{
	char path[160], line[64];
	if (!dev || !*dev || strlen(dev) >= 16)
		return 0;
	snprintf(path, sizeof(path), DIAG_SYS_NET "/%.15s/flags", dev);
	FILE *f = fopen(path, "r");
	if (!f)
		return 0;
	int ok = fgets(line, sizeof(line), f) != NULL;
	fclose(f);
	if (!ok)
		return 0;
	char *end = NULL;
	errno = 0;
	unsigned long flags = strtoul(line, &end, 0);
	return !errno && end && end != line && ((flags & 0x1UL) != 0);
}

static int bdrt_nvram_has_token(const char *key, const char *dev)
{
	const char *s = nvram_get(key);
	size_t dlen = strlen(dev);
	while (s && *s) {
		s += strspn(s, " \t\r\n");
		size_t n = strcspn(s, " \t\r\n");
		if (n == dlen && !memcmp(s, dev, n))
			return 1;
		s += n;
	}
	return 0;
}

static int bdrt_vif_ap_nvram_ok(const char *vif)
{
	char key[32];
	snprintf(key, sizeof(key), "%.15s_bss_enabled", vif);
	const char *en = nvram_get(key);
	if (en && !strcmp(en, "0"))
		return 0;
	snprintf(key, sizeof(key), "%.15s_mode", vif);
	const char *mode = nvram_get(key);
	if (mode && (!strcmp(mode, "sta") || !strcmp(mode, "wet") ||
	             !strcmp(mode, "psta") || !strcmp(mode, "psr") ||
	             !strcmp(mode, "wds")))
		return 0;
	const char *re = nvram_get("re_mode");
	if (re && !strcmp(re, "1") && bdrt_nvram_has_token("sta_phy_ifnames", vif)) {
		if (!mode || strcmp(mode, "ap") != 0)
			return 0;
	}
	return 1;
}

static int bdrt_radio_ready(unsigned int u, const char *dev) __attribute__((unused));
static int bdrt_radio_ready(unsigned int u, const char *dev)
{
	if (bdrt_radio_disabled(u))
		return 0;
	if (bdrt_bss_disabled(u))
		return 0;
	if (!bdrt_iface_is_up(dev))
		return 0;
	return bt10_wl_drvinfo_ok(dev) != 0;
}

static int bdrt_select_dev(unsigned u, char qdev[16]) __attribute__((noinline));
static int bdrt_select_dev(unsigned u, char qdev[16])
{
	snprintf(qdev, 16, "wl%u", u);
	if (bdrt_radio_disabled(u))
		return 0;
	if (!bdrt_bss_disabled(u) && bdrt_iface_is_up(qdev))
		return bt10_wl_drvinfo_ok(qdev) != 0;
	for (int b = 1; b <= 15; b++) {
		char vif[16], br_path[160];
		snprintf(vif, sizeof(vif), "wl%u.%d", u, b);
		snprintf(br_path, sizeof(br_path), DIAG_BR0_BRIF "/%s", vif);
		if (access(br_path, F_OK) != 0)
			continue;
		if (!bdrt_vif_ap_nvram_ok(vif))
			continue;
		if (!bdrt_iface_is_up(vif))
			continue;
		if (!bt10_wl_drvinfo_ok(vif))
			continue;
		memcpy(qdev, vif, sizeof(vif));
		return 1;
	}
	return 0;
}

static void bdrt_radio(struct bdrt_buf *b, unsigned u) __attribute__((noinline));
static void bdrt_radio(struct bdrt_buf *b, unsigned u)
{
	char qdev[16];
	int fb = 0, txbf = 0, bfe = 0, bfr = 0, imp = 0, mu = 0;
	int ampdu = 0, amsdu = 0, atf = 0, twt = 0, he = 0, eht = 0;
	int dtim_li = 0, bcn_li = 0, psp = 0, pktc = 0, fcache = 0;
	int ok_fb = 0, ok_txbf = 0, ok_bfe = 0, ok_bfr = 0, ok_imp = 0, ok_mu = 0;
	int ok_ampdu = 0, ok_amsdu = 0, ok_atf = 0, ok_twt = 0, ok_he = 0, ok_eht = 0;
	int ok_dtim = 0, ok_bcn = 0, ok_psp = 0, ok_pktc = 0, ok_fc = 0;

	if (bdrt_select_dev(u, qdev)) {
		ok_fb = !wl_ioctl(qdev, WLC_GET_FAKEFRAG, &fb, (int)sizeof(fb));
		ok_txbf = !bdrt_iovar_int(qdev, "txbf", &txbf);
		ok_bfe = !bdrt_iovar_int(qdev, "txbf_bfe_cap", &bfe);
		ok_bfr = !bdrt_iovar_int(qdev, "txbf_bfr_cap", &bfr);
		ok_imp = !bdrt_iovar_int(qdev, "txbf_imp", &imp);
		ok_mu = !bdrt_iovar_int(qdev, "mu_features", &mu);
		ok_ampdu = !bdrt_iovar_int(qdev, "ampdu", &ampdu);
		ok_amsdu = !bdrt_iovar_int(qdev, "amsdu", &amsdu);
		ok_atf = !bdrt_iovar_int(qdev, "atf", &atf);
		ok_twt = !bdrt_xtlv_enab(qdev, "twt", WL_TWT_CMD_ENAB, &twt);
		ok_he = !bdrt_xtlv_enab(qdev, "he", WL_HE_CMD_ENAB, &he);
		ok_eht = !bdrt_xtlv_enab(qdev, "eht", WL_EHT_CMD_ENAB, &eht);
		ok_dtim = !bdrt_iovar_int(qdev, "bcn_li_dtim", &dtim_li);
		ok_bcn = !bdrt_iovar_int(qdev, "bcn_li_bcn", &bcn_li);
		ok_psp = !bdrt_iovar_int(qdev, "pspretend_retry_limit", &psp);
		ok_pktc = !bdrt_iovar_int(qdev, "pktc", &pktc);
		ok_fc = !bdrt_iovar_int(qdev, "fcache", &fcache);
	}

	char s_fb[16], s_txbf[16], s_bfe[16], s_bfr[16], s_imp[16], s_mu[16];
	char s_ampdu[16], s_amsdu[16], s_atf[16], s_taf[16], s_twt[16], s_he[16], s_eht[16];
	char s_dtim[16], s_bcn[16], s_psp[16], s_pktc[16], s_fc[16];
	bdrt_fmt_int(s_fb, sizeof(s_fb), ok_fb, fb, 0);
	bdrt_fmt_int(s_txbf, sizeof(s_txbf), ok_txbf, txbf, 0);
	bdrt_fmt_int(s_bfe, sizeof(s_bfe), ok_bfe, bfe, 1);
	bdrt_fmt_int(s_bfr, sizeof(s_bfr), ok_bfr, bfr, 1);
	bdrt_fmt_int(s_imp, sizeof(s_imp), ok_imp, imp, 0);
	bdrt_fmt_int(s_mu, sizeof(s_mu), ok_mu, mu, 1);
	bdrt_fmt_int(s_ampdu, sizeof(s_ampdu), ok_ampdu, ampdu, 0);
	bdrt_fmt_int(s_amsdu, sizeof(s_amsdu), ok_amsdu, amsdu, 0);
	bdrt_fmt_int(s_atf, sizeof(s_atf), ok_atf, atf, 0);
	/* Never send integer GET for "taf_enable" (non-existent) or "taf"
	 * (IOVT_BUFFER minlen=20 expecting wl_taf_define_t); read NVRAM only. */
	char taf_key[24];
	snprintf(taf_key, sizeof(taf_key), "wl%u_taf_enable", u);
	const char *taf_nv = nvram_get(taf_key);
	if (taf_nv && (!strcmp(taf_nv, "0") || !strcmp(taf_nv, "1") || !strcmp(taf_nv, "-1")))
		snprintf(s_taf, sizeof(s_taf), "%s", taf_nv);
	else
		snprintf(s_taf, sizeof(s_taf), "na");
	bdrt_fmt_int(s_twt, sizeof(s_twt), ok_twt, twt, 0);
	bdrt_fmt_int(s_he, sizeof(s_he), ok_he, he, 0);
	bdrt_fmt_int(s_eht, sizeof(s_eht), ok_eht, eht, 0);
	bdrt_fmt_int(s_dtim, sizeof(s_dtim), ok_dtim, dtim_li, 0);
	bdrt_fmt_int(s_bcn, sizeof(s_bcn), ok_bcn, bcn_li, 0);
	bdrt_fmt_int(s_psp, sizeof(s_psp), ok_psp, psp, 0);
	bdrt_fmt_int(s_pktc, sizeof(s_pktc), ok_pktc, pktc, 0);
	bdrt_fmt_int(s_fc, sizeof(s_fc), ok_fc, fcache, 0);

	bdrt_append(b,
		"RADIO_RT unit=%u dev=%s frameburst=%s txbf=%s bfe=%s bfr=%s txbf_imp=%s"
		" mu_features=%s ampdu=%s amsdu=%s atf=%s taf=%s twt=%s he=%s eht=%s"
		" bcn_li_dtim=%s bcn_li_bcn=%s pspretend_retry_limit=%s pktc=%s fcache=%s\n",
		u, qdev, s_fb, s_txbf, s_bfe, s_bfr, s_imp, s_mu, s_ampdu, s_amsdu,
		s_atf, s_taf, s_twt, s_he, s_eht, s_dtim, s_bcn, s_psp, s_pktc, s_fc);
}

static int bdrt_poll(int fd, short events, long long deadline, short *revents_out)
{
	for (;;) {
		long long left = deadline - bdrt_real_mono_ms();
		if (left < 1)
			return 0;
		if (left > DIAG_ACS_TIMEOUT_MS)
			left = DIAG_ACS_TIMEOUT_MS;
		struct pollfd p = { fd, events, 0 };
		int pr = poll(&p, 1, (int)left);
		if (pr < 0 && errno == EINTR)
			continue;
		if (revents_out)
			*revents_out = p.revents;
		return pr;
	}
}

static int bdrt_acs_query_one(const char *dev, long long deadline, char *out, size_t cap,
                              const char **err_out) __attribute__((noinline));
static int bdrt_acs_query_one(const char *dev, long long deadline, char *out, size_t cap,
                              const char **err_out)
{
	struct sockaddr_in addr;
	memset(&addr, 0, sizeof(addr));
	addr.sin_family = AF_INET;
	addr.sin_port = htons((uint16_t)DIAG_ACS_PORT);
	if (inet_pton(AF_INET, DIAG_ACS_HOST, &addr.sin_addr) != 1) {
		*err_out = "bad_host";
		return -1;
	}
	int fd = socket(AF_INET, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
	if (fd < 0) {
		*err_out = "socket";
		return -1;
	}
	int rc = connect(fd, (struct sockaddr *)&addr, sizeof(addr));
	if (rc < 0 && errno != EINPROGRESS) {
		*err_out = errno == ECONNREFUSED ? "refused" : "connect";
		close(fd);
		return -1;
	}
	if (rc < 0) {
		int pr = bdrt_poll(fd, POLLOUT, deadline, NULL);
		if (pr <= 0) {
			*err_out = pr == 0 ? "timeout" : "poll";
			close(fd);
			return -1;
		}
		int soerr = 0;
		socklen_t slen = sizeof(soerr);
		if (getsockopt(fd, SOL_SOCKET, SO_ERROR, &soerr, &slen) || soerr) {
			*err_out = soerr == ECONNREFUSED ? "refused" : "connect";
			close(fd);
			return -1;
		}
	}
	char req[48];
	int rlen = snprintf(req, sizeof(req), "info&ifname=%s", dev);
	if (rlen <= 0 || (size_t)rlen >= sizeof(req)) {
		*err_out = "req";
		close(fd);
		return -1;
	}
	size_t to_send = (size_t)rlen + 1; /* acs_cli2 wire protocol includes trailing NUL */
	size_t sent = 0;
	for (int iter = 0; iter < 8 && sent < to_send; iter++) {
		int pr = bdrt_poll(fd, POLLOUT, deadline, NULL);
		if (pr <= 0) {
			*err_out = pr == 0 ? "timeout" : "poll";
			close(fd);
			return -1;
		}
		ssize_t w = send(fd, req + sent, to_send - sent, MSG_NOSIGNAL);
		if (w < 0 && (errno == EAGAIN || errno == EINTR))
			continue;
		if (w <= 0) {
			*err_out = "send";
			close(fd);
			return -1;
		}
		sent += (size_t)w;
	}
	if (sent < to_send) {
		*err_out = "timeout";
		close(fd);
		return -1;
	}
	/* Real acsd2 blocks reading until client half-closes write side (FIN/EOF),
	 * matching official acs_cli2. */
	if (shutdown(fd, SHUT_WR) < 0) {
		*err_out = "shutdown";
		close(fd);
		return -1;
	}
	char *raw = calloc(1, 1024);
	if (!raw) {
		*err_out = "oom";
		close(fd);
		return -1;
	}
	size_t raw_cap = 1024;
	size_t got = 0;
	int eof = 0;
	for (int iter = 0; iter < 64 && got < raw_cap - 1 && !eof; iter++) {
		short revents = 0;
		int pr = bdrt_poll(fd, POLLIN, deadline, &revents);
		if (pr == 0) {
			if (!got) {
				*err_out = "timeout";
				free(raw);
				close(fd);
				return -1;
			}
			break;
		}
		if (pr < 0) {
			*err_out = "poll";
			free(raw);
			close(fd);
			return -1;
		}
		/* Drain until recv()==0 (EOF) or EAGAIN even when POLLIN|POLLHUP
		 * are set together after acsd2 writes and immediately closes. */
		while (got < raw_cap - 1) {
			ssize_t r = recv(fd, raw + got, raw_cap - 1 - got, 0);
			if (r > 0) {
				got += (size_t)r;
				continue;
			}
			if (r == 0) {
				eof = 1;
				break;
			}
			if (errno == EINTR)
				continue;
			if (errno == EAGAIN || errno == EWOULDBLOCK) {
				if (revents & (POLLHUP | POLLERR))
					eof = 1;
				break;
			}
			eof = 1;
			break;
		}
	}
	close(fd);
	if (!got) {
		free(raw);
		*err_out = "empty";
		return -1;
	}
	size_t n = 0;
	int space = 1;
	for (size_t i = 0; i < got && n + 1 < cap; i++) {
		unsigned char c = (unsigned char)raw[i];
		if (c == 0)
			break;
		if (c == ' ' || c == '\t' || c == '\r' || c == '\n') {
			if (!space) {
				out[n++] = ' ';
				space = 1;
			}
		} else if (c >= 0x20 && c <= 0x7e) {
			out[n++] = (char)c;
			space = 0;
		}
	}
	free(raw);
	while (n && out[n - 1] == ' ')
		n--;
	out[n] = 0;
	if (!n) {
		*err_out = "empty";
		return -1;
	}
	return 0;
}

static void bdrt_acs(struct bdrt_buf *b) __attribute__((noinline));
static void bdrt_acs(struct bdrt_buf *b)
{
	if (DIAG_ACS_PORT <= 0) {
		bdrt_append(b, "ACS_RT unavailable=disabled\n");
		return;
	}
	/* Real acsd2 returns all radio slots in a single TCP :5916 "info" reply.
	 * Perform one connection with first-radio ifname + SHUT_WR to avoid
	 * 3x duplicate TCP handshakes and ~430 B of redundant output. */
	long long deadline = bdrt_real_mono_ms() + DIAG_ACS_TIMEOUT_MS;
	char dev[16];
	size_t text_cap = 1024;
	char *text = calloc(1, text_cap);
	if (!text) {
		bdrt_append(b, "ACS_RT unavailable=oom\n");
		return;
	}
	const char *err = "unavailable";
	const char *ifn = nvram_get("wl0_ifname");
	if (ifn && *ifn && strlen(ifn) < sizeof(dev) &&
	    !ifn[strspn(ifn, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")])
		snprintf(dev, sizeof(dev), "%s", ifn);
	else
		snprintf(dev, sizeof(dev), "wl0");
	if (bdrt_acs_query_one(dev, deadline, text, text_cap, &err)) {
		bdrt_append(b, "ACS_RT unavailable=%s\n", err);
		free(text);
		return;
	}
	if (!bdrt_append(b, "ACS_RT %s\n", text)) {
		/* Trim text to fit remaining strict 3 KiB runtime budget. */
		size_t avail = sizeof(b->data) > b->used + 16 ? sizeof(b->data) - b->used - 16 : 0;
		if (avail > 8) {
			if (avail < text_cap)
				text[avail] = 0;
			bdrt_append(b, "ACS_RT %s\n", text);
		}
	}
	free(text);
}

static void bt10_diag_runtime(FILE *out) __attribute__((noinline));
static void bt10_diag_runtime(FILE *out)
{
	if (!out)
		return;
	struct bdrt_buf *buf = calloc(1, sizeof(*buf));
	if (!buf) {
		fputs("PKTFWD wl=na dhd=na\n", out);
		return;
	}
	int acc_dhd = -1, acc_wl = -1;
	int acc_active = bdrt_read_accel_state(&acc_dhd, &acc_wl);
	int pkt_wl = bdrt_infer_pktfwd(DIAG_PKTFWD_WL, "wl_pktfwd", acc_active, acc_wl);
	int pkt_dhd = bdrt_infer_pktfwd(DIAG_PKTFWD_DHD, "dhd_pktfwd", acc_active, acc_dhd);
	char s_wl[16], s_dhd[16];
	bdrt_fmt_int(s_wl, sizeof(s_wl), pkt_wl >= 0, pkt_wl, 0);
	bdrt_fmt_int(s_dhd, sizeof(s_dhd), pkt_dhd >= 0, pkt_dhd, 0);
	bdrt_append(buf, "PKTFWD wl=%s dhd=%s\n", s_wl, s_dhd);
	for (unsigned u = 0; u < 3; u++)
		bdrt_radio(buf, u);
	bdrt_acs(buf);
	if (buf->used)
		fwrite(buf->data, 1, buf->used, out);
	free(buf);
}

#endif
