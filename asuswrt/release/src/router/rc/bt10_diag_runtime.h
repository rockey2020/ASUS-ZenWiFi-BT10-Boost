#ifndef BT10_DIAG_RUNTIME_H
#define BT10_DIAG_RUNTIME_H
/* Static GET-only wireless driver runtime snapshot (PKTFWD, RADIO_RT, ACS_RT).
 * Emits once per side (CAP / RE), strictly bounded to <= 3072 bytes, non-blocking
 * ACS query (<= 150 ms total), and never marks a diagnostic report partial. */
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <poll.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#ifndef DIAG_PKTFWD_WL
#define DIAG_PKTFWD_WL "/proc/pktfwd_wl/enable"
#endif
#ifndef DIAG_PKTFWD_DHD
#define DIAG_PKTFWD_DHD "/proc/pktfwd_dhd/enable"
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

static int bdrt_read_proc_int(const char *path)
{
	FILE *f = fopen(path, "r");
	int v = -1;
	if (f) {
		if (fscanf(f, "%d", &v) != 1)
			v = -1;
		fclose(f);
	}
	return v;
}

static int bdrt_iovar_int(char *dev, char *primary, char *fallback, int *out_val)
{
	int v = 0;
	if (!wl_iovar_getint(dev, primary, &v)) {
		*out_val = v;
		return 0;
	}
	if (fallback && !wl_iovar_getint(dev, fallback, &v)) {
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

static void bdrt_radio(struct bdrt_buf *b, unsigned u)
{
	char dev[16];
	snprintf(dev, sizeof(dev), "wl%u", u);
	int fb = 0, txbf = 0, bfe = 0, bfr = 0, imp = 0, mu = 0;
	int ampdu = 0, amsdu = 0, atf = 0, taf = 0, twt = 0, he = 0, eht = 0;
	int dtim_li = 0, bcn_li = 0, psp = 0, pktc = 0, fcache = 0;

	int ok_fb = !wl_ioctl(dev, WLC_GET_FAKEFRAG, &fb, (int)sizeof(fb));
	int ok_txbf = !bdrt_iovar_int(dev, "txbf", NULL, &txbf);
	int ok_bfe = !bdrt_iovar_int(dev, "txbf_bfe_cap", NULL, &bfe);
	int ok_bfr = !bdrt_iovar_int(dev, "txbf_bfr_cap", NULL, &bfr);
	int ok_imp = !bdrt_iovar_int(dev, "txbf_imp", NULL, &imp);
	int ok_mu = !bdrt_iovar_int(dev, "mu_features", NULL, &mu);
	int ok_ampdu = !bdrt_iovar_int(dev, "ampdu", NULL, &ampdu);
	int ok_amsdu = !bdrt_iovar_int(dev, "amsdu", NULL, &amsdu);
	int ok_atf = !bdrt_iovar_int(dev, "atf", "ampdu_atf_us", &atf);
	int ok_taf = !bdrt_iovar_int(dev, "taf_enable", "taf", &taf);
	int ok_twt = !bdrt_xtlv_enab(dev, "twt", WL_TWT_CMD_ENAB, &twt);
	int ok_he = !bdrt_xtlv_enab(dev, "he", WL_HE_CMD_ENAB, &he);
	int ok_eht = !bdrt_xtlv_enab(dev, "eht", WL_EHT_CMD_ENAB, &eht);
	int ok_dtim = !bdrt_iovar_int(dev, "bcn_li_dtim", NULL, &dtim_li);
	int ok_bcn = !bdrt_iovar_int(dev, "bcn_li_bcn", NULL, &bcn_li);
	int ok_psp = !bdrt_iovar_int(dev, "pspretend_retry_limit", NULL, &psp);
	int ok_pktc = !bdrt_iovar_int(dev, "pktc", NULL, &pktc);
	int ok_fc = !bdrt_iovar_int(dev, "fcache", NULL, &fcache);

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
	bdrt_fmt_int(s_taf, sizeof(s_taf), ok_taf, taf, 0);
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
		u, dev, s_fb, s_txbf, s_bfe, s_bfr, s_imp, s_mu, s_ampdu, s_amsdu,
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
	char raw[768];
	size_t got = 0;
	int eof = 0;
	for (int iter = 0; iter < 64 && got < sizeof(raw) - 1 && !eof; iter++) {
		short revents = 0;
		int pr = bdrt_poll(fd, POLLIN, deadline, &revents);
		if (pr == 0) {
			if (!got) {
				*err_out = "timeout";
				close(fd);
				return -1;
			}
			break;
		}
		if (pr < 0) {
			*err_out = "poll";
			close(fd);
			return -1;
		}
		/* Drain until recv()==0 (EOF) or EAGAIN even when POLLIN|POLLHUP
		 * are set together after acsd2 writes and immediately closes. */
		while (got < sizeof(raw) - 1) {
			ssize_t r = recv(fd, raw + got, sizeof(raw) - 1 - got, 0);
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
	while (n && out[n - 1] == ' ')
		n--;
	out[n] = 0;
	if (!n) {
		*err_out = "empty";
		return -1;
	}
	return 0;
}

static void bdrt_acs(struct bdrt_buf *b)
{
	if (DIAG_ACS_PORT <= 0) {
		bdrt_append(b, "ACS_RT unavailable=disabled\n");
		return;
	}
	long long deadline = bdrt_real_mono_ms() + DIAG_ACS_TIMEOUT_MS;
	for (unsigned u = 0; u < 3; u++) {
		char key[24], dev[16], text[512];
		const char *err = "unavailable";
		snprintf(key, sizeof(key), "wl%u_ifname", u);
		const char *ifn = nvram_get(key);
		if (ifn && *ifn && strlen(ifn) < sizeof(dev) &&
		    !ifn[strspn(ifn, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")])
			snprintf(dev, sizeof(dev), "%s", ifn);
		else
			snprintf(dev, sizeof(dev), "wl%u", u);
		if (bdrt_acs_query_one(dev, deadline, text, sizeof(text), &err)) {
			bdrt_append(b, "ACS_RT dev=%s unavailable=%s\n", dev, err);
			if (!strcmp(err, "refused") || !strcmp(err, "timeout") || !strcmp(err, "bad_host"))
				break;
			continue;
		}
		if (!bdrt_append(b, "ACS_RT dev=%s %s\n", dev, text)) {
			/* Trim text to fit remaining strict 3 KiB runtime budget. */
			size_t avail = sizeof(b->data) > b->used + 32 ? sizeof(b->data) - b->used - 32 : 0;
			if (avail > 8) {
				if (avail < sizeof(text))
					text[avail] = 0;
				bdrt_append(b, "ACS_RT dev=%s %s\n", dev, text);
			}
			break;
		}
	}
}

static void bt10_diag_runtime(FILE *out)
{
	struct bdrt_buf buf;
	if (!out)
		return;
	buf.used = 0;
	buf.data[0] = 0;
	bdrt_append(&buf, "PKTFWD wl=%d dhd=%d\n",
		bdrt_read_proc_int(DIAG_PKTFWD_WL),
		bdrt_read_proc_int(DIAG_PKTFWD_DHD));
	for (unsigned u = 0; u < 3; u++)
		bdrt_radio(&buf, u);
	bdrt_acs(&buf);
	if (buf.used)
		fwrite(buf.data, 1, buf.used, out);
}

#endif
