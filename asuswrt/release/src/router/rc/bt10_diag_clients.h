#ifndef BT10_DIAG_CLIENTS_H
#define BT10_DIAG_CLIENTS_H
/* Universal GET-only front-haul wireless client snapshot for CAP and RE.
 * Primary source is the NVRAM AP whitelist (wl_ifnames + wl[0-2]_ifname +
 * wl[0-2]_vifs, falling back to DIAG_SYS_NET only when unpopulated), filtered
 * by four-layer AP gating: (1) NVRAM radio/role/bss_enabled/RE-scoped sta_phy_ifnames,
 * (2) sysfs IFF_UP, (3) SIOCETHTOOL wl/dhd driver check, and (4) runtime radio
 * WLC_GET_UP == 1, "ap" == 1, and per-VIF "bss" (idx = -1) == 1. Excludes
 * backhaul STAs generically via WDS/DWDS/MAP flags and node MLDs, and never
 * marks a diagnostic report partial. */
#include <ctype.h>
#include <dirent.h>
#include <errno.h>
#include <stdarg.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef DIAG_SYS_NET
#define DIAG_SYS_NET "/sys/class/net"
#endif

#ifndef WL_STA_WDS
#define WL_STA_WDS 0x00000040u
#endif
#ifndef WL_STA_DWDS
#define WL_STA_DWDS 0x02000000u
#endif
#ifndef WL_STA_MAP
#define WL_STA_MAP 0x04000000u
#endif
#define BDC_BH_FLAGS (WL_STA_WDS | WL_STA_DWDS | WL_STA_MAP)

#define BDC_MAX_IFACES 48
#define BDC_MAX_SNAP 128
#define BDC_R1_MAX_LINES 64
#define BDC_R1_MAX_BYTES 15360
#define BDC_R3_MAX_LINES 32
#define BDC_R3_MAX_BYTES 5120
#define BDC_ASSOC_CAP 512

struct bdc_iface {
	char dev[16];
	char bridge[16];
	int unit;
	int bss;
};

struct bdc_entry {
	char dev[16];
	char bridge[16];
	int unit;
	int bss;
	bdr_mac ea;
	bdr_mac peer_mld;
	int has_mld;
	int rssi;
	int nf;
	int ps;
	int apsd;
	uint16_t aid;
	uint32_t in_s;
	uint32_t idle_s;
	uint32_t tx_phy;
	uint32_t rx_phy;
	uint32_t tx_ok;
	uint32_t tx_ret;
	uint32_t tx_exh;
	uint32_t rx_pkts;
	uint64_t tx_bytes;
	uint64_t rx_bytes;
	long long stamp_ms;
};

struct bdc_delta_row {
	const struct bdc_entry *cur;
	long long dt_ms;
	uint64_t dtx_b;
	uint64_t drx_b;
	uint32_t dtx_ok;
	uint32_t dtx_ret;
	uint32_t dtx_exh;
	uint32_t drx_pkts;
};

struct bdc_state {
	struct bdc_entry r1[BDC_MAX_SNAP];
	unsigned n_r1;
	int r1_capped;
	long long r1_ms;
};

static int bdc_parse_wl_name(const char *name, int *unit, int *bss)
{
	if (!name || strncmp(name, "wl", 2) || name[2] < '0' || name[2] > '2')
		return 0;
	*unit = name[2] - '0';
	if (!name[3]) {
		*bss = 0;
		return 1;
	}
	if (name[3] != '.' || name[4] < '1' || name[4] > '9')
		return 0;
	unsigned long v = 0;
	for (const char *p = name + 4; *p; p++) {
		if (*p < '0' || *p > '9')
			return 0;
		v = v * 10 + (unsigned long)(*p - '0');
		if (v > 31)
			return 0;
	}
	*bss = (int)v;
	return 1;
}

static int bdc_cmp_iface(const void *a, const void *b)
{
	const struct bdc_iface *ia = a, *ib = b;
	if (ia->unit != ib->unit)
		return ia->unit - ib->unit;
	return ia->bss - ib->bss;
}

static int bdc_cmp_delta(const void *a, const void *b)
{
	const struct bdc_delta_row *da = a, *db = b;
	uint64_t ta = da->dtx_b + da->drx_b;
	uint64_t tb = db->dtx_b + db->drx_b;
	if (tb != ta)
		return tb > ta ? 1 : -1;
	uint64_t pa = (uint64_t)da->dtx_ok + da->dtx_ret + da->dtx_exh + da->drx_pkts;
	uint64_t pb = (uint64_t)db->dtx_ok + db->dtx_ret + db->dtx_exh + db->drx_pkts;
	if (pb != pa)
		return pb > pa ? 1 : -1;
	return memcmp(da->cur->ea.octet, db->cur->ea.octet, 6);
}

static void bdc_read_bridge(const char *dev, char out[16])
{
	char path[160], link[160];
	ssize_t n;
	snprintf(path, sizeof(path), DIAG_SYS_NET "/%.15s/master", dev);
	n = readlink(path, link, sizeof(link) - 1);
	if (n <= 0) {
		strcpy(out, "-");
		return;
	}
	if ((size_t)n >= sizeof(link))
		n = (ssize_t)(sizeof(link) - 1);
	link[n] = 0;
	const char *base = strrchr(link, '/');
	base = base ? base + 1 : link;
	if (!*base || strlen(base) >= 16 ||
	    base[strspn(base, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.-")]) {
		strcpy(out, "-");
		return;
	}
	strcpy(out, base);
}

static int bdc_nvram_has_token(const char *key, const char *dev)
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

static int bdc_nvram_ap_allowed(const char *dev)
{
	int u = 0, s = 0;
	if (!bdc_parse_wl_name(dev, &u, &s))
		return 0;
	char key[32];
	snprintf(key, sizeof(key), "wl%d_radio", u);
	const char *radio = nvram_get(key);
	if (radio && !strcmp(radio, "0"))
		return 0;
	snprintf(key, sizeof(key), "%.15s_bss_enabled", dev);
	const char *en = nvram_get(key);
	if (en && !strcmp(en, "0"))
		return 0;
	snprintf(key, sizeof(key), "%.15s_mode", dev);
	const char *mode = nvram_get(key);
	if (mode && (!strcmp(mode, "sta") || !strcmp(mode, "wet") ||
	             !strcmp(mode, "psta") || !strcmp(mode, "psr") ||
	             !strcmp(mode, "wds")))
		return 0;
	/* BT10 populates sta_phy_ifnames="wl2 wl1 wl0" even in CAP/AP mode;
	 * only treat it as a STA exclusion when re_mode == "1" AND <dev>_mode
	 * is not explicitly "ap" (preserving wired-backhaul RE primary APs). */
	const char *re = nvram_get("re_mode");
	if (re && !strcmp(re, "1") && bdc_nvram_has_token("sta_phy_ifnames", dev)) {
		if (!mode || strcmp(mode, "ap") != 0)
			return 0;
	}
	return 1;
}

static void bdc_add_candidate(struct bdc_iface *ifaces, unsigned *n_if,
                              const char *name, unsigned *saw_valid)
{
	int u = 0, b = 0;
	if (!name || strlen(name) >= sizeof(ifaces[0].dev) || !bdc_parse_wl_name(name, &u, &b))
		return;
	if (saw_valid)
		(*saw_valid)++;
	if (!bdc_nvram_ap_allowed(name))
		return;
	for (unsigned i = 0; i < *n_if; i++) {
		if (!strcmp(ifaces[i].dev, name))
			return;
	}
	if (*n_if >= BDC_MAX_IFACES)
		return;
	strcpy(ifaces[*n_if].dev, name);
	ifaces[*n_if].unit = u;
	ifaces[*n_if].bss = b;
	bdc_read_bridge(ifaces[*n_if].dev, ifaces[*n_if].bridge);
	(*n_if)++;
}

static void bdc_add_token_list(struct bdc_iface *ifaces, unsigned *n_if,
                               const char *list, unsigned *saw_valid)
{
	const char *s = list;
	while (s && *s) {
		s += strspn(s, " \t\r\n");
		size_t n = strcspn(s, " \t\r\n");
		if (n > 0 && n < sizeof(ifaces[0].dev)) {
			char tok[16];
			memcpy(tok, s, n);
			tok[n] = 0;
			bdc_add_candidate(ifaces, n_if, tok, saw_valid);
		}
		s += n;
	}
}

static int bdc_iface_is_up(const char *dev)
{
	char path[160], line[64];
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

/* Query operational BSS state for the exact VIF (wlcif) by passing idx = -1;
 * wl_iovar_getint("bss") passes idx = 0 and would always read primary bsscfg[0]. */
static int bt10_wl_bss_is_up(const char *dev)
{
	char ifname[16];
	int32_t idx = -1, bss_up = 0;
	unsigned char bss_buf[16];
	if (!dev || !*dev || strlen(dev) >= sizeof(ifname))
		return 0;
	strcpy(ifname, dev);
	memset(bss_buf, 0, sizeof(bss_buf));
	if (wl_iovar_getbuf(ifname, "bss", &idx, (int)sizeof(idx),
	                    bss_buf, (int)sizeof(bss_buf)) != 0)
		return 0;
	memcpy(&bss_up, bss_buf, sizeof(bss_up));
	return bss_up == 1;
}

/* Unified four-layer AP interface readiness gate shared by bdc_scan(),
 * air(), and direct_client(). */
static int bdc_ap_iface_ready(const char *dev) __attribute__((noinline));
static int bdc_ap_iface_ready(const char *dev)
{
	char ifname[16];
	int up = 0, ap = -1;
	/* Layer 1: strict wl name + NVRAM AP role/bss_enabled/RE sta_phy gate. */
	if (!bdc_nvram_ap_allowed(dev))
		return 0;
	/* Layer 2: sysfs IFF_UP check before any ioctl. */
	if (!bdc_iface_is_up(dev))
		return 0;
	/* Layer 3: SIOCETHTOOL ETHTOOL_GDRVINFO wl/dhd driver check. */
	if (!bt10_wl_drvinfo_ok(dev))
		return 0;
	/* Layer 4: Radio UP + AP mode + per-VIF operational BSS state (idx=-1). */
	snprintf(ifname, sizeof(ifname), "%.15s", dev);
	if (wl_ioctl(ifname, WLC_GET_UP, &up, sizeof(up)) || up != 1)
		return 0;
	if (wl_iovar_getint(ifname, "ap", &ap) || ap != 1)
		return 0;
	if (!bt10_wl_bss_is_up(ifname))
		return 0;
	return 1;
}

static int bdc_mac_excluded(const bdr_mac *a, const unsigned char (*excl)[6], unsigned n_excl)
{
	if (!excl || !n_excl || !bdr_valid(a))
		return 0;
	for (unsigned i = 0; i < n_excl; i++) {
		if (!memcmp(a->octet, excl[i], 6))
			return 1;
	}
	return 0;
}

static int bdc_rssi_of(const sta_info_t *v)
{
	if (v->len >= offsetof(sta_info_t, srssi) + sizeof(v->srssi) &&
	    v->srssi < 0 && v->srssi > -127)
		return v->srssi;
	int sum = 0, cnt = 0;
	if (v->len >= offsetof(sta_info_t, rssi) + sizeof(v->rssi)) {
		for (int i = 0; i < WL_STA_ANT_MAX; i++) {
			if (v->rssi[i] < 0 && v->rssi[i] > -127) {
				sum += v->rssi[i];
				cnt++;
			}
		}
	}
	return cnt ? sum / cnt : 0;
}

static int bdc_nf_of(const sta_info_t *v)
{
	int sum = 0, cnt = 0;
	if (v->len >= offsetof(sta_info_t, nf) + sizeof(v->nf)) {
		for (int i = 0; i < WL_STA_ANT_MAX; i++) {
			if (v->nf[i] < 0 && v->nf[i] > -127) {
				sum += v->nf[i];
				cnt++;
			}
		}
	}
	return cnt ? sum / cnt : 0;
}

static unsigned bdc_scan(struct bdc_entry *entries, unsigned max_entries,
                         const unsigned char (*excl)[6], unsigned n_excl,
                         unsigned *ifaces_out, unsigned *total_out, unsigned *excluded_out)
{
	static union {
		uint64_t align;
		struct {
			uint32_t count;
			bdr_mac ea[BDC_ASSOC_CAP];
		} data;
	} assoc_buf;
	static union {
		sta_info_t v;
		unsigned char raw[2048];
	} sta_buf;
	struct bdc_iface ifaces[BDC_MAX_IFACES];
	unsigned n_if = 0, n_ent = 0, total = 0, excluded = 0, saw_nvram = 0;
	/* Layer 1: NVRAM AP whitelist (wl_ifnames + wl[0-2]_ifname + wl[0-2]_vifs)
	 * with role/bss_enabled filtering; fall back to DIAG_SYS_NET scan only when
	 * no NVRAM wl* interface list is populated (e.g. unit-test fixtures). */
	bdc_add_token_list(ifaces, &n_if, nvram_get("wl_ifnames"), &saw_nvram);
	for (int u = 0; u < 3; u++) {
		char key[24];
		snprintf(key, sizeof(key), "wl%d_ifname", u);
		bdc_add_token_list(ifaces, &n_if, nvram_get(key), &saw_nvram);
		snprintf(key, sizeof(key), "wl%d_vifs", u);
		bdc_add_token_list(ifaces, &n_if, nvram_get(key), &saw_nvram);
	}
	if (!saw_nvram) {
		DIR *dir = opendir(DIAG_SYS_NET);
		if (dir) {
			struct dirent *ent;
			while ((ent = readdir(dir)) != NULL && n_if < BDC_MAX_IFACES)
				bdc_add_candidate(ifaces, &n_if, ent->d_name, NULL);
			closedir(dir);
		}
	}
	if (n_if > 1)
		qsort(ifaces, n_if, sizeof(ifaces[0]), bdc_cmp_iface);

	unsigned ap_ifaces = 0;
	long long now = mono_ms();
	for (unsigned i = 0; i < n_if; i++) {
		char *dev = ifaces[i].dev;
		if (!bdc_ap_iface_ready(dev))
			continue;
		ap_ifaces++;

		memset(&assoc_buf, 0, sizeof(assoc_buf));
		assoc_buf.data.count = BDC_ASSOC_CAP;
		/* sizeof(assoc_buf.data) == 4 + 512*6 == 3076 bytes (impl103 minimum). */
		_Static_assert(sizeof(assoc_buf.data) >= 3076, "assoclist min size");
		if (wl_ioctl(dev, WLC_GET_ASSOCLIST, &assoc_buf.data, (int)sizeof(assoc_buf.data)))
			continue;
		unsigned count = assoc_buf.data.count & MACLIST_T_COUNT_MASK;
		if (count > BDC_ASSOC_CAP)
			count = BDC_ASSOC_CAP;

		for (unsigned k = 0; k < count; k++) {
			bdr_mac ea = assoc_buf.data.ea[k];
			if (!bdr_valid(&ea))
				continue;
			memset(&sta_buf, 0, sizeof(sta_buf));
			if (wl_iovar_getbuf(dev, "sta_info", &ea, 6, &sta_buf, (int)sizeof(sta_buf)))
				continue;
			sta_info_t *v = &sta_buf.v;
			if (v->ver != WL_STA_VER_8 ||
			    v->len < offsetof(sta_info_t, ea) + sizeof(v->ea) ||
			    v->len > sizeof(sta_buf) || !bdr_eq(&v->ea, &ea))
				continue;
			if ((v->flags & (WL_STA_ASSOC | WL_STA_AUTHO)) != (WL_STA_ASSOC | WL_STA_AUTHO))
				continue;

			int has_mld = v->len >= offsetof(sta_info_t, peer_mld) + sizeof(v->peer_mld) &&
				bdr_valid(&v->peer_mld);
			if ((v->flags & BDC_BH_FLAGS) ||
			    bdc_mac_excluded(&ea, excl, n_excl) ||
			    (has_mld && bdc_mac_excluded(&v->peer_mld, excl, n_excl))) {
				excluded++;
				continue;
			}

			total++;
			if (n_ent >= max_entries)
				continue;
			struct bdc_entry *e = &entries[n_ent++];
			memset(e, 0, sizeof(*e));
			strcpy(e->dev, dev);
			strcpy(e->bridge, ifaces[i].bridge);
			e->unit = ifaces[i].unit;
			e->bss = ifaces[i].bss;
			e->ea = ea;
			e->has_mld = has_mld;
			if (has_mld)
				e->peer_mld = v->peer_mld;
			e->rssi = bdc_rssi_of(v);
			e->nf = bdc_nf_of(v);
			e->ps = !!(v->flags & WL_STA_PS);
			e->apsd = (int)((v->flags & (WL_STA_APSD_BE | WL_STA_APSD_BK |
				WL_STA_APSD_VI | WL_STA_APSD_VO)) / WL_STA_APSD_BE);
			if ((size_t)v->len >= offsetof(sta_info_t, aid) + sizeof(v->aid))
				e->aid = v->aid & 0x3fff;
			if ((size_t)v->len >= offsetof(sta_info_t, in) + sizeof(v->in))
				e->in_s = v->in;
			if ((size_t)v->len >= offsetof(sta_info_t, idle) + sizeof(v->idle))
				e->idle_s = v->idle;
			if (v->len >= offsetof(sta_info_t, rx_rate) + sizeof(v->rx_rate)) {
				e->tx_phy = v->tx_rate;
				e->rx_phy = v->rx_rate;
			}
			if (v->len >= offsetof(sta_info_t, tx_pkts_retries) + sizeof(v->tx_pkts_retries)) {
				e->tx_ok = v->tx_pkts_total;
				e->tx_ret = v->tx_pkts_retries;
				e->tx_exh = v->tx_pkts_retry_exhausted;
				e->rx_pkts = v->rx_ucast_pkts;
				e->tx_bytes = v->tx_ucast_bytes;
				e->rx_bytes = v->rx_ucast_bytes;
			}
			e->stamp_ms = now;
		}
	}
	if (ifaces_out)
		*ifaces_out = ap_ifaces;
	if (total_out)
		*total_out = total;
	if (excluded_out)
		*excluded_out = excluded;
	return n_ent;
}

static void bt10_diag_clients_round1(FILE *out, struct bdc_state *st,
                                     const unsigned char (*excl)[6], unsigned n_excl) __attribute__((noinline));
static void bt10_diag_clients_round1(FILE *out, struct bdc_state *st,
                                     const unsigned char (*excl)[6], unsigned n_excl)
{
	unsigned ifaces = 0, total = 0, excluded = 0;
	if (!out || !st)
		return;
	memset(st, 0, sizeof(*st));
	st->r1_ms = mono_ms();
	st->n_r1 = bdc_scan(st->r1, BDC_MAX_SNAP, excl, n_excl, &ifaces, &total, &excluded);

	char *body = calloc(1, BDC_R1_MAX_BYTES);
	size_t used = 0;
	unsigned shown = 0;
	st->r1_capped = total > st->n_r1;
	int truncated = st->r1_capped || (!body && st->n_r1 > 0);

	/* Reserve room for header line (<= 128 bytes). */
	size_t body_cap = BDC_R1_MAX_BYTES - 128;
	for (unsigned i = 0; body && i < st->n_r1; i++) {
		if (shown >= BDC_R1_MAX_LINES) {
			truncated = 1;
			break;
		}
		const struct bdc_entry *e = &st->r1[i];
		char ea_s[18], mld_s[18];
		bdr_string(&e->ea, ea_s);
		if (e->has_mld)
			bdr_string(&e->peer_mld, mld_s);
		else
			strcpy(mld_s, "-");
		const char *band = e->unit == 0 ? "6" : e->unit == 1 ? "5" : "2.4";
		int n = snprintf(body + used, body_cap - used,
			"CLIENT dev=%s br=%s band=%s ea=%s mld=%s aid=%u rssi=%d nf=%d ps=%d apsd=%d"
			" idle_s=%u in_s=%u tx_phy=%u rx_phy=%u tx_b=%llu rx_b=%llu"
			" tx_ok=%u tx_ret=%u tx_exh=%u\n",
			e->dev, e->bridge, band, ea_s, mld_s, e->aid, e->rssi, e->nf,
			e->ps, e->apsd, e->idle_s, e->in_s, e->tx_phy, e->rx_phy,
			(unsigned long long)e->tx_bytes, (unsigned long long)e->rx_bytes,
			e->tx_ok, e->tx_ret, e->tx_exh);
		if (n <= 0 || (size_t)n >= body_cap - used) {
			truncated = 1;
			break;
		}
		used += (size_t)n;
		shown++;
	}
	fprintf(out, "CLIENTS round=1 ifaces=%u total=%u shown=%u excluded_bh=%u truncated=%d\n",
		ifaces, total, shown, excluded, truncated);
	if (body && used)
		fwrite(body, 1, used, out);
	free(body);
}

static void bt10_diag_band_clients(FILE *out, const struct bdc_entry *cur, unsigned n_cur,
                                   const struct bdc_delta_row *rows, unsigned active) __attribute__((noinline));
static void bt10_diag_band_clients(FILE *out, const struct bdc_entry *cur, unsigned n_cur,
                                   const struct bdc_delta_row *rows, unsigned active)
{
	static struct {
		unsigned total[3];
		unsigned act[3];
		unsigned ps[3];
		double tx_mbps[3];
		double rx_mbps[3];
		unsigned long long tx_ok[3];
		unsigned long long tx_ret[3];
		unsigned long long tx_exh[3];
	} agg;
	static const char *const bands[3] = {"6", "5", "2.4"};

	if (!out)
		return;
	memset(&agg, 0, sizeof(agg));
	if (n_cur > BDC_MAX_SNAP)
		n_cur = BDC_MAX_SNAP;
	if (active > BDC_MAX_SNAP)
		active = BDC_MAX_SNAP;
	for (unsigned i = 0; cur && i < n_cur; i++) {
		int u = cur[i].unit;
		if (u < 0 || u >= 3)
			continue;
		agg.total[(unsigned)u]++;
		if (cur[i].ps)
			agg.ps[(unsigned)u]++;
	}
	for (unsigned i = 0; rows && i < active; i++) {
		const struct bdc_delta_row *r = &rows[i];
		if (!r->cur || r->dt_ms <= 0)
			continue;
		int u = r->cur->unit;
		if (u < 0 || u >= 3)
			continue;
		agg.act[(unsigned)u]++;
		agg.tx_mbps[(unsigned)u] += r->dtx_b * 0.008 / r->dt_ms;
		agg.rx_mbps[(unsigned)u] += r->drx_b * 0.008 / r->dt_ms;
		agg.tx_ok[(unsigned)u] += r->dtx_ok;
		agg.tx_ret[(unsigned)u] += r->dtx_ret;
		agg.tx_exh[(unsigned)u] += r->dtx_exh;
	}
	for (unsigned u = 0; u < 3; u++) {
		fprintf(out,
			"BAND_CLIENTS unit=%u band=%s total=%u active=%u ps=%u"
			" tx_mbps=%.3f rx_mbps=%.3f tx_ok=%llu tx_ret=%llu tx_exh=%llu\n",
			u, bands[u], agg.total[u], agg.act[u], agg.ps[u],
			agg.tx_mbps[u], agg.rx_mbps[u], agg.tx_ok[u], agg.tx_ret[u], agg.tx_exh[u]);
	}
}

static void bt10_diag_clients_round3(FILE *out, const struct bdc_state *st,
                                     const unsigned char (*excl)[6], unsigned n_excl) __attribute__((noinline));
static void bt10_diag_clients_round3(FILE *out, const struct bdc_state *st,
                                     const unsigned char (*excl)[6], unsigned n_excl)
{
	static struct bdc_entry cur[BDC_MAX_SNAP];
	struct bdc_delta_row *rows;
	unsigned ifaces = 0, total = 0, excluded = 0;
	if (!out || !st)
		return;
	rows = calloc(BDC_MAX_SNAP, sizeof(*rows));
	unsigned n_cur = bdc_scan(cur, BDC_MAX_SNAP, excl, n_excl, &ifaces, &total, &excluded);
	long long now = mono_ms();
	long long window_ms = st->r1_ms > 0 && now > st->r1_ms ? now - st->r1_ms : 0;
	unsigned matched = 0, active = 0;

	for (unsigned i = 0; i < n_cur; i++) {
		const struct bdc_entry *c = &cur[i];
		const struct bdc_entry *p = NULL;
		for (unsigned j = 0; j < st->n_r1; j++) {
			if (!strcmp(st->r1[j].dev, c->dev) &&
			    bdr_eq(&st->r1[j].ea, &c->ea) &&
			    st->r1[j].aid == c->aid) {
				p = &st->r1[j];
				break;
			}
		}
		if (!p)
			continue;
		long long dt = c->stamp_ms - p->stamp_ms;
		if (dt <= 0 || dt > 30000 || c->in_s < p->in_s ||
		    c->tx_bytes < p->tx_bytes || c->rx_bytes < p->rx_bytes ||
		    c->tx_ok < p->tx_ok || c->tx_ret < p->tx_ret ||
		    c->tx_exh < p->tx_exh || c->rx_pkts < p->rx_pkts)
			continue;
		matched++;
		uint64_t dtx_b = c->tx_bytes - p->tx_bytes;
		uint64_t drx_b = c->rx_bytes - p->rx_bytes;
		uint32_t dtx_ok = c->tx_ok - p->tx_ok;
		uint32_t dtx_ret = c->tx_ret - p->tx_ret;
		uint32_t dtx_exh = c->tx_exh - p->tx_exh;
		uint32_t drx_pkts = c->rx_pkts - p->rx_pkts;
		if (!dtx_b && !drx_b && !dtx_ok && !dtx_ret && !dtx_exh && !drx_pkts)
			continue;
		if (rows) {
			rows[active] = (struct bdc_delta_row){
				.cur = c, .dt_ms = dt, .dtx_b = dtx_b, .drx_b = drx_b,
				.dtx_ok = dtx_ok, .dtx_ret = dtx_ret, .dtx_exh = dtx_exh,
				.drx_pkts = drx_pkts
			};
		}
		active++;
	}
	if (rows && active > 1)
		qsort(rows, active, sizeof(rows[0]), bdc_cmp_delta);

	char *body = rows ? calloc(1, BDC_R3_MAX_BYTES) : NULL;
	size_t used = 0;
	size_t body_cap = BDC_R3_MAX_BYTES - 128;
	unsigned shown = 0;
	int truncated = st->r1_capped || (total > n_cur) || ((!rows || !body) && active > 0);
	for (unsigned i = 0; rows && body && i < active; i++) {
		if (shown >= BDC_R3_MAX_LINES) {
			truncated = 1;
			break;
		}
		const struct bdc_delta_row *r = &rows[i];
		char ea_s[18], rpct[16];
		bdr_string(&r->cur->ea, ea_s);
		unsigned long long attempts = (unsigned long long)r->dtx_ok + r->dtx_ret + r->dtx_exh;
		if (attempts >= 8)
			snprintf(rpct, sizeof(rpct), "%.2f", 100.0 * r->dtx_ret / attempts);
		else
			strcpy(rpct, "na");
		int n = snprintf(body + used, body_cap - used,
			"CLIENT_DELTA dev=%s br=%s ea=%s dt_ms=%lld tx_b=%llu rx_b=%llu"
			" tx_mbps=%.3f rx_mbps=%.3f tx_ok=%u tx_ret=%u tx_exh=%u"
			" retry_pct=%s rssi=%d ps=%d\n",
			r->cur->dev, r->cur->bridge, ea_s, r->dt_ms,
			(unsigned long long)r->dtx_b, (unsigned long long)r->drx_b,
			r->dtx_b * 0.008 / r->dt_ms, r->drx_b * 0.008 / r->dt_ms,
			r->dtx_ok, r->dtx_ret, r->dtx_exh, rpct, r->cur->rssi, r->cur->ps);
		if (n <= 0 || (size_t)n >= body_cap - used) {
			truncated = 1;
			break;
		}
		used += (size_t)n;
		shown++;
	}
	fprintf(out, "CLIENTS_DELTA round=3 dt_ms=%lld ifaces=%u matched=%u active=%u shown=%u excluded_bh=%u truncated=%d\n",
		window_ms, ifaces, matched, active, shown, excluded, truncated);
	if (body && used)
		fwrite(body, 1, used, out);
	bt10_diag_band_clients(out, cur, n_cur, rows, active);
	free(body);
	free(rows);
}

#endif
