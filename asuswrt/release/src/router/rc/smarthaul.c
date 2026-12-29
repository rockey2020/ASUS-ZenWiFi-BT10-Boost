/* BT10 SmartHaul. All IPC, sampling and control run on one event loop.
 * Only smarthaul_enable=1 opts into steering. Never clear driver counters.
 * sh_algo_type 1 protects a fixed link ID, 2 selects a healthy active link.
 * The legacy force-disable request (00) cannot be encoded by cfg_client.
 */
#include <stdio.h>
#include <stddef.h>
#include <stdlib.h>
#include <ctype.h>
#include <string.h>
#include <errno.h>
#include <signal.h>
#include <dirent.h>
#include <stdint.h>
#include <unistd.h>
#include <time.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#ifdef __linux__
#include <linux/netlink.h>
#include <linux/rtnetlink.h>
#endif
#include <syslog.h>
#include <json.h>
#ifndef OFFSETOF
#define OFFSETOF(T,M) offsetof(T,M)
#endif
#include <wlioctl.h>
#include <bcmwifi_rspec.h>
#include "smarthaul.h"
#include "bt10_mlo.h"

extern int wl_ioctl(char *, int, void *, int);

extern char *nvram_get(const char *);
extern int wl_iovar_getbuf(char *, char *, void *, int, void *, int);
extern int sh_set_cap_tidmap(int, int, uint8 *, struct ether_addr *);

#ifndef SH_STATUS
#define SH_STATUS "/tmp/bt10-smarthaul.json"
#define SH_SOCKET "/var/run/smarthaul_ipc_socket"
#define SH_CFG_SOCKET "/var/run/cfgmnt_ipc_socket"
#endif

#ifndef SH_BH_STATUS
#define SH_BH_STATUS "/var/run/bt10-backhaul-qos.status"
#endif
#ifndef SH_SYS_NET
#define SH_SYS_NET "/sys/class/net"
#endif
#define SH_IDLE_MIN_ROUNDS 3U
#define SH_IDLE_BW_KBIT 2000U
#define SH_IDLE_BACKOFF_MS 24000LL
#define SH_IDLE_DEVS 24
#define SH_NETLINK_MIN_WAKE_MS 1100LL
#define SH_NETLINK_DRAIN_MAX 256
#ifndef SH_SAMPLE_TIME
#define SH_SAMPLE_TIME() sh_time()
#endif

static struct sh_node nodes[SH_NODES];
static volatile sig_atomic_t stopping;

static long long sh_time(void)
{
	struct timespec now;
	clock_gettime(CLOCK_MONOTONIC, &now);
	return (long long)now.tv_sec * 1000 + now.tv_nsec / 1000000;
}

static void sh_stop(int sig)
{
	(void)sig;
	stopping = 1;
}

static int sh_number(const char *s, int lo, int hi, int fallback)
{
	char *end;
	long n;
	if (!s || *s < '0' || *s > '9')
		return fallback;
	errno = 0;
	n = strtol(s, &end, 10);
	return errno || *end || n < lo || n > hi ? fallback : (int)n;
}

static int sh_option(const char *key, int lo, int hi, int fallback)
{
	return sh_number(nvram_get(key), lo, hi, fallback);
}

static int sh_paused(const char *key)
{
	const char *value = nvram_get(key);
	return value && *value && strcmp(value, "0");
}

static struct sh_config sh_configure(void)
{
	struct sh_config c;
	const char *s = nvram_get("sh_algo_type");
	c.mode = !s || !*s ? 2 : sh_number(s, 0, 2, 0);
	s = nvram_get("smarthaul_enable");
	c.enabled = s && !strcmp(s, "1") && c.mode &&
		!sh_paused("sh_algo_stop") && !sh_paused("sh_algo_disable_band");
	c.anchor = sh_option("sh_algo_anchor_band", 0, SH_LINKS - 1, 0);
	c.cycle_ms = sh_option("sh_algo_cycle_ms", 1000, 15000, 3000);
	c.hits = sh_option("sh_algo_min_cnt", 2, 20, 3);
	c.cooldown = sh_option("sh_algo_min_cycle", 2, 60, 5);
	c.low = sh_option("sh_algo_txop_lo", 1, 95, 40);
	c.high = sh_option("sh_algo_txop_hi", 5, 100, 60);
	if (c.high <= c.low) {
		c.low = 40;
		c.high = 60;
	}
	c.retry = sh_option("sh_algo_retry", 5, 95, 25);
	return c;
}

static int sh_equal(const struct ether_addr *a, const struct ether_addr *b)
{
	return !memcmp(a->octet, b->octet, 6);
}

static int sh_unicast(const struct ether_addr *a)
{
	static const struct ether_addr zero;
	return !(a->octet[0] & 1) && !sh_equal(a, &zero);
}

static int sh_hex(char c)
{
	if (c >= '0' && c <= '9') return c - '0';
	if (c >= 'A' && c <= 'F') return c - 'A' + 10;
	if (c >= 'a' && c <= 'f') return c - 'a' + 10;
	return -1;
}

static int sh_mac(json_object *o, struct ether_addr *a)
{
	const char *s;
	int i;
	if (!o || !json_object_is_type(o, json_type_string) ||
	    json_object_get_string_len(o) != 17)
		return 0;
	s = json_object_get_string(o);
	for (i = 0; i < 6; i++) {
		int h = sh_hex(s[3*i]), l = sh_hex(s[3*i+1]);
		if (h < 0 || l < 0 || (i < 5 && s[3*i+2] != ':'))
			return 0;
		a->octet[i] = (h << 4) | l;
	}
	return sh_unicast(a);
}

static void sh_format(const struct ether_addr *a, char *out)
{
	const uint8 *p = a->octet;
	snprintf(out, 18, "%02X:%02X:%02X:%02X:%02X:%02X",
		 p[0], p[1], p[2], p[3], p[4], p[5]);
}

static json_object *sh_get(json_object *o, const char *key)
{
	json_object *v = NULL;
	if (o && json_object_is_type(o, json_type_object))
		json_object_object_get_ex(o, key, &v);
	return v;
}

static int sh_int(json_object *o, const char *key)
{
	json_object *v = sh_get(o, key);
	return v ? sh_number(json_object_get_string(v), 0, 9, -1) : -1;
}

/* Keep the RE's order until the local driver proves this is the same
 * sequence. The closed RE client uses the first key as interface and
 * implicitly numbers each following entry in JSON iteration order. */
static int sh_parse(json_object *dev, struct sh_report *r)
{
	json_object *links = sh_get(dev, "mlo_link_info");
	struct json_object_iterator it, end;
	r->map_unit = sh_int(dev, "map_unit");
	if (!sh_mac(sh_get(dev, "mld_mac"), &r->mld) ||
	    !links || !json_object_is_type(links, json_type_object))
		return 0;
	it = json_object_iter_begin(links);
	end = json_object_iter_end(links);
	while (!json_object_iter_equal(&it, &end)) {
		json_object *v = json_object_iter_peek_value(&it);
		int i;
		unsigned k = (unsigned)r->count;
		int u = sh_number(json_object_iter_peek_name(&it), 0, SH_LINKS - 1, -1);
		if (k >= SH_LINKS || u < 0 || !sh_mac(sh_get(v, "pap_bssid"), &r->bssid[k]))
			return 0;
		for (i = 0; i < (int)k; i++)
			if (u == r->unit[i] || sh_equal(&r->bssid[k], &r->bssid[i]))
				return 0;
		if (k < SH_LINKS)
			r->unit[k] = u;
		r->count = (int)(k + 1);
		json_object_iter_next(&it);
	}
	return r->count > 0;
}

struct sh_radio {
	char iface[16];
	int band, txop, obss, ext_busy, bgnoise;
	uint32 timestamp;
};

struct sh_snapshot {
	char iface[16];
	int physical;
	struct sh_radio radio[SH_LINKS];
	union bt10_mlo_buf buf;
};

static int sh_percent(uint32 value, uint32 ms)
{
	unsigned long long pct = value / (10ULL * ms);
	return pct > 100 ? 100 : (int)pct;
}

static void sh_cca(struct sh_radio *radio, uint16 channel)
{
	union { wl_chanim_stats_t stats; char bytes[1536]; } result = {0};
	wl_chanim_stats_t req = {0}, *p = &result.stats;
	chanim_stats_t *cs = p->stats;
	unsigned long long ext_us, ext_pct;
	radio->txop = radio->obss = radio->ext_busy = -1;
	radio->bgnoise = 0;
	radio->timestamp = 0;
	req.buflen = sizeof(result);
	req.version = WL_CHANIM_STATS_VERSION_4;
	req.count = 1;
	if (wl_iovar_getbuf(radio->iface, "chanim_stats", &req,
			    offsetof(wl_chanim_stats_t, stats), p, sizeof(result)) ||
	    p->version != req.version || p->count != 1 ||
	    p->buflen < sizeof(*p) || p->buflen > sizeof(result) ||
	    !cs->acc_ms)
		return;
	/* impl103 chanim_stats uses the control chanspec. Accept the exact
	 * link or its band-qualified primary 20, never another wide block. */
	if (!wf_chspec_valid(channel) || !wf_chspec_valid(cs->chanspec) ||
	    (cs->chanspec != channel &&
	     cs->chanspec != wf_chspec_primary20_chspec(channel)))
		return;
	/* Same v4 units as wl chanim_stats -d 2, not the raw byte fields.
	 * External channel busy includes OBSS + NOCTG + NOPKT interference. */
	radio->timestamp = cs->timestamp;
	radio->txop = sh_percent(cs->acc_ccastats[CCASTATS_TXOP], cs->acc_ms);
	radio->obss = sh_percent(cs->acc_ccastats[CCASTATS_OBSS], cs->acc_ms);
	ext_us = (unsigned long long)cs->acc_ccastats[CCASTATS_OBSS] +
		(unsigned long long)cs->acc_ccastats[CCASTATS_NOCTG] +
		(unsigned long long)cs->acc_ccastats[CCASTATS_NOPKT];
	ext_pct = ext_us / (10ULL * cs->acc_ms);
	radio->ext_busy = ext_pct > 100 ? 100 : (int)ext_pct;
	if (cs->bgnoise < 0 && cs->bgnoise > -127)
		radio->bgnoise = cs->bgnoise;
}

static int sh_iface_unit(const char *name)
{
	int u, found = -1;
	if (!name || !*name)
		return -1;
	if (!strncmp(name, "wl", 2) && name[2] >= '0' && name[2] < '0' + SH_LINKS) {
		if (!name[3])
			return name[2] - '0';
		if (name[3] == '.' && name[4] >= '0' && name[4] <= '9' &&
		    !name[4 + strspn(name + 4, "0123456789")])
			return name[2] - '0';
	}
	for (u = 0; u < SH_LINKS; u++) {
		char key[24];
		const char *ifn;
		snprintf(key, sizeof(key), "wl%d_ifname", u);
		ifn = nvram_get(key);
		if (ifn && !strcmp(ifn, name)) {
			if (found >= 0)
				return -1;
			found = u;
		}
	}
	return found;
}

static wl_mlo_info_v1_t *sh_read(struct sh_snapshot *snap)
{
	wl_mlo_info_v1_t *m;
	const char *name = nvram_get("mlo_map");
	int i, j, unit;
	if (!name || !*name || strlen(name) >= sizeof(snap->iface))
		return NULL;
	strcpy(snap->iface, name);
	unit = sh_iface_unit(snap->iface);
	if (unit < 0 || !sh_option("mld_enable", 0, 1, 0) ||
	    !bt10_mlo_iface_ready(unit, snap->iface) ||
	    !(m = bt10_mlo_info(snap->iface, &snap->buf)))
		return NULL;
	if (m->num_links == 1) {
		char *dev[] = {"wl0", "wl1", "wl2"};
		unsigned count = sh_option("mld0_numlinks",2,3,0);
		unsigned units = bt10_mlo_units(nvram_get("mld0_ifnames"), count);
		if (units) bt10_mlo_expand(m,dev,units);
	}
	/* Local INFO is a table keyed by link_id. Normalize that table
	 * only. The RE request still uses implicit, consecutive IDs in
	 * the original cfg report order; never sort or renumber that list. */
	for (i=1; i<m->num_links; i++) {
		wl_mlo_link_info_v1_t row = m->mli[i];
		for (j=i; j>0 && m->mli[j-1].link_id > row.link_id; j--)
			m->mli[j] = m->mli[j-1];
		m->mli[j] = row;
	}
	snap->physical = m->enab && m->mlo_active && m->mld_unit == 0 &&
		m->num_links >= 2 && m->num_links == sh_option("mld0_numlinks", 2, SH_LINKS, 0);
	for (i = 0; i < m->num_links && i < SH_LINKS; i++) {
		wl_mlo_link_info_v1_t *l = &m->mli[i];
		struct sh_radio *radio = &snap->radio[i];
		if (!sh_unicast(&l->link_addr) || l->wlc_unit >= SH_LINKS ||
		    l->mode != WL_MLO_LINK_MODE_AP || !l->chspec)
			return NULL;
		for (j = 0; j < i; j++)
			if (m->mli[j].link_id == l->link_id || m->mli[j].wlc_unit == l->wlc_unit ||
			    sh_equal(&m->mli[j].link_addr, &l->link_addr))
				return NULL;
		switch (CHSPEC_BAND(l->chspec)) {
		case WL_CHANSPEC_BAND_2G: radio->band = 2; break;
		case WL_CHANSPEC_BAND_5G: radio->band = 5; break;
		case WL_CHANSPEC_BAND_6G: radio->band = 6; break;
		default: return NULL;
		}
		if (l->bsscfg_unit)
			snprintf(radio->iface, sizeof(radio->iface), "wl%u.%u", l->wlc_unit, l->bsscfg_unit);
		else
			snprintf(radio->iface, sizeof(radio->iface), "wl%u", l->wlc_unit);
		if (l->link_id != i || l->bsscfg_unit || (!i && strcmp(snap->iface, radio->iface)))
			snap->physical = 0;
		if (bt10_mlo_iface_ready(l->wlc_unit, radio->iface)) {
			sh_cca(radio, l->chspec);
		} else {
			radio->txop = radio->obss = radio->ext_busy = -1;
			radio->bgnoise = 0;
			radio->timestamp = 0;
		}
	}
	return m;
}

static int sh_rssi(const wl_scb_mlo_rssi_sample_t *s)
{
	int n = s->rssi_window_sz, sum = 0, i, count = 0;
	if (n <= 0 || n > MLO_MA_WINDOW_SZ)
		return 0;
	for (i = 0; i < n; i++) {
		int v = s->rssi_window[i];
		if (v < 0 && v > -127) {
			sum += v;
			count++;
		}
	}
	return count ? sum / count : 0;
}

static int sh_antenna(const int8 *values)
{
	int sum = 0, count = 0, i;
	for (i = 0; i < WL_STA_ANT_MAX; i++)
		if (values[i] < 0 && values[i] > -127) {
			sum += values[i];
			count++;
		}
	return count ? sum / count : 0;
}

/* Missing MSI must never inherit a neighbour's TID or the default map
 * in sta_info. Ask only for a read of the confirmed peer. impl103 wl
 * uses command 1 with a maximum-sized payload and returns a bare v1.
 * A global, default, unidirectional or unlabelled response proves nothing.
 * Success requires all IDs, a peer echo and agreement with every live MSI. */
static int sh_peer_tids(char *dev, struct bt10_mlo_group *g,
			wl_mlo_info_v1_t *m, uint8 tids[][2])
{
	struct {
		uint16 cmd, len;
		uint8 data[(WL_MLO_MAX_TID_MAP_SIZE + 3) & ~3u];
	} req = { .cmd=WL_MLO_CMD_TID_MAP, .len=WL_MLO_MAX_TID_MAP_SIZE };
	union { wl_mlo_t2l_map_iov_t map; uint8 buf[256]; } response = {0};
	wl_mlo_t2l_map_iov_t *q=(void *)req.data, *v=&response.map;
	const wl_mlo_t2l_map_t *row;
	unsigned seen=0;
	int i, count=__builtin_popcount(g->assoc);
	if (count < 2 || count > SH_LINKS || g->assoc != (unsigned)SH_ALL(count)) return 0;
	q->version=WL_MLO_TID_MAP_VER_1;
	WL_MLO_TID_MAP_PEER_SET(q,1);
	q->length=WL_MLO_TID_MAP_SIZE(q);
	memcpy(req.data+WL_MLO_TID_MAP_PEER_OFFSET(q),&g->mld,6);
	if (wl_iovar_getbuf(dev,"mlo",&req,sizeof(req),&response,sizeof(response)) ||
	    v->version != WL_MLO_TID_MAP_VER_1 ||
	    v->control != (WL_MLO_TID_MAP_PEER_MASK |
			   (EHT_TID_MAP_DIR_BOTH << WL_MLO_TID_MAP_DIR_SHIFT) |
			   (count << WL_MLO_TID_MAP_NUM_LINKS_SHIFT)) ||
	    v->length != WL_MLO_TID_MAP_SIZE(v) ||
	    memcmp(response.buf+WL_MLO_TID_MAP_PEER_OFFSET(v),&g->mld,6))
		return 0;
	row=(const void *)(response.buf+WL_MLO_LINK_TID_MAP_OFFSET(v));
	for (i=0; i<count; i++) {
		unsigned id=row[i].link_id;
		if (id>=SH_LINKS || (seen & (1u<<id))) return 0;
		seen |= 1u << id;
		memcpy(tids[id],row[i].tid_map,2);
	}
	if (seen != g->assoc) return 0;
	for (i=0; i<m->num_links; i++) {
		unsigned id=m->mli[i].link_id;
		if (g->present[i] && (id >= SH_LINKS || !(seen & (1u<<id)) ||
		    memcmp(tids[id],g->peer[i].ttlm,2))) return -1;
	}
	return 1;
}

static int sh_station(sta_info_t *s, struct sh_counts *c, struct sh_link *l, int confirmed)
{
	if (!(s->flags & WL_STA_SCBSTATS))
		return 0;
	if (!l->rssi && confirmed) {
		if (s->len > offsetof(sta_info_t, srssi) && s->srssi < 0 && s->srssi > -127)
			l->rssi = s->srssi;
		else
			l->rssi = sh_antenna(s->rssi);
		if (l->rssi)
			l->rssi_src = "sta";
		else if ((l->rssi = sh_antenna(s->rx_lastpkt_rssi)))
			l->rssi_src = "last";
	}
	if (s->tx_rate <= 20000000) l->tx_phy = s->tx_rate;
	if (s->rx_rate <= 20000000) l->rx_phy = s->rx_rate;
	if (s->len >= offsetof(sta_info_t, rx_rspec) + sizeof(s->rx_rspec)) {
		l->tx_rspec = s->tx_rspec;
		l->rx_rspec = s->rx_rspec;
	}
	c->station = s->ea;
	c->aid = s->aid & 0x3fff;
	c->age = s->in;
	c->authorized = !!(s->flags & WL_STA_AUTHO);
	c->success = s->tx_pkts_total;
	c->exhausted = s->tx_pkts_retry_exhausted;
	c->retries = s->tx_pkts_retries;
	c->tx_bytes = s->tx_ucast_bytes;
	c->rx_bytes = s->rx_ucast_bytes;
	if (!c->scb) {
		c->tx = s->tx_pkts_total;
		c->rx = s->rx_ucast_pkts;
	}
	return 1;
}

static void sh_history(struct sh_link *l)
{
	struct sh_window *h = l->history;
	int min_r = l->rssi, max_r = min_r, min_p = l->retry, max_p = min_p;
	int i, sum = 0, penalty;
	const struct sh_sample_counts *a = &l->sample;
	unsigned lo = a->tx_bytes * 8 / a->ms, hi = lo, total = 0, rx = 0;
	if (l->retry < 0 || !l->rssi || a->traffic < SH_MIN_FRAMES) {
		l->windows = 0;
		return;
	}
	if (l->windows < 3) l->windows++;
	memmove(h+1, h, (l->windows-1)*sizeof(*h));
	h[0] = (struct sh_window){l->rssi, l->retry, lo, a->rx_bytes * 8 / a->ms};
	for (i = 0; i < l->windows; i++) {
		if (h[i].rssi < min_r) min_r = h[i].rssi;
		if (h[i].rssi > max_r) max_r = h[i].rssi;
		if (h[i].retry < min_p) min_p = h[i].retry;
		if (h[i].retry > max_p) max_p = h[i].retry;
		if (h[i].tx_kbps < lo) lo = h[i].tx_kbps;
		if (h[i].tx_kbps > hi) hi = h[i].tx_kbps;
		sum += h[i].retry;
		total += h[i].tx_kbps;
		rx += h[i].rx_kbps;
	}
	l->mean_retry = sum / l->windows;
	l->mean_tx = total / l->windows;
	l->mean_rx = rx / l->windows;
	/* This is short-window consistency, not an estimate of capacity.
	 * Variable application demand alone can cost at most 20 points. */
	penalty = 3*(max_r-min_r) + max_p-min_p;
	if (lo && hi >= 50000) penalty += 20*(hi-lo)/hi;
	l->stability = penalty < 100 ? 100-penalty : 0;
}

/* Never subtract counters across association, source, or channel changes.
 * Use the monotonic sample interval for goodput. CCA timestamps are a
 * separate freshness check and are not a clock for station byte rates. */
static int sh_delta(struct sh_link *l, struct sh_counts now)
{
	struct sh_counts p = l->prev;
	struct sh_sample_counts *a = &l->sample;
	unsigned long long frames, retries, drops;
	long long dt = now.sampled - p.sampled;
	uint32 dt_ts = (uint32)(now.timestamp - p.timestamp);
	int stale_ts = !dt_ts || dt_ts > 0x80000000u;
	l->prev = now;
	l->retry = l->exhausted = -1;
	l->successes = l->ms = l->tx_kbps = l->rx_kbps = 0;
	l->traffic = 0;
	if (p.valid && p.channel == now.channel && stale_ts) {
		l->txop = l->obss = l->ext_busy = l->ext_busy_raw = -1;
		l->ext_valid = l->ext_ewma_q8 = 0;
	} else if (l->ext_busy_raw >= 0) {
		if (!l->ext_valid || (p.valid && p.channel != now.channel)) {
			l->ext_ewma_q8 = l->ext_busy_raw << 8;
			l->ext_valid = 1;
		} else {
			/* Fixed-point EWMA with alpha = 3/8. */
			l->ext_ewma_q8 = (5 * l->ext_ewma_q8 + 3 * (l->ext_busy_raw << 8) + 4) / 8;
		}
		l->ext_busy = (l->ext_ewma_q8 + 128) >> 8;
	} else {
		l->ext_busy = -1;
		l->ext_valid = l->ext_ewma_q8 = 0;
	}
	if (!now.valid || !p.valid || !sh_equal(&now.station, &p.station) ||
	    !sh_equal(&now.mld,&p.mld) || !sh_equal(&now.cap,&p.cap) ||
	    now.aid != p.aid || now.authorized != p.authorized || now.scb != p.scb ||
	    now.members != p.members ||
	    dt > SH_SAMPLE_MAX_MS || dt < 250 ||
	    now.channel != p.channel || stale_ts ||
	    now.age < p.age || now.tx < p.tx || now.rx < p.rx ||
	    now.success < p.success || now.exhausted < p.exhausted || now.retries < p.retries ||
	    now.tx_bytes < p.tx_bytes || now.rx_bytes < p.rx_bytes)
		goto reset;
	l->tx_pkts = now.tx - p.tx;
	l->rx_pkts = now.rx - p.rx;
	l->traffic = (unsigned long long)l->tx_pkts + l->rx_pkts;
	l->successes = now.success - p.success;
	l->drops = now.exhausted - p.exhausted;
	l->retries = now.retries - p.retries;
	l->tx_bytes = now.tx_bytes - p.tx_bytes;
	l->rx_bytes = now.rx_bytes - p.rx_bytes;
	{
		uint64 limit = (uint64)dt * 2500000; /* 20 Gbit/s per physical link */
		if (l->tx_bytes > limit || l->rx_bytes > limit) goto reset;
		l->ms = dt;
		l->tx_kbps = (unsigned)(l->tx_bytes * 8 / l->ms);
		l->rx_kbps = (unsigned)(l->rx_bytes * 8 / l->ms);
	}
	/* A sparse poll is not an independent vote. Accumulate disjoint
	 * deltas for up to 30 seconds. Raw throughput always stays per poll. */
	if (a->ready || a->ms + l->ms > SH_SAMPLE_MAX_MS) {
		if (!a->ready) l->windows = 0;
		memset(a,0,sizeof(*a));
	}
	a->ms += l->ms;
	a->successes += l->successes;
	a->drops += l->drops;
	a->retries += l->retries;
	a->traffic += l->traffic;
	a->tx_bytes += l->tx_bytes;
	a->rx_bytes += l->rx_bytes;
	drops = a->drops;
	frames = a->successes + drops;
	retries = a->retries;
	if (frames >= SH_MIN_FRAMES) {
		a->ready = 1;
		l->exhausted = (int)(100 * drops / frames);
		if (retries || !drops)
			l->retry = (int)(100 * retries / (frames + retries));
		sh_history(l);
	} else if (!l->traffic || !l->rssi) l->windows = 0;
	return 1;
reset:
	memset(a,0,sizeof(*a));
	l->windows = 0;
	return 0;
}

static int sh_readback(const struct sh_node *n, int set)
{
	int i;
	if (!n->count || !set)
		return 0;
	for (i = 0; i < n->count; i++)
		if (n->link[i].tid != ((set & (1 << i)) ? SH_FULL : SH_LIMIT))
			return 0;
	return 1;
}

/* Both writers use consecutive IDs. A changed membership may share a
 * prefix with the old session. That is enough to forget an obsolete
 * claim after a proven full reset, never enough to send a restore. */
static int sh_same_endpoints(const struct sh_association *a, const struct sh_association *b)
{
	int i;
	if (!sh_equal(&a->mld,&b->mld) || !sh_equal(&a->cap, &b->cap) ||
	    !sh_equal(&a->report.mac, &b->report.mac) || !sh_equal(&a->report.mld, &b->report.mld) ||
	    a->report.count < 2 || b->report.count < 2 || a->report.map_unit != b->report.map_unit)
		return 0;
	for (i = 0; i < a->report.count && i < b->report.count; i++)
		if (a->report.unit[i] != b->report.unit[i] ||
		    !sh_equal(&a->report.bssid[i], &b->report.bssid[i]) ||
		    !sh_equal(&a->peer[i], &b->peer[i]))
			return 0;
	return 1;
}

static int sh_same_association(const struct sh_association *a, const struct sh_association *b)
{
	return a->report.count == b->report.count && sh_same_endpoints(a,b) &&
		!memcmp(a->aid,b->aid,a->report.count*sizeof(a->aid[0]));
}

/* Forget only our local claim. No restore is sent to a new association,
 * and no decision may reuse a previous session's measurements. */
static void sh_retire(struct sh_node *n)
{
	int i;
	n->owned = n->pending = n->limited = n->retry_re = 0;
	n->backoff_level = n->clean_hits = n->open_healthy = n->last_limited = n->reprobe_open = 0;
	n->requested = n->candidate = n->hits = n->control = 0;
	n->wait = n->failures = n->held = n->idle = 0;
	n->reason = "identity";
	for (i=0; i<n->count; i++) {
		struct sh_link *l = &n->link[i];
		memset(&l->sample,0,sizeof(l->sample));
		l->windows = l->ms = 0;
		l->retry = l->exhausted = -1;
		l->ext_valid = l->ext_ewma_q8 = 0;
	}
}

/* Match by BSSID for observation even on a subset. For control both
 * writers implicitly use consecutive IDs 0..n-1. Reject any discrepancy
 * in order, association, primary interface, unit or membership. */
static int sh_sample(struct sh_node *n, struct sh_snapshot *snap, wl_mlo_info_v1_t *m)
{
	struct sh_report *r = &n->report;
	static struct bt10_mlo_group g;
	char *ifaces[SH_LINKS] = {0};
	int i, j, ok, fresh = 1, all, count, hint, active, valid, readback = 0;
	uint8 tids[SH_LINKS][2] = {{0}};
	long long sampled = SH_SAMPLE_TIME();
	n->count = n->control = n->reopen = 0;
	n->active = n->assoc = -1;
	n->effective_active = n->effective_assoc = n->expected = n->reported_assoc = 0;
	n->maps = "unknown";
	n->scb = NULL;
	n->scb_tries = n->scb_io = n->scb_zero = n->scb_bad = 0;
	n->scb_exact = n->scb_alias = n->scb_foreign = n->scb_local = 0;
	n->reason = NULL;
	memset(&n->observed, 0, sizeof(n->observed));
	if (!m) {
		memset(n->link, 0, sizeof(n->link));
		n->reason = "no_info";
		return 0;
	}
	n->observed.report = *r;
	n->observed.cap = m->self_mld_addr;
	for (i=0; i<m->num_links && i<SH_LINKS; i++)
		if (m->mli[i].wlc_unit < SH_LINKS)
			ifaces[m->mli[i].wlc_unit] = snap->radio[i].iface;
	valid = bt10_mlo_collect(&g,m,snap->iface,ifaces,&r->mld,NULL);
	n->expected = g.ids;
	n->reported_assoc = g.reported_assoc;
	/* Only a proven association may narrow the CAP's MLI table.
	 * On failure the primary's mask can explain an observation, but
	 * must neither select links for a request nor supply a readback. */
	count = valid ? __builtin_popcount(g.assoc) : m->num_links;
	all = SH_ALL(count);
	hint = (__builtin_popcount(g.reported_assoc) >= 2 && !(g.reported_assoc & ~g.ids) &&
		(g.reported_assoc & 1)) ? (int)g.reported_assoc : all;
	n->observed.mld = bt10_mac(&g.mld) ? g.mld : r->mld;
	n->scb = g.scb ? g.scb : "ok";
	n->scb_tries = g.scb_tries;
	n->scb_io = g.scb_io;
	n->scb_zero = g.scb_zero;
	n->scb_exact = g.scb_exact;
	n->scb_alias = g.scb_alias;
	n->scb_foreign = g.scb_foreign;
	n->scb_local = g.scb_local;
	n->scb_bad = g.scb_bad;
	ok = !g.scb;
	if (ok) n->active = g.stats.active_link_bmp;
	if (valid) {
		n->effective_active = g.active;
		n->effective_assoc = g.assoc;
		n->maps = g.local ? "local" : g.active != g.assoc ? "partial" : "full";
	}
	n->control = valid && snap->physical && count >= 2 && r->count == count &&
		r->map_unit == r->unit[0] && g.assoc == (unsigned)all;
	if (!n->control) n->reason = g.reason ? g.reason : "topology";
	/* cfg_client assigns IDs implicitly, in report order. Check the
	 * exact prefix of sorted local IDs before even requesting peer TIDs. */
	for (i=0; n->control && i<count; i++) {
		if (!sh_equal(&r->bssid[i], &m->mli[i].link_addr) ||
		    r->unit[i] != m->mli[i].wlc_unit || m->mli[i].link_id != i) {
			n->control = 0;
			n->reason = "identity";
		}
	}
	for (i=0; n->control && i<count; i++)
		if (g.inferred[i]) {
			readback = sh_peer_tids(snap->iface,&g,m,tids);
			break;
		}
	active = ok ? n->active : valid ? (int)g.active : hint;
	for (i = 0; i < m->num_links && i < SH_LINKS; i++) {
		wl_mlo_link_info_v1_t *local = &m->mli[i];
		struct sh_radio *radio = &snap->radio[i];
		wl_mlo_scb_info_v1_t *peer = g.present[i] ? &g.peer[i] : NULL;
		struct sh_counts now = {0};
		struct sh_link *l;
		int id = local->link_id, sta = 0, usable, slot = n->count;
		if (valid && !(g.assoc & (1u << id))) continue;
		for (j = 0; j < r->count; j++)
			if (sh_equal(&r->bssid[j], &local->link_addr)) break;
		if (j == r->count) {
			n->control = 0;
			if (valid) n->reason = "identity";
			continue;
		}
		l = &n->link[n->count++];
		if (id != l->id || local->wlc_unit != l->unit || l->bss != local->bsscfg_unit ||
		    !sh_equal(&l->bssid, &local->link_addr))
			memset(l, 0, sizeof(*l));
		l->id = id;
		l->unit = local->wlc_unit;
		l->bss = local->bsscfg_unit;
		l->bssid = local->link_addr;
		l->band = radio->band;
		l->channel = l->bw = 0;
		if (wf_chspec_valid(local->chspec)) {
			l->channel = wf_chspec_primary20_chan(local->chspec);
			l->bw = CHSPEC_IS320(local->chspec) ? 320 : CHSPEC_IS160(local->chspec) ? 160 :
				CHSPEC_IS80(local->chspec) ? 80 : CHSPEC_IS40(local->chspec) ? 40 : 20;
		}
		l->txop = radio->txop;
		l->obss = radio->obss;
		l->ext_busy_raw = radio->ext_busy;
		l->bgnoise = radio->bgnoise;
		l->tid = l->tid_dl = l->tid_ul = l->active = l->assoc = -1;
		l->rssi = l->tx_phy = l->rx_phy = l->tx_rspec = l->rx_rspec = 0;
		memset(&l->sta, 0, sizeof(l->sta));
		l->rssi_src = l->reason = l->tid_src = NULL;
		if (slot != j || id != slot || r->unit[j] != l->unit || l->bss)
			l->reason = "topology";
		l->verified = g.verified[i];
		l->lookup = g.lookup[i];
		l->msi = !peer ? (l->verified ? "sta" : "missing") :
			g.secondary[i] ? "secondary" : "primary";
		if (g.issue[i]) l->reason = g.issue[i];
		if (l->verified) {
			n->observed.age[slot] = g.sta[i].in;
			if (!(g.sta[i].flags & WL_STA_AUTHO) && !l->reason)
				l->reason = "sta_unauthorized";
		}
		/* An existing owned restriction may still be restored on a
		 * matching SCB and exact previous association after stats loss. */
		if (peer && !l->verified && !n->owned && !l->reason)
			l->reason = "sta_unverified";
		if (!peer && !l->reason && !g.inferred[i]) l->reason = "msi_missing";
		if (peer) {
			n->observed.peer[slot] = l->sta = now.station = peer->ea;
			n->observed.aid[slot] = peer->aid;
			l->active = peer->active_link_map;
			l->assoc = peer->assoc_linkid_bmp;
			if (!valid && !l->reason && (l->active != active || l->assoc != hint))
				l->reason = "bitmap";
			l->tid_src = "msi";
			l->tid_ul = peer->ttlm[EHT_TID_MAP_DIR_UPLINK];
			l->tid_dl = peer->ttlm[EHT_TID_MAP_DIR_DNLINK];
		} else if (l->verified) {
			l->sta = g.sta[i].ea;
			if (g.inferred[i]) {
				n->observed.peer[slot] = l->sta;
				n->observed.aid[slot] = g.peer[i].aid;
				if (readback > 0 && id < SH_LINKS) {
					l->tid_src = "peer";
					l->tid_ul = tids[id][EHT_TID_MAP_DIR_UPLINK];
					l->tid_dl = tids[id][EHT_TID_MAP_DIR_DNLINK];
				} else if (!l->reason) l->reason = readback < 0 ? "tid" : "tid_missing";
			}
		}
		if (l->tid_src) {
			if (l->tid_ul == l->tid_dl) l->tid = l->tid_ul;
			if (l->tid != SH_FULL && l->tid != SH_LIMIT) l->reason = "tid";
		}
		if (!slot) n->assoc = l->assoc;
		else if (n->assoc != l->assoc) n->assoc = -1;
		if (l->reason) {
			if (!n->reason) n->reason = l->reason;
			n->control = 0;
		}
		usable = id < SH_LINKS && (active & (1 << id));
		if (ok && usable) {
			l->rssi = sh_rssi(&g.stats.rssi_perlink[id]);
			if (l->rssi) l->rssi_src = "scb";
			now.tx = g.stats.tx_pkts[id];
			now.rx = g.stats.rx_pkts[id];
			now.scb = g.scb_source;
		}
		now.channel = local->chspec;
		now.members = n->effective_assoc;
		now.cap = n->observed.cap;
		now.mld = n->observed.mld;
		now.timestamp = radio->timestamp;
		now.sampled = sampled;
		if (peer && id < SH_LINKS && (peer->active_link_map & (1 << id))) {
			sta = sh_station(&g.sta[i], &now, l, l->verified);
			if ((!ok || g.local || g.alias || g.secondary[i]) && !sta) {
				/* Missing counters invalidate scoring. An exact owned
				 * association may still need a full-map restore. */
				if (!n->owned || !l->verified) n->control = 0;
				if (!l->reason) l->reason = "no_sta";
				if (!n->reason) n->reason = l->reason;
			}
		} else if (!peer && l->verified && !g.issue[i]) {
			sta = sh_station(&g.sta[i], &now, l, 1);
			if (!sta && !n->owned) n->control = 0;
		}
		now.valid = sta && l->txop >= 0;
		if (!l->reason && g.scb && !(valid && !strcmp(g.scb, "scb_zero"))) l->reason = g.scb;
		if (!l->reason && !usable) l->reason = valid && g.active != g.assoc ? "partial_active" : "bitmap";
		if (!l->reason && !sta) l->reason = "no_sta";
		if (!l->reason && !l->rssi) l->reason = "no_rssi";
		if (!sh_delta(l, now)) {
			fresh = 0;
			if (!l->reason) l->reason = l->txop < 0 ? "stale" : "warming";
		}
		if (!l->rssi || !usable || (l->rssi_src && !strcmp(l->rssi_src, "last")))
			fresh = 0;
		if (!l->reason && l->retry < 0) l->reason = "low_traffic";
		if (!l->reason && l->windows >= 2 && l->stability < 60) l->reason = "unstable";
	}
	if (n->count != count) n->assoc = -1;
	for (j = n->count; j < SH_LINKS; j++) n->link[j].prev.valid = 0;
	if (n->owned && (n->effective_assoc != SH_ALL(n->owner.report.count) ||
			 !sh_same_association(&n->observed, &n->owner))) {
		/* Never write into a new session. Discard the old claim only
		 * after all current members independently prove authorization
		 * and a complete bilateral FF map. On a membership change the
		 * new group must also have one consistent association ID. */
		int changed = n->observed.report.count != n->owner.report.count;
		if (n->control && active == all && sh_readback(n,all) &&
		    sh_same_endpoints(&n->observed,&n->owner)) {
			for (i=0; i<n->count; i++)
				if (!g.verified[i] || !(g.sta[i].flags & WL_STA_AUTHO) ||
				    (changed && ((g.sta[i].aid ^ g.sta[0].aid) & 0x3fff))) break;
			if (i == n->count) sh_retire(n);
		}
		n->control = 0;
		if (valid) n->reason = n->owned ? "identity" : "warming";
	} else if (n->owned) {
		/* An AID may be reused on reassociation. Never replay the old
		 * full-map restore to a new session with the same addresses. */
		for (i=0; i<n->count; i++) {
			if (!g.verified[i]) continue;
			if (n->observed.age[i] < n->owner.age[i]) {
				sh_retire(n);
				break;
			}
			n->owner.age[i] = n->observed.age[i];
		}
	}
	/* Diagnose partial activity only on a validated association. A raw
	 * one-bit report with a missing member remains uncorroborated. */
	if (!valid && ok && active != all && g.reason && !strcmp(g.reason,"msi_missing") &&
	    __builtin_popcount(g.reported_assoc) < 2) n->reason = "bitmap";
	if (valid && ok && active != (int)g.assoc) {
		int expect = n->retry_re ? all : n->requested;
		/* An unacknowledged reduction may have reached CAP even if
		 * both the IPC and immediate CAP rollback failed. */
		if (!expect && n->pending && n->limited) expect = all ^ n->limited;
		n->reopen = n->control && n->owned && n->limited &&
			active == n->limited && !(active & (active - 1)) &&
			(expect == (all ^ active) || expect == all) && sh_readback(n, expect);
		n->control = 0;
		if (!n->reason) n->reason = "partial_active";
	}
	if (!n->reason && g.scb && !(valid && !strcmp(g.scb, "scb_zero"))) n->reason = g.scb;
	return fresh && n->control && active == all;
}

static int sh_wait(int fd, short events, long long deadline)
{
	struct pollfd p = {fd, events, 0};
	long long left;
	while ((left = deadline - sh_time()) > 0) {
		int ret = poll(&p, 1, (int)left);
		if (ret < 0 && errno == EINTR)
			continue;
		return ret > 0 && (p.revents & events);
	}
	return 0;
}

static int sh_send(const char *data)
{
	struct sockaddr_un addr = { .sun_family = AF_UNIX, .sun_path = SH_CFG_SOCKET };
	long long end = sh_time() + 150;
	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
	size_t left = strlen(data);
	if (fd < 0)
		return 0;
	if (connect(fd, (void *)&addr, sizeof(addr)) < 0) {
		int err = 0;
		socklen_t len = sizeof(err);
		if (errno != EINPROGRESS || !sh_wait(fd, POLLOUT, end) ||
		    getsockopt(fd, SOL_SOCKET, SO_ERROR, &err, &len) || err)
			goto done;
	}
	while (left && sh_wait(fd, POLLOUT, end)) {
		ssize_t sent = send(fd, data, left, MSG_NOSIGNAL);
		if (sent < 0 && (errno == EINTR || errno == EAGAIN))
			continue;
		if (sent <= 0)
			break;
		data += sent;
		left -= sent;
	}
done:
	close(fd);
	return left == 0;
}

static int sh_masks(struct sh_node *n, int set, uint8 *tids)
{
	int i, ul = 0, dl = 0;
	if (n->count < 2 || n->count > SH_LINKS ||
	    n->count != n->report.count || (set & ~SH_ALL(n->count)) ||
	    (!n->control && !(n->reopen && n->owned && set == SH_ALL(n->count) &&
			       n->requested != set && !(n->failures && n->wait))))
		return 0;
	for (i = 0; i < n->count; i++) {
		if (n->link[i].id != i || n->link[i].unit != n->report.unit[i])
			return 0;
		/* sh_set_cap_tidmap mirrors this byte to both directions.
		 * cfg_client likewise uses -d 2, with 256=FF and 192=F0. */
		tids[i] = (set & (1 << i)) ? SH_FULL : SH_LIMIT;
		ul |= tids[i];
		dl |= tids[i];
	}
	return ul == SH_FULL && dl == SH_FULL;
}

/* No ACK exists in this IPC. Only publish requested after both local
 * calls succeeded. On a partial write immediately try to reopen CAP and
 * keep retrying the two-sided full map with bounded backoff. */
static int sh_request(struct sh_node *n, int set, const struct sh_config *c)
{
	/* The BT10 CAP helper builds all four SDK rows before copying
	 * exactly count rows into the peer-specific TID map. */
	uint8 tids[MAX_MLO_LINKS] = {0};
	char mac[18], msg[192];
	int i, len, all = SH_ALL(n->count);
	/* Never overwrite a different, externally imposed TID policy. */
	if (n->owned && n->limited && !sh_readback(n,all) &&
	    !sh_readback(n,all ^ n->limited)) return 0;
	if (!sh_masks(n, set, tids) ||
	    (set != all && (!c->enabled || stopping || n->owned || !sh_readback(n,all))) ||
	    (set == all && !n->owned))
		return 0;
	sh_format(&n->report.mac, mac);
	len = snprintf(msg, sizeof(msg), "{\"SMARTHAUL\":{\"eid\":4,\"re_mac\":\"%s\",\"tidmap_info\":{", mac);
	for (i = 0; i < n->count; i++)
		len += snprintf(msg + len, sizeof(msg) - len, "%s\"%d\":%d",
				i ? "," : "", n->report.unit[i], tids[i] == SH_FULL ? 256 : 192);
	strcpy(msg + len, "}}}");
	n->candidate = n->hits = n->idle = n->held = 0;
	/* After CAP reopened, retry only the undelivered IPC while CAP
	 * readback is still FF. Never send a second partial-topology write. */
	if (!(n->retry_re && set == all && sh_readback(n, all)) &&
	    sh_set_cap_tidmap(n->count, n->link[0].unit, tids, &n->observed.mld))
		goto failed;
	if (!n->owned) {
		n->owner = n->observed;
		n->base_rtt = n->rtt_us;
		n->base_tail = n->rtt_tail_us;
		n->busy = 0;
		n->checked_stamp = n->rtt_stamp;
		n->slow = 0;
	}
	n->owned = 1;
	/* Remember what actually reached CAP, independent of IPC delivery.
	 * Track exponential reprobe backoff across consecutive re-restrictions
	 * of the same degraded auxiliary link (30s -> 60s -> 120s -> 240s). */
	if (set != all) {
		int lim = all ^ set;
		if (n->reprobe_open && lim == n->last_limited) {
			if (n->backoff_level < 3)
				n->backoff_level++;
		} else if (lim != n->last_limited) {
			n->backoff_level = 0;
		}
		n->limited = lim;
		n->last_limited = lim;
		n->reprobe_open = 0;
		n->clean_hits = 0;
		n->open_healthy = 0;
	} else {
		n->clean_hits = 0;
	}
	if (!sh_send(msg)) {
		n->retry_re = set == all;
		if (set != all) {
			memset(tids, SH_FULL, n->count);
			sh_set_cap_tidmap(n->count, n->link[0].unit, tids, &n->observed.mld);
		}
		n->requested = 0;
		goto failed;
	}
	n->retry_re = 0;
	n->requested = set;
	n->pending = set == all; /* wait for CAP readback */
	n->wait = set == all ? 2 : c->cooldown;
	n->failures = 0;
	return 1;
failed:
	n->pending = n->owned;
	if (!n->failures)
		syslog(LOG_WARNING, "smarthaul: CAP or cfgmnt request failed, backing off");
	if (n->failures < 5)
		n->failures++;
	n->wait = 1 << n->failures;
	return 0;
}

static int sh_matches(const struct sh_node *n, int set)
{
	return n->control && sh_readback(n, set);
}

/* Q8 fixed-point log2(x) via clz (no floating point; returns 0 for x == 0). */
static int sh_log2_q8(uint32 x)
{
	int exp;
	uint32 frac;
	if (!x) return 0;
	exp = 31 - __builtin_clz(x);
	if (exp >= 8)
		frac = (x >> (exp - 8)) & 0xffu;
	else
		frac = (x << (8 - exp)) & 0xffu;
	return (exp << 8) + (int)frac;
}

static int sh_quality(const struct sh_link *l)
{
	/* Eliminate raw RSSI path-loss bias across 6/5/2.4 GHz by using a
	 * saturated SNR term [0..30], Q8 clz log2 effective idle capacity,
	 * and progressive heavy external-busy penalty. Traffic stays a
	 * bounded tie-breaker only. */
	int noise = (l->bgnoise < 0 && l->bgnoise > -127) ? l->bgnoise : -92;
	int snr = l->rssi ? l->rssi - noise : 0;
	int snr_term = snr < 0 ? 0 : snr > 30 ? 30 : snr;
	uint32 bw_mhz = l->bw > 0 ? (uint32)l->bw : 20u;
	uint32 nominal_mbps = l->tx_phy >= 10000 ? l->tx_phy / 1000 : bw_mhz * 10u;
	uint32 eff_cap = l->txop > 0 ? (nominal_mbps * (uint32)l->txop) / 100u : 0;
	int cap_term = eff_cap ? (sh_log2_q8(eff_cap) * 8) >> 8 : 0;
	int ext = l->ext_busy >= 0 ? l->ext_busy : (l->obss >= 0 ? l->obss : 0);
	int ext_pen = ext / 2 + (ext > 30 ? ((ext - 30) * 3) / 2 : 0);
	int q = l->txop + 2 * snr_term + cap_term - ext_pen;
	if (l->retry >= 0)
		q -= l->windows >= 2 ? (l->retry + l->mean_retry) / 2 : l->retry;
	if (l->windows >= 2)
		q -= (100 - l->stability) / 4;
	if (l->exhausted >= 0)
		q -= 2 * l->exhausted;
	return q * 10 + (l->traffic > 900 ? 9 : (int)(l->traffic / 100));
}

static int sh_tx_healthy(const struct sh_link *l, const struct sh_config *c)
{
	/* Neither received traffic nor exhausted frames qualify an anchor. */
	return l->sample.ready && l->sample.successes >= SH_MIN_FRAMES &&
		l->sample.traffic >= SH_MIN_FRAMES &&
		l->exhausted >= 0 && l->exhausted < SH_EXHAUST_WARN &&
		l->retry >= 0 && l->retry < c->retry &&
		(l->windows < 2 || (l->stability >= 60 && l->mean_retry < c->retry));
}

static int sh_healthy(const struct sh_link *l, const struct sh_config *c)
{
	return l->rssi >= -75 && l->txop >= c->high && sh_tx_healthy(l, c);
}

/* Score the best safe single reduction. A restricted link can never be
 * the anchor. Reopen before moving the restriction to another link. */
static int sh_score(struct sh_node *n, const struct sh_config *c, int *next)
{
	int i, anchor = -1, best = 0, all = SH_ALL(n->count);
	int current = n->owned ? n->requested : all;
	for (i = 0; i < n->count; i++) {
		if (!(current & (1 << i)) || (c->mode == 1 && i != c->anchor))
			continue;
		if (sh_healthy(&n->link[i], c) &&
		    (anchor < 0 || sh_quality(&n->link[i]) > sh_quality(&n->link[anchor])))
			anchor = i;
	}
	if (anchor < 0)
		return 0;
	for (i = 0; i < n->count; i++) {
		struct sh_link *l = &n->link[i];
		int score, poor;
		if (i == anchor)
			continue;
		if (!(current & (1 << i))) {
			if (l->txop >= c->high && l->rssi >= -75 &&
			    l->exhausted < SH_EXHAUST_WARN && l->retry < c->retry) {
				*next = all;
				return 2000 + l->txop;
			}
			continue;
		}
		/* Preserve useful parallel traffic even if RSSI/CCA are poor.
		 * Two measured intervals and low loss are required. */
		if (l->windows >= 2 && (l->mean_tx >= 50000 || l->mean_rx >= 50000) &&
		    l->mean_retry < c->retry && l->retry >= 0 && l->retry < c->retry &&
		    l->exhausted >= 0 && l->exhausted < SH_EXHAUST_WARN)
			continue;
		/* Avoid concentrating traffic on an already busy anchor. PHY
		 * rates are an upper bound, never an estimate of goodput. */
		if (l->windows >= 2 && n->link[anchor].windows >= 2) {
			struct sh_link *a = &n->link[anchor];
			if ((a->tx_phy && l->mean_tx + a->mean_tx > a->tx_phy * 7 / 10) ||
			    (a->rx_phy && l->mean_rx + a->mean_rx > a->rx_phy * 7 / 10))
				continue;
		}
		if (current != all || (l->exhausted < SH_EXHAUST_HIGH &&
		    (l->sample.traffic < SH_MIN_FRAMES || l->retry < 0)))
			continue;
		/* Severe exhaustion is sufficient evidence even when the retry
		 * counter is missing or no successful traffic was observed.
		 * Preventive narrowing: when the anchor is ultra-clean and an
		 * auxiliary link suffers persistent heavy external busy, narrow
		 * the congested auxiliary link after min_cnt consecutive cycles. */
		{
			struct sh_link *a = &n->link[anchor];
			int ext = l->ext_busy >= 0 ? l->ext_busy : l->obss;
			int anchor_clean = a->txop >= 75 && a->ext_busy >= 0 && a->ext_busy <= 15;
			int preventive = anchor_clean && ext >= 0 &&
				((ext >= 45 && l->txop >= 0 && l->txop <= 50) || ext >= 60);
			poor = (l->txop <= c->low) + (l->rssi <= -78) +
				(l->retry >= c->retry) + (ext >= 50) +
				(l->exhausted >= SH_EXHAUST_WARN) + (l->exhausted >= SH_EXHAUST_HIGH);
			score = sh_quality(a) - sh_quality(l);
			if ((poor >= 2 || preventive) && score >= 150 && score > best) {
				best = score;
				*next = current & ~(1 << i);
			}
		}
	}
	return best;
}

static int sh_reprobe_ticks(const struct sh_node *n)
{
	int base = n->count == 2 ? SH_RECHECK / 2 : SH_RECHECK;
	int level = n->backoff_level < 0 ? 0 : n->backoff_level > 3 ? 3 : n->backoff_level;
	int limit = base << level;
	return limit > SH_RECHECK_MAX ? SH_RECHECK_MAX : limit;
}

static int sh_prepare(struct sh_node *n, const struct sh_config *c, int fresh)
{
	int next = 0, score = 0, all = SH_ALL(n->count), i, healthy = 0, sig_healthy = 0, high_load = 0;
	int passive_clean = 0, passive_congested = 0, has_restricted = 0;
	if (!c->enabled) {
		n->reprobe_open = 0;
		n->open_healthy = 0;
		n->backoff_level = 0;
		n->last_limited = 0;
	}
	if (n->owned && n->requested == all &&
	    (n->control || n->reopen) && sh_readback(n, all)) {
		int reprobe = n->reprobe_open;
		n->owned = n->pending = n->limited = n->reopen = n->retry_re = 0;
		n->clean_hits = 0;
		/* Active reprobe uses a short observation cooldown (2 ticks + 3
		 * confirmations = 5 ticks) to keep open duty cycle <= 10%;
		 * safety and clean recoveries retain the full open interval. */
		n->wait = reprobe ?
			(c->cooldown < SH_REPROBE_COOLDOWN ? c->cooldown : SH_REPROBE_COOLDOWN) :
			(n->count == 2 && c->cooldown < SH_RECHECK/2 ?
			 SH_RECHECK/2 : c->cooldown);
	}
	if (n->owned && (!fresh || !c->enabled || !sh_matches(n, n->requested))) {
		if (!n->pending) {
			n->wait = 0; /* recovery bypasses normal cooldown */
			n->reprobe_open = 0;
		}
		n->pending = 1;
		if (!c->enabled)
			n->reprobe_open = 0;
	}
	if (n->owned && !n->pending) {
		passive_clean = 1;
		passive_congested = 1;
		for (i = 0; i < n->count; i++) {
			struct sh_link *l = &n->link[i];
			/* Reopen early on a productive restricted path or rising
			 * retries under load. Shared RTT cannot identify a bad link. */
			if (l->windows >= 2 && l->sample.ready &&
			    (l->mean_tx >= 50000 || l->mean_rx >= 50000) &&
			    ((!(n->requested & (1 << i)) && sh_tx_healthy(l,c)) ||
			     ((n->requested & (1 << i)) && l->mean_retry >= c->retry)))
				high_load = 1;
			if ((n->requested & (1 << i)) && l->windows >= 2 &&
			    ((l->tx_phy && l->mean_tx > l->tx_phy * 8 / 10) ||
			     (l->rx_phy && l->mean_rx > l->rx_phy * 8 / 10))) high_load = 1;
			if ((n->requested & (1 << i)) && (c->mode != 1 || c->anchor == i)) {
				if (l->rssi > -78 && l->txop > c->low &&
				    (l->ext_busy < 0 || l->ext_busy < 55))
					sig_healthy = 1;
				if (l->rssi > -78 && l->txop > c->low && sh_tx_healthy(l, c))
					healthy = 1;
			}
			if (!(n->requested & (1 << i))) {
				int ext = l->ext_busy >= 0 ? l->ext_busy : l->obss;
				has_restricted = 1;
				if (!(ext >= 0 && ext <= 25 && l->txop >= 65 &&
				      l->rssi >= -75 &&
				      (l->exhausted < 0 || l->exhausted < SH_EXHAUST_WARN)))
					passive_clean = 0;
				if (!(l->txop >= 0 && (ext >= 45 || l->txop <= c->low)))
					passive_congested = 0;
			}
		}
		n->busy = high_load ? n->busy + 1 : 0;
		n->clean_hits = (has_restricted && passive_clean) ? n->clean_hits + 1 : 0;
		/* Do not count the same daemon reading twice. Only a consistent
		 * post-change RTT regression may restore the original full map. */
		if (!n->rtt_us) n->slow = 0;
		else if (n->base_rtt > 0 && n->rtt_stamp > n->checked_stamp) {
			n->checked_stamp = n->rtt_stamp;
			/* The overlapping tail window alone cannot establish a new
			 * regression: require an elevated current RTT as well. */
			int tail = n->base_tail > 0 && n->rtt_tail_us > 2*n->base_tail + 5000 &&
				n->rtt_us > n->base_rtt + 3000;
			n->slow = tail || n->rtt_us > 2*n->base_rtt + 5000 ? n->slow + 1 : 0;
		}
		/* Immediate 1-cycle fail-open if anchor signal/airtime degrades.
		 * Early passive CCA hysteresis recovery after 2 clean cycles.
		 * Passive CCA-gated silent backoff continuation under persistent
		 * high external congestion; active reprobe only when CCA clears
		 * the hard congestion zone. */
		n->idle = healthy ? 0 : n->idle + 1;
		if (!sig_healthy || n->slow >= 2 || n->busy >= 2 || n->idle >= c->hits) {
			n->pending = 1;
			n->wait = 0;
			n->reprobe_open = 0;
			n->backoff_level = 0;
		} else if (n->clean_hits >= 2) {
			n->pending = 1;
			n->wait = 0;
			n->reprobe_open = 0;
			n->backoff_level = 0;
			n->clean_hits = 0;
		} else if (++n->held >= sh_reprobe_ticks(n)) {
			if (healthy && has_restricted && passive_congested) {
				if (n->backoff_level < 3)
					n->backoff_level++;
				n->held = 0;
			} else {
				n->pending = 1;
				n->wait = 0;
				n->reprobe_open = 1;
			}
		}
	}
	if (n->wait)
		n->wait--;
	else if (n->pending && (n->control || n->reopen))
		sh_request(n, all, c);
	else if (fresh && c->enabled && !n->pending && (n->owned || sh_matches(n, all))) {
		if (n->hits && n->link[0].prev.sampled - n->last_hit > SH_SAMPLE_MAX_MS)
			n->hits = 0;
		score = sh_score(n, c, &next);
		if (!n->owned && n->control && !score && !n->hits &&
		    (n->backoff_level > 0 || n->reprobe_open)) {
			/* Staying open and healthy resets reprobe backoff and reprobe_open. */
			if (++n->open_healthy >= (n->count == 2 ? SH_RECHECK / 2 : SH_RECHECK)) {
				n->backoff_level = 0;
				n->last_limited = 0;
				n->reprobe_open = 0;
				n->open_healthy = 0;
			}
		} else if (score) {
			n->open_healthy = 0;
		}
		/* A third link that is still filling its sample must not
		 * block two ready links. If either voter is waiting, keep
		 * but never advance its streak. Idle and stale votes expire. */
		if (!score && !n->owned && n->hits) {
			int target = 0, anchor = 0, waiting = 0;
			for (i=0; i<n->count; i++) {
				struct sh_link *l = &n->link[i];
				if (!l->successes && !l->drops) continue;
				if (!(n->candidate & (1 << i))) {
					target = 1;
					if (!l->sample.ready) waiting = 1;
				} else if ((c->mode != 1 || c->anchor == i) &&
					   l->rssi >= -75 && l->txop >= c->high &&
					   (!l->sample.ready || sh_tx_healthy(l,c))) {
					anchor = 1;
					if (!l->sample.ready) waiting = 1;
				}
			}
			if (target && anchor && waiting) return 0;
		}
	}
	if (score) n->last_hit = n->link[0].prev.sampled;
	if (!score || n->candidate != next)
		n->hits = 0;
	n->candidate = next;
	if (score && n->hits < c->hits)
		n->hits++;
	return n->hits >= c->hits ? score : 0;
}

/* Last successful PHY rates (kbps) and rate specifications from sta_info.
 * HE/EHT encode the same guard interval in different LTF+GI slots. */
static void sh_phy(FILE *out, const char *prefix, uint32 kbps, uint32 spec)
{
	static const int he[] = {800,800,1600,3200};
	static const int eht[] = {800,1600,800,3200};
	int mcs, nss, gi;
	if (!kbps) return;
	fprintf(out, ",\"%s_phy\":%u", prefix, kbps);
	if (RSPEC_ISHT(spec)) {
		if (RSPEC_HT_MCS(spec) > 31) return;
		nss = RSPEC_HT_NSS(spec)+1;
		mcs = RSPEC_HT_1SS_MCS(spec);
		gi = RSPEC_ISSGI(spec) ? 400 : 800;
	} else if (RSPEC_GE_VHT(spec)) {
		mcs = RSPEC_GE_VHT_MCS(spec);
		nss = RSPEC_GE_VHT_NSS(spec);
		if (mcs > (RSPEC_ISEHT(spec) ? 13 : 11) || nss < 1 || nss > 4) return;
		if (RSPEC_ISEHT(spec))
			gi = eht[RSPEC_EHT_LTF_GI(spec)];
		else if (RSPEC_ISHE(spec))
			gi = he[RSPEC_HE_LTF_GI(spec)];
		else
			gi = RSPEC_ISSGI(spec) ? 400 : 800;
	} else return;
	fprintf(out, ",\"%s_mcs\":%d,\"%s_nss\":%d,\"%s_gi\":%d",
		prefix, mcs, prefix, nss, prefix, gi);
}

static const char *sh_reason(struct sh_node *n, const struct sh_config *c)
{
	int i;
	if (n->owned && n->control && n->slow >= 2) return "latency";
	if (n->owned && n->control && n->requested && !sh_readback(n,n->requested))
		return "readback";
	if (n->reason) return n->reason;
	if (n->pending) return "pending";
	if (!c->enabled) return "disabled";
	if (n->wait) return "cooldown";
	if (!n->owned && !sh_readback(n, SH_ALL(n->count))) return "tid";
	for (i = 0; i < n->count; i++)
		if (n->link[i].reason) return n->link[i].reason;
	return "ready";
}

static void sh_observation(FILE *out, struct sh_link *l)
{
	char mac[18];
	sh_format(&l->bssid, mac);
	fprintf(out, ",\"bss\":%d,\"bssid\":\"%s\",\"reason\":\"%s\",\"windows\":%d",
		l->bss, mac, l->reason ? l->reason : "ready", l->windows);
	if (l->channel)
		fprintf(out, ",\"channel\":%d,\"bw\":%d", l->channel, l->bw);
	fprintf(out, ",\"msi\":\"%s\",\"verified\":%d", l->msi, l->verified);
	if (l->lookup) fprintf(out, ",\"lookup\":\"%s\"", l->lookup);
	if (sh_unicast(&l->sta)) {
		sh_format(&l->sta, mac);
		fprintf(out, ",\"sta\":\"%s\"", mac);
		if (l->active >= 0)
			fprintf(out, ",\"active\":%d,\"assoc\":%d", l->active, l->assoc);
		if (l->tid_src)
			fprintf(out, ",\"tid_src\":\"%s\",\"tid_ul\":%d,\"tid_dl\":%d",
				l->tid_src, l->tid_ul, l->tid_dl);
	}
	if (l->rssi_src)
		fprintf(out, ",\"rssi_src\":\"%s\"", l->rssi_src);
	sh_phy(out, "tx", l->tx_phy, l->tx_rspec);
	sh_phy(out, "rx", l->rx_phy, l->rx_rspec);
	if (l->ms) {
		const struct sh_sample_counts *a = &l->sample;
		fprintf(out, ",\"sample_ms\":%u,\"sample_successes\":%u,\"sample_drops\":%u,"
			"\"sample_retries\":%u,\"sample_frames\":%llu,\"sample_ready\":%d",
			a->ms,a->successes,a->drops,a->retries,
			(unsigned long long)a->successes+a->drops,a->ready);
		fprintf(out, ",\"ms\":%u,\"stats_src\":\"%s\",\"tx_pkts\":%u,\"rx_pkts\":%u,"
			"\"successes\":%u,\"retries\":%u,\"drops\":%u", l->ms,
			l->prev.scb ? "scb" : "sta", l->tx_pkts, l->rx_pkts,
			l->successes, l->retries, l->drops);
		/* A zero byte counter despite packet progress is unavailable. */
		if (l->tx_bytes || (!l->tx_pkts && !l->successes))
			fprintf(out, ",\"tx_bytes\":%llu,\"tx_kbps\":%u",
				(unsigned long long)l->tx_bytes, l->tx_kbps);
		if (l->rx_bytes || !l->rx_pkts)
			fprintf(out, ",\"rx_bytes\":%llu,\"rx_kbps\":%u",
				(unsigned long long)l->rx_bytes, l->rx_kbps);
	}
	if (l->windows >= 2)
		fprintf(out, ",\"stability\":%d", l->stability);
}

static void sh_publish(const struct sh_config *c)
{
	char path[] = SH_STATUS ".XXXXXX";
	long long now_ms = SH_SAMPLE_TIME();
	int fd = mkstemp(path), i, j, comma = 0, failed;
	FILE *out;
	if (fd < 0)
		return;
	if (fchmod(fd, 0600) || !(out = fdopen(fd, "w"))) {
		close(fd);
		unlink(path);
		return;
	}
	fprintf(out, "{\"uptime\":%lld,\"enabled\":%d,\"nodes\":[", now_ms/1000, c->enabled);
	for (i = 0; i < SH_NODES; i++) {
		struct sh_node *n = &nodes[i];
		char mac[18];
		int rtt_fresh;
		if (!n->present)
			continue;
		rtt_fresh = (n->rtt_stamp > 0 && now_ms >= n->rtt_stamp &&
		             (now_ms - n->rtt_stamp) <= 6000);
		sh_format(&n->report.mac, mac);
		fprintf(out, "%s{\"mac\":\"%s\",\"control\":%d,\"pending\":%d",
			comma ? "," : "", mac, n->control, n->pending || (n->owned && n->requested &&
				!sh_readback(n,n->requested)));
		sh_format(&n->report.mld, mac);
		if (sh_unicast(&n->observed.mld) && !sh_equal(&n->observed.mld,&n->report.mld)) {
			fprintf(out, ",\"reported_mld\":\"%s\"", mac);
			sh_format(&n->observed.mld,mac);
		}
		if (n->scb)
			fprintf(out, ",\"scb\":\"%s\",\"scb_tries\":%u,\"scb_exact\":%u,\"scb_zero\":%u,"
				"\"scb_alias\":%u,\"scb_foreign\":%u,\"scb_local\":%u,\"scb_io\":%u,\"scb_bad\":%u",
				n->scb,n->scb_tries,n->scb_exact,n->scb_zero,n->scb_alias,
				n->scb_foreign,n->scb_local,n->scb_io,n->scb_bad);
		if (n->expected)
			fprintf(out, ",\"expected\":%d,\"expected_count\":%d,\"maps\":\"%s\"",
				n->expected, __builtin_popcount((unsigned)n->expected), n->maps);
		if (n->reported_assoc)
			fprintf(out, ",\"reported_assoc\":%d,\"reported_assoc_count\":%d",
				n->reported_assoc, __builtin_popcount((unsigned)n->reported_assoc));
		if (n->effective_assoc)
			fprintf(out, ",\"effective_assoc\":%d,\"effective_assoc_count\":%d,\"effective_active\":%d,\"effective_active_count\":%d",
				n->effective_assoc, __builtin_popcount((unsigned)n->effective_assoc),
				n->effective_active, __builtin_popcount((unsigned)n->effective_active));
		if (rtt_fresh && n->rtt_tail_us > 0)
			fprintf(out, ",\"rtt_tail_us\":%d,\"rtt_n\":%d", n->rtt_tail_us,n->rtt_n);
		fprintf(out, ",\"mld\":\"%s\",\"reason\":\"%s\",\"hits\":%d,\"wait\":%d",
			mac, sh_reason(n, c), n->hits, n->wait);
		if (n->active >= 0) fprintf(out, ",\"active\":%d", n->active);
		if (n->assoc >= 0) fprintf(out, ",\"assoc\":%d", n->assoc);
		if (rtt_fresh && n->rtt_us > 0) fprintf(out, ",\"rtt_us\":%d", n->rtt_us);
		fputs(",\"links\":[", out);
		comma = 1;
		for (j = 0; j < n->count; j++) {
			struct sh_link *l = &n->link[j];
			fprintf(out, "%s{\"id\":%d,\"unit\":%d,\"band\":%d",
				j ? "," : "", l->id, l->unit, l->band);
			if (l->rssi)
				fprintf(out, ",\"rssi\":%d", l->rssi);
			if (l->txop >= 0) {
				fprintf(out, ",\"txop\":%d,\"obss\":%d", l->txop, l->obss);
				if (l->ext_busy >= 0)
					fprintf(out, ",\"ext_busy\":%d", l->ext_busy);
			}
			if (l->retry >= 0)
				fprintf(out, ",\"retry\":%d", l->retry);
			if (l->exhausted >= 0)
				fprintf(out, ",\"exhausted\":%d", l->exhausted);
			if (l->tid >= 0)
				fprintf(out, ",\"tid\":%d", l->tid);
			if (n->requested && (n->control || n->reopen))
				fprintf(out, ",\"requested\":%d", n->requested & (1 << j) ? SH_FULL : SH_LIMIT);
			sh_observation(out, l);
			fputc('}', out);
		}
		fputs("]}", out);
	}
	fputs("]}\n", out);
	failed = ferror(out);
	if (fclose(out) || failed || rename(path, SH_STATUS))
		unlink(path);
}

static int sh_unique(struct sh_node *n)
{
	int i;
	for (i = 0; i < SH_NODES; i++)
		if (&nodes[i] != n && nodes[i].present &&
		    (sh_equal(&n->report.mld, &nodes[i].report.mld) ||
		     (sh_unicast(&n->observed.mld) &&
		      sh_equal(&n->observed.mld, &nodes[i].observed.mld))))
			return 0;
	return 1;
}

/* Only the event loop enters the sampling path. Reuse the driver's large
 * INFO buffer for releases as well, off the rc stack. */
static struct sh_snapshot snap;

/* bhd measures one RTT per peer, shared by every egress. Match the full
 * direction, management MAC, MLD and unit bitmap. Never score a single
 * link using group RTT. A stale or missing daemon is not a zero RTT. */
static void sh_delay(struct sh_node *n, long long now) __attribute__((noinline));
static void sh_delay(struct sh_node *n, long long now)
{
	static char line[768];
	struct stat st;
	const uint8 *a = n->report.mac.octet, *b = n->observed.mld.octet;
	char want[40], group[40];
	int fd, i, count, records = 0, rtt = 0, units = 0, tail = 0, samples = 0;
	long long stamp;
	FILE *f;
	n->rtt_us = n->rtt_tail_us = n->rtt_n = 0;
	if (n->count < 2 || n->count != __builtin_popcount(n->effective_assoc)) return;
	for (i = 0; i < n->count; i++) units |= 1 << n->link[i].unit;
	snprintf(want, sizeof(want), "d%02x%02x%02x%02x%02x%02x-%02x%02x%02x%02x%02x%02x-%x",
		 a[0],a[1],a[2],a[3],a[4],a[5],b[0],b[1],b[2],b[3],b[4],b[5],units);
	fd = open(SH_BH_STATUS, O_RDONLY | O_NONBLOCK | O_CLOEXEC | O_NOFOLLOW);
	if (fd < 0) return;
	if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != geteuid() ||
	    (st.st_mode & 022) || st.st_size > 16384 || !(f = fdopen(fd, "r"))) {
		close(fd);
		return;
	}
	if (!fgets(line, sizeof(line), f) ||
	    sscanf(line, "uptime_ms=%lld ports=%d", &stamp, &count) != 2 ||
	    stamp <= 0 || stamp > now || now-stamp > 6000 || count <= 0 || count > 24)
		goto done;
	for (i = 0; i < count; ) {
		int us, dt, p95 = 0, size = 0, mask;
		const char *p, *q;
		if (++records > 24 || !fgets(line, sizeof(line), f) || !strchr(line, '\n')) goto done;
		if (!strncmp(line,"node ",5)) continue;
		i++;
		if (sscanf(line, "down dev=%*15s links=%*u group=%39s", group) != 1 ||
		    strcmp(group, want)) continue;
		p = strstr(line, " rtt_us=");
		q = strstr(line, " dt_ms=");
		if (!p || !q || sscanf(p, " rtt_us=%d", &us) != 1 || us < 1 || us > 2000000 ||
		    sscanf(q, " dt_ms=%d", &dt) != 1 || dt <= 0 || dt > 6000 ||
		    (rtt && rtt != us)) goto done;
		p = strstr(line," active_mask=");
		if (p && (sscanf(p," active_mask=%d",&mask) != 1 || mask != units)) goto done;
		p = strstr(line," rtt_p95_us=");
		if (p && (sscanf(p," rtt_p95_us=%d rtt_n=%d",&p95,&size) != 2 ||
		    p95 < 1 || p95 > 2000000 || size < 5 || size > 15)) p95 = size = 0;
		if (rtt && (tail != p95 || samples != size)) goto done;
		tail = p95;
		samples = size;
		rtt = us;
	}
	n->rtt_stamp = stamp;
	n->rtt_us = rtt;
	n->rtt_n = samples;
	n->rtt_tail_us = tail;
done:
	fclose(f);
}

static void sh_tick(const struct sh_config *c, int reset)
{
	wl_mlo_info_v1_t *m = NULL;
	struct sh_node *best = NULL;
	int i, score, high = 0, read = 0;
	for (i = 0; i < SH_NODES; i++) {
		struct sh_node *n = &nodes[i];
		if (!n->present)
			continue;
		if (!read) {
			m = sh_read(&snap);
			read = 1;
		}
		if (reset)
			memset(n->link, 0, sizeof(n->link));
		n->fresh = sh_sample(n, &snap, m);
		sh_delay(n, SH_SAMPLE_TIME());
	}
	/* Resolve every peer before considering a write: a second report can
	 * name the same MLD by one of its individual link addresses. */
	for (i = 0; i < SH_NODES; i++) {
		struct sh_node *n = &nodes[i];
		if (!n->present) continue;
		if (!sh_unique(n)) {
			n->control = n->reopen = n->fresh = 0;
			n->reason = "duplicate";
		}
		score = sh_prepare(n, c, n->fresh);
		if (score > high) {
			best = n;
			high = score;
		}
	}
	/* At most one discretionary change per cycle across the mesh.
	 * Safety restores are independent and are never queued behind it. */
	if (best && sh_configure().enabled)
		sh_request(best, best->candidate, c);
	sh_publish(c);
}

static void sh_release(struct sh_node *n)
{
	struct sh_config c = sh_configure();
	if (!n->owned || !sh_unique(n))
		return;
	sh_sample(n, &snap, sh_read(&snap));
	if (!sh_unique(n) || (!n->control && !n->reopen) || !sh_request(n, SH_ALL(n->count), &c))
		syslog(LOG_WARNING, "smarthaul: cannot confirm topology or request full map on removal");
}

static void sh_event(json_object *root)
{
	json_object *cfg = sh_get(root, "CFG");
	struct sh_report report = {0};
	struct sh_node *n = NULL, *empty = NULL;
	int i, eid = sh_int(cfg, "eid");
	if (eid < 1 || eid > 3 || !sh_mac(sh_get(cfg, "re_mac"), &report.mac))
		return;
	for (i = 0; i < SH_NODES; i++) {
		if (!nodes[i].present)
			empty = &nodes[i];
		else if (sh_equal(&nodes[i].report.mac, &report.mac))
			n = &nodes[i];
	}
	if (eid == 3) {
		if (n) {
			sh_release(n);
			memset(n, 0, sizeof(*n));
		}
		return;
	}
	if (!sh_parse(sh_get(cfg, "device_info"), &report)) {
		/* Do not steer from a stale report after a partial update. */
		if (n) {
			n->report.count = n->count = n->control = n->hits = 0;
			n->pending = n->owned;
			memset(n->link, 0, sizeof(n->link));
		}
		return;
	}
	if (!n)
		n = empty;
	if (!n || (n->present && !memcmp(&n->report, &report, sizeof(report))))
		return;
	/* A changed identity must never receive the old peer's pending
	 * mapping. If only the report changed, revalidate before reopening. */
	if (!n->present || !sh_equal(&n->report.mld, &report.mld)) {
		if (n->owned)
			syslog(LOG_WARNING, "smarthaul: MLD changed, retiring old request without replay");
		memset(n, 0, sizeof(*n));
	} else {
		n->pending = n->owned;
		n->count = n->control = n->hits = n->requested = n->wait = 0;
		n->backoff_level = n->last_limited = n->reprobe_open = n->open_healthy = 0;
		memset(n->link, 0, sizeof(n->link));
	}
	n->present = 1;
	n->report = report;
}

static void sh_receive(int fd) __attribute__((noinline));
static void sh_receive(int fd)
{
	static char buf[4096];
	size_t used = 0;
	long long end = sh_time() + 150;
	while (!stopping && used < sizeof(buf)-1 && sh_wait(fd, POLLIN, end)) {
		ssize_t got = recv(fd, buf + used, sizeof(buf)-1-used, MSG_DONTWAIT);
		json_object *root;
		if (got < 0 && errno == EINTR)
			continue;
		if (got <= 0)
			break;
		used += got;
		buf[used] = 0;
		root = json_tokener_parse(buf);
		if (root) {
			sh_event(root);
			json_object_put(root);
			break;
		}
	}
}

static int sh_listen(void)
{
	struct sockaddr_un addr = { .sun_family = AF_UNIX, .sun_path = SH_SOCKET };
	int fd = socket(AF_UNIX, SOCK_STREAM | SOCK_NONBLOCK | SOCK_CLOEXEC, 0);
	if (fd >= 0) {
		unlink(SH_SOCKET);
		if (!bind(fd, (void *)&addr, sizeof(addr)) &&
		    !chmod(SH_SOCKET, 0600) && !listen(fd, 16))
			return fd;
		close(fd);
	}
	return -1;
}

struct sh_idle_dev {
	char name[16];
	unsigned ifindex;
	uint64_t tx;
	uint64_t rx;
};

struct sh_idle_state {
	int count;
	struct sh_idle_dev dev[SH_IDLE_DEVS];
	long long last_check_ms;
	long long last_full_ms;
	unsigned stable_rounds;
	int backed_off;
	int dirty;
};

static struct sh_idle_state sh_idle;
static struct sh_idle_dev sh_idle_cur[SH_IDLE_DEVS];

static int sh_idle_dev_match(const char *name)
{
	if (!name || !*name || strlen(name) >= 16)
		return 0;
	if (!strncmp(name, "wl", 2) && name[2] >= '0' && name[2] <= '2' && !name[3])
		return 1;
	if (!strncmp(name, "wds", 3) && name[3] >= '0' && name[3] <= '9')
		return 1;
	return 0;
}

static int sh_idle_read_u64(const char *dir, const char *dev, const char *leaf, uint64_t *out)
{
	char path[96], buf[64];
	char *end = NULL;
	unsigned long long v = 0;
	int len;
	FILE *fp;
	len = snprintf(path, sizeof(path), "%s/%s/%s", dir, dev, leaf);
	if (len <= 0 || (size_t)len >= sizeof(path))
		return -1;
	fp = fopen(path, "r");
	if (!fp)
		return -1;
	if (!fgets(buf, sizeof(buf), fp)) {
		fclose(fp);
		return -1;
	}
	fclose(fp);
	if (!isdigit((unsigned char)buf[0]))
		return -1;
	errno = 0;
	v = strtoull(buf, &end, 10);
	if (errno || !end || end == buf)
		return -1;
	while (*end == ' ' || *end == '\t' || *end == '\r' || *end == '\n')
		end++;
	if (*end != '\0')
		return -1;
	*out = (uint64_t)v;
	return 0;
}

static uint64_t sh_add_sat_u64(uint64_t a, uint64_t b)
{
	return (a > UINT64_MAX - b) ? UINT64_MAX : (a + b);
}

static long long sh_idle_backoff_budget(int cycle_ms)
{
	long long guard = (long long)cycle_ms + 3000LL;
	long long limit;
	if (cycle_ms <= 0 || (long long)SH_SAMPLE_MAX_MS <= guard)
		return 0;
	limit = (long long)SH_SAMPLE_MAX_MS - guard;
	return limit < SH_IDLE_BACKOFF_MS ? limit : SH_IDLE_BACKOFF_MS;
}

static int sh_idle_scan_devs(struct sh_idle_dev *out, int max_out) __attribute__((noinline));
static int sh_idle_scan_devs(struct sh_idle_dev *out, int max_out)
{
	DIR *dp = opendir(SH_SYS_NET);
	struct dirent *de;
	int n = 0, i, j;

	if (!dp)
		return -1;
	while ((de = readdir(dp)) != NULL && n < max_out) {
		uint64_t idx = 0, tx = 0, rx = 0;
		if (!sh_idle_dev_match(de->d_name))
			continue;
		if (sh_idle_read_u64(SH_SYS_NET, de->d_name, "ifindex", &idx) != 0 ||
		    sh_idle_read_u64(SH_SYS_NET, de->d_name, "statistics/tx_bytes", &tx) != 0 ||
		    sh_idle_read_u64(SH_SYS_NET, de->d_name, "statistics/rx_bytes", &rx) != 0)
			continue;
		snprintf(out[n].name, sizeof(out[n].name), "%.15s", de->d_name);
		out[n].ifindex = (unsigned)idx;
		out[n].tx = tx;
		out[n].rx = rx;
		n++;
	}
	closedir(dp);
	for (i = 0; i < n; i++) {
		for (j = i + 1; j < n; j++) {
			if (strcmp(out[j].name, out[i].name) < 0) {
				struct sh_idle_dev tmp = out[i];
				out[i] = out[j];
				out[j] = tmp;
			}
		}
	}
	return n;
}

static int sh_nodes_steady_idle(void)
{
	int i, present = 0;
	for (i = 0; i < SH_NODES; i++) {
		const struct sh_node *n = &nodes[i];
		if (!n->present)
			continue;
		present++;
		if (!n->fresh || !n->control || n->owned || n->pending || n->limited ||
		    n->requested || n->reopen || n->hits || n->wait)
			return 0;
		if (!n->effective_assoc || n->effective_active != n->effective_assoc)
			return 0;
	}
	return present > 0;
}

static int sh_idle_check_quiet(long long now, int cycle_ms) __attribute__((noinline));
static int sh_idle_check_quiet(long long now, int cycle_ms)
{
	long long budget = sh_idle_backoff_budget(cycle_ms);
	uint64_t delta_bytes = 0, kbit;
	long long dt_ms;
	int n, i;

	if (budget <= 0 || sh_idle.dirty || sh_idle.stable_rounds < SH_IDLE_MIN_ROUNDS ||
	    !sh_nodes_steady_idle())
		return 0;
	if (now < sh_idle.last_check_ms || now < sh_idle.last_full_ms) {
		sh_idle.dirty = 1;
		sh_idle.stable_rounds = 0U;
		return 0;
	}
	n = sh_idle_scan_devs(sh_idle_cur, SH_IDLE_DEVS);
	if (n <= 0 || n != sh_idle.count) {
		sh_idle.dirty = 1;
		sh_idle.stable_rounds = 0U;
		return 0;
	}
	for (i = 0; i < n; i++) {
		if (strcmp(sh_idle_cur[i].name, sh_idle.dev[i].name) != 0 ||
		    sh_idle_cur[i].ifindex != sh_idle.dev[i].ifindex ||
		    sh_idle_cur[i].tx < sh_idle.dev[i].tx ||
		    sh_idle_cur[i].rx < sh_idle.dev[i].rx) {
			sh_idle.dirty = 1;
			sh_idle.stable_rounds = 0U;
			return 0;
		}
		delta_bytes = sh_add_sat_u64(delta_bytes, sh_idle_cur[i].tx - sh_idle.dev[i].tx);
		delta_bytes = sh_add_sat_u64(delta_bytes, sh_idle_cur[i].rx - sh_idle.dev[i].rx);
	}
	dt_ms = now - sh_idle.last_check_ms;
	if (dt_ms <= 0)
		dt_ms = 1;
	kbit = (delta_bytes > (UINT64_MAX / 8ULL)) ? UINT64_MAX : (delta_bytes * 8ULL) / (uint64_t)dt_ms;
	if (kbit >= SH_IDLE_BW_KBIT) {
		sh_idle.dirty = 1;
		sh_idle.stable_rounds = 0U;
		return 0;
	}
	if ((now - sh_idle.last_full_ms) >= budget)
		return 0; /* clean periodic refresh: keep stable_rounds & last_check_ms for real cycle_ms denominator */
	memcpy(sh_idle.dev, sh_idle_cur, (size_t)n * sizeof(sh_idle.dev[0]));
	sh_idle.last_check_ms = now;
	return 1;
}

static void sh_idle_observe_full(long long now, int cycle_ms) __attribute__((noinline));
static void sh_idle_observe_full(long long now, int cycle_ms)
{
	int n = sh_idle_scan_devs(sh_idle_cur, SH_IDLE_DEVS);
	int steady = (n > 0) && sh_nodes_steady_idle() && !sh_idle.dirty;
	int same = steady && (n == sh_idle.count) && (now >= sh_idle.last_check_ms);
	long long min_dt = cycle_ms >= 500 ? 500LL : 1LL;
	uint64_t delta_bytes = 0;
	int i;

	if (same) {
		for (i = 0; i < n; i++) {
			if (strcmp(sh_idle_cur[i].name, sh_idle.dev[i].name) != 0 ||
			    sh_idle_cur[i].ifindex != sh_idle.dev[i].ifindex ||
			    sh_idle_cur[i].tx < sh_idle.dev[i].tx ||
			    sh_idle_cur[i].rx < sh_idle.dev[i].rx) {
				same = 0;
				break;
			}
			delta_bytes = sh_add_sat_u64(delta_bytes, sh_idle_cur[i].tx - sh_idle.dev[i].tx);
			delta_bytes = sh_add_sat_u64(delta_bytes, sh_idle_cur[i].rx - sh_idle.dev[i].rx);
		}
	}
	if (same) {
		long long dt_ms = now - sh_idle.last_check_ms;
		if (dt_ms < min_dt) {
			/* Avoid micro-window division when sampling intervals collapse. */
			same = 0;
		} else {
			uint64_t kbit = (delta_bytes > (UINT64_MAX / 8ULL))
				? UINT64_MAX : (delta_bytes * 8ULL) / (uint64_t)dt_ms;
			if (kbit >= SH_IDLE_BW_KBIT)
				steady = 0;
		}
	}
	if (n > 0) {
		memcpy(sh_idle.dev, sh_idle_cur, (size_t)n * sizeof(sh_idle.dev[0]));
		sh_idle.count = n;
	} else {
		sh_idle.count = 0;
	}
	if (steady) {
		if (same) {
			if (sh_idle.stable_rounds < 1000U)
				sh_idle.stable_rounds++;
		} else {
			sh_idle.stable_rounds = 1U;
		}
	} else {
		sh_idle.stable_rounds = 0U;
	}
	sh_idle.last_check_ms = now;
	sh_idle.last_full_ms = now;
	sh_idle.backed_off = 0;
	sh_idle.dirty = 0;
}

static void sh_tick_or_idle(const struct sh_config *c, int reset) __attribute__((noinline));
static void sh_tick_or_idle(const struct sh_config *c, int reset)
{
	long long now;
	if (reset) {
		sh_idle.dirty = 1;
		sh_idle.stable_rounds = 0U;
	}
	now = SH_SAMPLE_TIME();
	if (!reset && sh_idle_check_quiet(now, c->cycle_ms)) {
		int i;
		sh_idle.backed_off = 1;
		for (i = 0; i < SH_NODES; i++) {
			if (nodes[i].present)
				sh_delay(&nodes[i], now);
		}
		sh_publish(c);
		return;
	}
	sh_idle.backed_off = 0;
	sh_tick(c, reset);
	sh_idle_observe_full(SH_SAMPLE_TIME(), c->cycle_ms);
}

static int sh_netlink_open(void) __attribute__((noinline));
static int sh_netlink_open(void)
{
#ifdef __linux__
	struct sockaddr_nl sa;
	int fd = socket(AF_NETLINK, SOCK_RAW | SOCK_NONBLOCK | SOCK_CLOEXEC, NETLINK_ROUTE);
	if (fd < 0)
		return -1;
	memset(&sa, 0, sizeof(sa));
	sa.nl_family = AF_NETLINK;
	sa.nl_groups = RTMGRP_LINK;
	if (bind(fd, (struct sockaddr *)&sa, sizeof(sa)) < 0) {
		close(fd);
		return -1;
	}
	return fd;
#else
	return -1;
#endif
}

static int sh_netlink_drain(int *nl_fd) __attribute__((noinline));
static int sh_netlink_drain(int *nl_fd)
{
	int changed = 0;
#ifdef __linux__
	char buf[256];
	int frames = 0;
	if (!nl_fd || *nl_fd < 0)
		return 0;
	while (frames < SH_NETLINK_DRAIN_MAX) {
		ssize_t n = recv(*nl_fd, buf, sizeof(buf), MSG_DONTWAIT);
		if (n < 0) {
			if (errno == EINTR)
				continue;
			if (errno == EAGAIN || errno == EWOULDBLOCK)
				break;
			if (errno == ENOBUFS) {
				changed = 1;
				frames++;
				continue;
			}
			close(*nl_fd);
			*nl_fd = -1;
			changed = 1;
			break;
		}
		if (n == 0) {
			close(*nl_fd);
			*nl_fd = -1;
			changed = 1;
			break;
		}
		changed = 1;
		frames++;
	}
#else
	(void)nl_fd;
#endif
	return changed;
}

int smarthaul_main(void)
{
	struct sigaction sa = {0};
	struct sh_config prev = {0};
	struct pollfd pfds[2];
	int nfds = 1, nl_fd = -1;
	long long due = 0;
	int i, ret = 0;
	if (sh_option("re_mode", 0, 1, 0))
		return 0;
	sa.sa_handler = sh_stop;
	sigemptyset(&sa.sa_mask);
	if (sigaction(SIGTERM, &sa, NULL) || sigaction(SIGINT, &sa, NULL))
		return 1;
	pfds[0].fd = sh_listen();
	pfds[0].events = POLLIN;
	pfds[0].revents = 0;
	if (pfds[0].fd < 0)
		return 1;
	nl_fd = sh_netlink_open();
	if (nl_fd >= 0) {
		pfds[1].fd = nl_fd;
		pfds[1].events = POLLIN;
		pfds[1].revents = 0;
		nfds = 2;
	}
	while (!stopping) {
		long long left = due - sh_time();
		int ready;
		if (left <= 0) {
			struct sh_config c = sh_configure();
			if (sh_option("re_mode", 0, 1, 0))
				break;
			sh_tick_or_idle(&c, memcmp(&prev, &c, sizeof(c)) != 0);
			prev = c;
			due = sh_time() + c.cycle_ms;
			continue;
		}
		ready = poll(pfds, (nfds_t)nfds, left > 1000 ? 1000 : (int)left);
		if (ready < 0 && errno == EINTR)
			continue;
		if (ready < 0 || (pfds[0].revents & (POLLERR | POLLHUP | POLLNVAL))) {
			ret = 1;
			break;
		}
		if (!ready && sh_configure().enabled != prev.enabled) {
			sh_idle.dirty = 1;
			due = 0;
		}
		if (ready > 0 && (pfds[0].revents & POLLIN)) {
			int fd = accept(pfds[0].fd, NULL, NULL);
			if (fd >= 0) {
				sh_receive(fd);
				close(fd);
				sh_idle.dirty = 1;
				sh_idle.stable_rounds = 0U;
				if (sh_idle.backed_off &&
				    (sh_time() - sh_idle.last_full_ms) >= SH_NETLINK_MIN_WAKE_MS)
					due = 0;
			} else if (errno != EAGAIN && errno != EINTR) {
				ret = 1;
				break;
			}
		}
		if (ready > 0 && nfds > 1) {
			if (pfds[1].revents & (POLLHUP | POLLNVAL)) {
				close(nl_fd);
				nl_fd = -1;
				nfds = 1;
				sh_idle.dirty = 1;
				sh_idle.stable_rounds = 0U;
			} else if (pfds[1].revents & (POLLIN | POLLERR)) {
				int nl_changed = sh_netlink_drain(&nl_fd);
				if (nl_fd < 0)
					nfds = 1;
				if (nl_changed) {
					sh_idle.dirty = 1;
					sh_idle.stable_rounds = 0U;
					if (sh_idle.backed_off &&
					    (sh_time() - sh_idle.last_full_ms) >= SH_NETLINK_MIN_WAKE_MS)
						due = 0;
				}
			}
		}
	}
	if (nl_fd >= 0)
		close(nl_fd);
	close(pfds[0].fd);
	unlink(SH_SOCKET);
	for (i = 0; i < SH_NODES; i++)
		sh_release(&nodes[i]);
	unlink(SH_STATUS);
	return ret;
}
