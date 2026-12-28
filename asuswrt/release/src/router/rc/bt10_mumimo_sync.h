#ifndef BT10_MUMIMO_SYNC_H
#define BT10_MUMIMO_SYNC_H

/* Shared CAP-side MU-MIMO sync helpers for rc (zero-fork steady-state check)
 * and bt10-diag (--sync-mumimo async worker). Preserves independent
 * (wl<u>_ofdma, wl<u>_mumimo) semantics and enumerates radios dynamically. */

#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/file.h>
#include <sys/shm.h>
#include <sys/stat.h>
#include <sys/sysinfo.h>
#include <time.h>
#include <unistd.h>
#include "../shared/bt10_probe.h"

#ifndef BT10_MUMIMO_STATE_FILE
#define BT10_MUMIMO_STATE_FILE "/var/run/bt10-mumimo-sync.state"
#endif
#ifndef BT10_MUMIMO_LOCK_FILE
#define BT10_MUMIMO_LOCK_FILE "/var/run/bt10-mumimo-sync.lock"
#endif
#ifndef BT10_MUMIMO_DIRTY_FILE
#define BT10_MUMIMO_DIRTY_FILE "/var/run/bt10-mumimo-sync.dirty"
#endif
#ifndef BT10_MUMIMO_CFG_LOCK
#define BT10_MUMIMO_CFG_LOCK "/var/lock/" CFG_FILE_LOCK ".lock"
#endif
#ifndef BT10_MUMIMO_BACKOFF_SEC
#define BT10_MUMIMO_BACKOFF_SEC 120LL
#endif
#ifndef BT10_MUMIMO_PASS_BUDGET_MS
#define BT10_MUMIMO_PASS_BUDGET_MS 32000LL
#endif
#ifndef BT10_MUMIMO_MAX_UNITS
#define BT10_MUMIMO_MAX_UNITS 16
#endif

struct bt10_mu_node {
	char mac[18];
	char ip_str[16];
	uint32_t ip; /* network byte order */
	char fwver[FWVER_LEN];
};

struct bt10_mu_state_entry {
	char mac[18];
	char ip_str[16];
	char fwver[FWVER_LEN];
	int ok;
	long long mono_s;
};

struct bt10_mu_state {
	char spec[192];
	struct bt10_mu_state_entry entries[CFG_CLIENT_NUM];
	int count;
};

static long long bt10_mu_mono_sec(void) __attribute__((noinline, unused));
static long long bt10_mu_mono_sec(void)
{
	struct timespec ts;
	return clock_gettime(CLOCK_MONOTONIC, &ts) ? 0 : (long long)ts.tv_sec;
}

static long long bt10_mu_mono_ms(void) __attribute__((noinline, unused));
static long long bt10_mu_mono_ms(void)
{
	struct timespec ts;
	return clock_gettime(CLOCK_MONOTONIC, &ts) ? 0 :
	       (long long)ts.tv_sec * 1000LL + (long long)(ts.tv_nsec / 1000000L);
}

static long long bt10_mu_uptime_sec(void) __attribute__((noinline, unused));
static long long bt10_mu_uptime_sec(void)
{
	struct sysinfo si;
	return sysinfo(&si) ? bt10_mu_mono_sec() : (long long)si.uptime;
}

static const char *bt10_mu_nv(const char *k) __attribute__((unused));
static const char *bt10_mu_nv(const char *k)
{
	const char *v = nvram_get(k);
	return v ? v : "";
}

static int bt10_mu_parse_uint(const char *s, int max_val) __attribute__((noinline, unused));
static int bt10_mu_parse_uint(const char *s, int max_val)
{
	int v = 0;
	if (!s || !*s)
		return -1;
	for (const char *p = s; *p; p++) {
		if (*p < '0' || *p > '9')
			return -1;
		v = v * 10 + (*p - '0');
		if (v > max_val)
			return -1;
	}
	return v;
}

static int bt10_mu_unit_from_ifname(const char *tok) __attribute__((noinline, unused));
static int bt10_mu_unit_from_ifname(const char *tok)
{
	if (!tok || !*tok)
		return -1;
	if (!strncmp(tok, "wl", 2) && tok[2] >= '0' && tok[2] <= '9') {
		int u = 0;
		const char *p = tok + 2;
		while (*p >= '0' && *p <= '9') {
			u = u * 10 + (*p - '0');
			if (u >= BT10_MUMIMO_MAX_UNITS)
				return -1;
			p++;
		}
		if (*p == '.') {
			p++;
			if (*p < '0' || *p > '9')
				return -1;
			while (*p >= '0' && *p <= '9')
				p++;
		}
		return *p == '\0' ? u : -1;
	}
	for (int u = 0; u < BT10_MUMIMO_MAX_UNITS; u++) {
		char key[24];
		snprintf(key, sizeof(key), "wl%d_ifname", u);
		const char *ifn = bt10_mu_nv(key);
		if (*ifn && !strcmp(ifn, tok))
			return u;
	}
	return -1;
}

/* Only CAP mode (re_mode == 0 && (sw_mode == ROUTER || sw_mode == AP non-PSTA))
 * with valid AiMesh credentials may synchronize MU-MIMO to REs. */
static int bt10_mu_cap_eligible(void) __attribute__((noinline, unused));
static int bt10_mu_cap_eligible(void)
{
	if (!strcmp(bt10_mu_nv("re_mode"), "1"))
		return 0;
	if (!strcmp(bt10_mu_nv("no_service"), "1"))
		return 0;
	if (!strcmp(bt10_mu_nv("restore_defaults"), "1"))
		return 0;
	const char *sw = bt10_mu_nv("sw_mode");
	if (strcmp(sw, "1") != 0) {
		if (strcmp(sw, "3") != 0)
			return 0;
		if (!strcmp(bt10_mu_nv("wlc_psta"), "1"))
			return 0;
	}
	const char *g = bt10_mu_nv("cfg_group");
	if (!*g || strlen(g) > 32)
		return 0;
	const char *k = bt10_mu_nv("cfg_key");
	size_t kl = strlen(k);
	if (kl < 16 || kl > 64)
		return 0;
	int all_same = 1;
	for (size_t i = 1; i < kl; i++) {
		if (k[i] != k[0]) {
			all_same = 0;
			break;
		}
	}
	return !all_same;
}

/* Dynamically enumerate CAP radios from wl_ifnames (fallback probing wl<u>_nband)
 * and build canonical ascending spec "<u0>:<nband0>=<0|1>,<u1>:<nband1>=<0|1>,...".
 * Never infers mumimo from ofdma; strictly reads each band's wl<u>_mumimo. */
static int bt10_mu_build_cap_spec(char *out, size_t cap) __attribute__((noinline, unused));
static int bt10_mu_build_cap_spec(char *out, size_t cap)
{
	uint32_t seen = 0;
	int count = 0;
	if (!out || cap < 8)
		return 0;
	out[0] = 0;

	const char *list = bt10_mu_nv("wl_ifnames");
	const char *p = list;
	while (p && *p) {
		while (*p == ' ' || *p == '\t' || *p == '\r' || *p == '\n')
			p++;
		if (!*p)
			break;
		const char *end = p;
		while (*end && *end != ' ' && *end != '\t' && *end != '\r' && *end != '\n')
			end++;
		size_t tlen = (size_t)(end - p);
		if (tlen > 0 && tlen < 32) {
			char tok[32];
			memcpy(tok, p, tlen);
			tok[tlen] = 0;
			int u = bt10_mu_unit_from_ifname(tok);
			if (u >= 0 && u < BT10_MUMIMO_MAX_UNITS)
				seen |= (1U << (unsigned)u);
		}
		p = end;
	}

	if (!seen) {
		for (int u = 0; u < BT10_MUMIMO_MAX_UNITS; u++) {
			char key[24];
			snprintf(key, sizeof(key), "wl%d_nband", u);
			if (bt10_mu_parse_uint(bt10_mu_nv(key), 15) >= 0)
				seen |= (1U << (unsigned)u);
		}
	}

	size_t used = 0;
	for (int u = 0; u < BT10_MUMIMO_MAX_UNITS; u++) {
		if (!(seen & (1U << (unsigned)u)))
			continue;
		char key[32];
		snprintf(key, sizeof(key), "wl%d_nband", u);
		int nband = bt10_mu_parse_uint(bt10_mu_nv(key), 15);
		if (nband < 0)
			continue;
		snprintf(key, sizeof(key), "wl%d_mumimo", u);
		const char *mu = bt10_mu_nv(key);
		if (strcmp(mu, "0") != 0 && strcmp(mu, "1") != 0)
			continue;
		int n = snprintf(out + used, cap - used, "%s%d:%d=%s",
				 count ? "," : "", u, nband, mu);
		if (n <= 0 || (size_t)n >= cap - used) {
			out[0] = 0;
			return 0;
		}
		used += (size_t)n;
		count++;
	}
	return count;
}

static void bt10_mu_sanitize_fwver(const char *raw, size_t max_in, char out[FWVER_LEN])
	__attribute__((noinline, unused));
static void bt10_mu_sanitize_fwver(const char *raw, size_t max_in, char out[FWVER_LEN])
{
	size_t len = raw ? strnlen(raw, max_in) : 0;
	size_t k = 0;
	for (size_t i = 0; i < len && k + 1 < FWVER_LEN; i++) {
		unsigned char c = (unsigned char)raw[i];
		if ((c >= 'A' && c <= 'Z') || (c >= 'a' && c <= 'z') ||
		    (c >= '0' && c <= '9') || c == '.' || c == '-' || c == '_' || c == '+')
			out[k++] = (char)c;
	}
	if (!k) {
		out[0] = '-';
		out[1] = 0;
	} else {
		out[k] = 0;
	}
}

static int bt10_mu_collect_online_res(struct bt10_mu_node *nodes, int max_nodes)
	__attribute__((noinline, unused));
static int bt10_mu_collect_online_res(struct bt10_mu_node *nodes, int max_nodes)
{
	struct flock lock = { .l_type = F_RDLCK, .l_whence = SEEK_SET };
	struct shmid_ds st;
	int fd, id, n = 0;
	long long now = bt10_mu_uptime_sec();
	if (!nodes || max_nodes <= 0)
		return -1;
	fd = open(BT10_MUMIMO_CFG_LOCK, O_RDONLY | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0)
		return -1;
	if (fcntl(fd, F_SETLK, &lock) != 0) {
		close(fd);
		return -1;
	}
	id = shmget(KEY_SHM_CFG, sizeof(CM_CLIENT_TABLE), 0);
	if (id < 0 || shmctl(id, IPC_STAT, &st) != 0 || st.shm_segsz != sizeof(CM_CLIENT_TABLE)) {
		close(fd);
		return -1;
	}
	CM_CLIENT_TABLE *c = shmat(id, NULL, SHM_RDONLY);
	if (c == (void *)-1) {
		close(fd);
		return -1;
	}
	if (c->count < 0 || c->count > CFG_CLIENT_NUM) {
		shmdt(c);
		close(fd);
		return -1;
	}
	if (c->count >= 2) {
		for (int i = 1; i < c->count && n < max_nodes; i++) {
			if (c->reportStartTime[i] <= 0 ||
			    c->reportStartTime[i] > now ||
			    (now - c->reportStartTime[i]) >= OFFLINE_THRESHOLD)
				continue;
			if (!memcmp(c->realMacAddr[i], c->realMacAddr[0], 6))
				continue;
			char raw_mac[18], norm_mac[18];
			snprintf(raw_mac, sizeof(raw_mac),
				 "%02X:%02X:%02X:%02X:%02X:%02X",
				 c->realMacAddr[i][0], c->realMacAddr[i][1],
				 c->realMacAddr[i][2], c->realMacAddr[i][3],
				 c->realMacAddr[i][4], c->realMacAddr[i][5]);
			if (!bt10_probe_mac(raw_mac, norm_mac))
				continue;
			uint32_t ip = 0;
			memcpy(&ip, c->ipAddr[i], 4);
			if (!bt10_private_ip(ntohl(ip)))
				continue;
			int dup = 0;
			for (int j = 0; j < c->count; j++) {
				if (j == i)
					continue;
				if (!memcmp(c->ipAddr[i], c->ipAddr[j], 4) ||
				    !memcmp(c->realMacAddr[i], c->realMacAddr[j], 6)) {
					dup = 1;
					break;
				}
			}
			if (dup)
				continue;
			struct bt10_mu_node *dst = &nodes[n];
			memset(dst, 0, sizeof(*dst));
			memcpy(dst->mac, norm_mac, 18);
			dst->ip = ip;
			if (!inet_ntop(AF_INET, &ip, dst->ip_str, sizeof(dst->ip_str)))
				continue;
			bt10_mu_sanitize_fwver(c->fwVer[i], sizeof(c->fwVer[i]), dst->fwver);
			n++;
		}
	}
	shmdt(c);
	close(fd);
	return n;
}

static int bt10_mu_load_state(struct bt10_mu_state *st) __attribute__((noinline, unused));
static int bt10_mu_load_state(struct bt10_mu_state *st)
{
	struct stat sb;
	int fd;
	FILE *f;
	char line[256];
	memset(st, 0, sizeof(*st));
	fd = open(BT10_MUMIMO_STATE_FILE, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
	if (fd < 0)
		return 0;
	if (fstat(fd, &sb) || !S_ISREG(sb.st_mode) ||
#ifndef BT10_MUMIMO_TEST
	    sb.st_uid != 0 ||
#endif
	    (sb.st_mode & 0077) || sb.st_size <= 0 || sb.st_size > 4096) {
		close(fd);
		return 0;
	}
	f = fdopen(fd, "r");
	if (!f) {
		close(fd);
		return 0;
	}
	if (!fgets(line, sizeof(line), f) || strncmp(line, "spec=", 5) != 0) {
		fclose(f);
		return 0;
	}
	size_t slen = strcspn(line + 5, "\r\n");
	if (!slen || slen >= sizeof(st->spec)) {
		fclose(f);
		return 0;
	}
	memcpy(st->spec, line + 5, slen);
	st->spec[slen] = 0;

	while (st->count < CFG_CLIENT_NUM && fgets(line, sizeof(line), f)) {
		char mac[24], ip[24], fw[FWVER_LEN], status[16];
		long long ts = 0;
		if (sscanf(line, "node %23s %23s %64s %15s %lld", mac, ip, fw, status, &ts) != 5)
			continue;
		if (ts < 0)
			continue;
		char norm_mac[18];
		if (!bt10_probe_mac(mac, norm_mac))
			continue;
		if (strcmp(status, "ok") != 0 && strcmp(status, "backoff") != 0)
			continue;
		if (strlen(ip) >= sizeof(st->entries[0].ip_str) || strlen(fw) >= sizeof(st->entries[0].fwver))
			continue;
		struct bt10_mu_state_entry *e = &st->entries[st->count++];
		memcpy(e->mac, norm_mac, 18);
		snprintf(e->ip_str, sizeof(e->ip_str), "%.15s", ip);
		snprintf(e->fwver, sizeof(e->fwver), "%.64s", fw);
		e->ok = (strcmp(status, "ok") == 0);
		e->mono_s = ts;
	}
	fclose(f);
	return 1;
}

static int bt10_mu_save_state(const struct bt10_mu_state *st) __attribute__((noinline, unused));
static int bt10_mu_save_state(const struct bt10_mu_state *st)
{
	char tmpl[160];
	int fd;
	FILE *f;
	if (!st || !st->spec[0])
		return 0;
	if (snprintf(tmpl, sizeof(tmpl), "%s.XXXXXX", BT10_MUMIMO_STATE_FILE) >= (int)sizeof(tmpl))
		return 0;
	fd = mkstemp(tmpl);
	if (fd < 0)
		return 0;
	if (fchmod(fd, 0600) != 0) {
		close(fd);
		unlink(tmpl);
		return 0;
	}
	f = fdopen(fd, "w");
	if (!f) {
		close(fd);
		unlink(tmpl);
		return 0;
	}
	int err = fprintf(f, "spec=%s\n", st->spec) < 0;
	for (int i = 0; !err && i < st->count && i < CFG_CLIENT_NUM; i++) {
		const struct bt10_mu_state_entry *e = &st->entries[i];
		if (fprintf(f, "node %s %s %s %s %lld\n",
			    e->mac, e->ip_str, e->fwver,
			    e->ok ? "ok" : "backoff", e->mono_s) < 0)
			err = 1;
	}
	if (fflush(f) != 0 || ferror(f))
		err = 1;
	if (fclose(f) != 0)
		err = 1;
	if (err || rename(tmpl, BT10_MUMIMO_STATE_FILE) != 0) {
		unlink(tmpl);
		return 0;
	}
	return 1;
}

static int bt10_mu_entry_fresh(const struct bt10_mu_state *st, const char *spec,
			       const struct bt10_mu_node *node, long long now_s,
			       int *out_ok, long long *out_ts)
	__attribute__((noinline, unused));
static int bt10_mu_entry_fresh(const struct bt10_mu_state *st, const char *spec,
			       const struct bt10_mu_node *node, long long now_s,
			       int *out_ok, long long *out_ts)
{
	if (!st || !spec || !node || strcmp(st->spec, spec) != 0)
		return 0;
	for (int i = 0; i < st->count && i < CFG_CLIENT_NUM; i++) {
		const struct bt10_mu_state_entry *e = &st->entries[i];
		if (strcmp(e->mac, node->mac) != 0)
			continue;
		if (strcmp(e->ip_str, node->ip_str) != 0 || strcmp(e->fwver, node->fwver) != 0)
			return 0;
		if (e->mono_s < 0)
			return 0;
		if (out_ok)
			*out_ok = e->ok;
		if (out_ts)
			*out_ts = e->mono_s;
		if (e->ok)
			return 1;
		return (e->mono_s >= 0 && now_s >= e->mono_s &&
			(uint64_t)(now_s - e->mono_s) < (uint64_t)BT10_MUMIMO_BACKOFF_SEC) ? 1 : 0;
	}
	return 0;
}

/* Pure read-only steady-state check: returns 1 if any online RE needs sync, 0
 * if all online REs are already fresh in the state cache (zero-write, zero-fork
 * fast path). Never writes or unlinks BT10_MUMIMO_STATE_FILE; sets *has_stale_out
 * if departed RE entries remain for locked pruning. */
static int bt10_mu_state_needs_sync(const char *spec, const struct bt10_mu_node *nodes,
				    int n_nodes, long long now_s, int *has_stale_out)
	__attribute__((noinline, unused));
static int bt10_mu_state_needs_sync(const char *spec, const struct bt10_mu_node *nodes,
				    int n_nodes, long long now_s, int *has_stale_out)
{
	if (has_stale_out)
		*has_stale_out = 0;
	if (n_nodes <= 0)
		return 0;
	struct bt10_mu_state *st = calloc(1, sizeof(*st));
	if (!st)
		return 1;
	int loaded = bt10_mu_load_state(st);
	if (!loaded || strcmp(st->spec, spec) != 0) {
		free(st);
		return 1;
	}
	for (int i = 0; i < n_nodes; i++) {
		if (!bt10_mu_entry_fresh(st, spec, &nodes[i], now_s, NULL, NULL)) {
			free(st);
			return 1;
		}
	}
	if (has_stale_out && st->count > n_nodes) {
		for (int i = 0; i < st->count; i++) {
			int online = 0;
			for (int j = 0; j < n_nodes; j++) {
				if (!strcmp(st->entries[i].mac, nodes[j].mac)) {
					online = 1;
					break;
				}
			}
			if (!online) {
				*has_stale_out = 1;
				break;
			}
		}
	}
	free(st);
	return 0;
}

/* Prune departed REs from BT10_MUMIMO_STATE_FILE. Caller MUST hold
 * flock(LOCK_EX) on BT10_MUMIMO_LOCK_FILE. */
static void bt10_mu_prune_state_under_lock(const char *spec, const struct bt10_mu_node *nodes,
					   int n_nodes)
	__attribute__((noinline, unused));
static void bt10_mu_prune_state_under_lock(const char *spec, const struct bt10_mu_node *nodes,
					   int n_nodes)
{
	if (!spec || !*spec || !nodes || n_nodes <= 0)
		return;
	struct bt10_mu_state *st = calloc(1, sizeof(*st));
	struct bt10_mu_state *pruned = calloc(1, sizeof(*pruned));
	if (!st || !pruned) {
		free(st);
		free(pruned);
		return;
	}
	if (bt10_mu_load_state(st) && strcmp(st->spec, spec) == 0 && st->count > n_nodes) {
		snprintf(pruned->spec, sizeof(pruned->spec), "%s", st->spec);
		for (int i = 0; i < st->count && pruned->count < CFG_CLIENT_NUM; i++) {
			int online = 0;
			for (int j = 0; j < n_nodes; j++) {
				if (!strcmp(st->entries[i].mac, nodes[j].mac)) {
					online = 1;
					break;
				}
			}
			if (online)
				pruned->entries[pruned->count++] = st->entries[i];
		}
		if (pruned->count < st->count)
			bt10_mu_save_state(pruned);
	}
	free(st);
	free(pruned);
}

#endif
