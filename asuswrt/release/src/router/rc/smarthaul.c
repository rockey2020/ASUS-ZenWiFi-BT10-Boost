/* BT10 SmartHaul. All IPC, sampling and control run on one event loop.
 * Only smarthaul_enable=1 opts into steering. Never clear driver counters.
 * sh_algo_type 1 protects a fixed link ID, 2 selects a healthy active link.
 * The legacy force-disable request (00) cannot be encoded by cfg_client.
 */
#include <stdio.h>
#include <stddef.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <signal.h>
#include <unistd.h>
#include <time.h>
#include <fcntl.h>
#include <poll.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <syslog.h>
#include <json.h>
#ifndef OFFSETOF
#define OFFSETOF(T,M) offsetof(T,M)
#endif
#include <wlioctl.h>
#include "smarthaul.h"

extern char *nvram_get(const char *);
extern int wl_iovar_getbuf(char *, char *, void *, int, void *, int);
extern int sh_set_cap_tidmap(int, int, uint8 *, struct ether_addr *);

#ifndef SH_STATUS
#define SH_STATUS "/tmp/bt10-smarthaul.json"
#define SH_SOCKET "/var/run/smarthaul_ipc_socket"
#define SH_CFG_SOCKET "/var/run/cfgmnt_ipc_socket"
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
		int i, k = r->count;
		int u = sh_number(json_object_iter_peek_name(&it), 0, SH_LINKS - 1, -1);
		if (k >= SH_LINKS || u < 0 || !sh_mac(sh_get(v, "pap_bssid"), &r->bssid[k]))
			return 0;
		for (i = 0; i < k; i++)
			if (u == r->unit[i] || sh_equal(&r->bssid[k], &r->bssid[i]))
				return 0;
		r->unit[k] = u;
		r->count++;
		json_object_iter_next(&it);
	}
	return r->count > 0;
}

/* impl103 little-endian, 32-bit aligned XTLV. INFO has a zero argument,
 * SCB_STATS has only the peer MLD address (no reset/clear flag). */
static int sh_mlo(char *iface, struct ether_addr *peer, void *out, int size)
{
	struct { uint16 cmd, len; uint8 data[8]; } req = {0};
	req.cmd = peer ? WL_MLO_CMD_SCB_STATS : WL_MLO_CMD_INFO;
	req.len = peer ? 6 : 4;
	if (peer)
		memcpy(req.data, peer->octet, 6);
	memset(out, 0, size);
	return wl_iovar_getbuf(iface, "mlo", &req, peer ? 12 : 8, out, size) == 0;
}

struct sh_radio {
	char iface[16];
	int band, txop, obss;
	uint32 timestamp;
};

struct sh_snapshot {
	char iface[16];
	int physical;
	struct sh_radio radio[SH_LINKS];
	union { uint64 align; char bytes[16384]; } buf;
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
	radio->txop = radio->obss = -1;
	radio->timestamp = 0;
	req.buflen = sizeof(result);
	req.version = WL_CHANIM_STATS_VERSION_4;
	req.count = 1;
	if (wl_iovar_getbuf(radio->iface, "chanim_stats", &req,
			    offsetof(wl_chanim_stats_t, stats), p, sizeof(result)) ||
	    p->version != req.version || p->count != 1 ||
	    p->buflen < sizeof(*p) || p->buflen > sizeof(result) ||
	    !cs->acc_ms || !cs->timestamp)
		return;
	/* impl103 chanim_stats uses the control chanspec. Accept the exact
	 * link or its band-qualified primary 20, never another wide block. */
	if (!wf_chspec_valid(channel) || !wf_chspec_valid(cs->chanspec) ||
	    (cs->chanspec != channel &&
	     cs->chanspec != wf_chspec_primary20_chspec(channel)))
		return;
	/* Same v4 units as wl chanim_stats -d 2, not the raw byte fields. */
	radio->timestamp = cs->timestamp;
	radio->txop = sh_percent(cs->acc_ccastats[CCASTATS_TXOP], cs->acc_ms);
	radio->obss = sh_percent(cs->acc_ccastats[CCASTATS_OBSS], cs->acc_ms);
}

static wl_mlo_info_v1_t *sh_read(struct sh_snapshot *snap)
{
	wl_mlo_info_v1_t *m = (void *)snap->buf.bytes;
	const char *name = nvram_get("mlo_map");
	int i, j;
	if (!name || !*name || strlen(name) >= sizeof(snap->iface))
		return NULL;
	strcpy(snap->iface, name);
	if (!sh_option("mld_enable", 0, 1, 0) ||
	    !sh_mlo(snap->iface, NULL, m, sizeof(snap->buf)) ||
	    m->ver != WL_MLO_INFO_VER_1 || m->len < offsetof(wl_mlo_info_v1_t, msi) ||
	    m->len > sizeof(snap->buf) || m->num_links < 1 || m->num_links > SH_LINKS ||
	    m->no_of_mlo_scb > WL_MAX_MLO_SCB ||
	    m->len < offsetof(wl_mlo_info_v1_t, msi) + m->no_of_mlo_scb * sizeof(*m->msi))
		return NULL;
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
		snprintf(radio->iface, sizeof(radio->iface), "wl%u", l->wlc_unit);
		if (l->link_id != i || l->bsscfg_unit || (!i && strcmp(snap->iface, radio->iface)))
			snap->physical = 0;
		sh_cca(radio, l->chspec);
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

/* Distinguish an unavailable counter source from a contradictory
 * station identity. A contradiction also vetoes a recovery write. */
static int sh_station(char *iface, wl_mlo_scb_info_v1_t *peer, struct sh_counts *c)
{
	struct ether_addr *ea = &peer->ea;
	union { sta_info_t sta; char bytes[2048]; } result = {0};
	sta_info_t *s = &result.sta;
	int flags = WL_STA_ASSOC | WL_STA_SCBSTATS;
	if (wl_iovar_getbuf(iface, "sta_info", ea, 6, s, sizeof(result)) ||
	    s->ver != WL_STA_VER_8 || s->len < offsetof(sta_info_t, tx_pkts_fw_total) ||
	    s->len > sizeof(result))
		return 0;
	if (!sh_equal(&s->ea, ea) || !(s->flags & WL_STA_ASSOC) ||
	    (s->aid && ((s->aid ^ peer->aid) & 0x3fff)) ||
	    (s->len >= offsetof(sta_info_t, peer_mld) + sizeof(s->peer_mld) &&
	     sh_unicast(&s->peer_mld) && !sh_equal(&s->peer_mld, &peer->peer_mld_addr)))
		return -1;
	if ((s->flags & flags) != (uint32)flags)
		return 0;
	c->station = *ea;
	c->age = s->in;
	c->success = s->tx_pkts_total;
	c->exhausted = s->tx_pkts_retry_exhausted;
	c->retries = s->tx_pkts_retries;
	return 1;
}

/* Rebaseline on first sample, association/channel change, stale CCA,
 * counter reset or wrap. The retry index is a CAP TX attempt proxy,
 * not a frame loss rate. No traffic / too few frames means unknown. */
static int sh_delta(struct sh_link *l, struct sh_counts now)
{
	struct sh_counts p = l->prev;
	unsigned long long frames, retries, drops;
	l->prev = now;
	l->retry = l->exhausted = -1;
	l->successes = 0;
	l->traffic = 0;
	if (p.valid && p.channel == now.channel && now.timestamp <= p.timestamp)
		l->txop = l->obss = -1;
	if (!now.valid || !p.valid || !sh_equal(&now.station, &p.station) ||
	    now.channel != p.channel || now.timestamp <= p.timestamp ||
	    now.age < p.age || now.tx < p.tx || now.rx < p.rx ||
	    now.success < p.success || now.exhausted < p.exhausted || now.retries < p.retries)
		return 0;
	l->traffic = (unsigned long long)(now.tx - p.tx) + (now.rx - p.rx);
	l->successes = now.success - p.success;
	drops = now.exhausted - p.exhausted;
	frames = l->successes + drops;
	retries = now.retries - p.retries;
	if (frames >= SH_MIN_FRAMES) {
		l->exhausted = (int)(100 * drops / frames);
		/* A zero retry counter alongside exhausted frames is ambiguous.
		 * Keep the measured exhaust fraction but never advertise 0% retry. */
		if (retries || !drops)
			l->retry = (int)(100 * retries / (frames + retries));
	}
	return 1;
}

static wl_mlo_scb_info_v1_t *sh_peer(wl_mlo_info_v1_t *m, struct ether_addr *mld, int id)
{
	wl_mlo_scb_info_v1_t *found = NULL;
	int i;
	for (i = 0; i < m->no_of_mlo_scb; i++) {
		wl_mlo_scb_info_v1_t *s = &m->msi[i];
		if (!sh_equal(&s->peer_mld_addr, mld) || s->scb_link_id != id)
			continue;
		if (found || !sh_unicast(&s->ea))
			return NULL;
		found = s;
	}
	return found;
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

static int sh_same_association(const struct sh_association *a, const struct sh_association *b)
{
	int i;
	if (!sh_equal(&a->cap, &b->cap) || !sh_equal(&a->report.mac, &b->report.mac) ||
	    !sh_equal(&a->report.mld, &b->report.mld) ||
	    a->report.count != b->report.count || a->report.map_unit != b->report.map_unit)
		return 0;
	for (i = 0; i < a->report.count; i++)
		if (a->report.unit[i] != b->report.unit[i] ||
		    !sh_equal(&a->report.bssid[i], &b->report.bssid[i]) ||
		    !sh_equal(&a->peer[i], &b->peer[i]) || a->aid[i] != b->aid[i])
			return 0;
	return 1;
}

/* Match by BSSID for observation even on a subset. For control both
 * writers implicitly use consecutive IDs 0..n-1. Reject any discrepancy
 * in order, association, primary interface, unit or membership. */
static int sh_sample(struct sh_node *n, struct sh_snapshot *snap, wl_mlo_info_v1_t *m)
{
	struct sh_report *r = &n->report;
	union { wl_scb_mlo_stats_v2_t stats; char bytes[1536]; } result;
	wl_scb_mlo_stats_v2_t *scb = &result.stats;
	int i, j, ok, fresh = 1, all, active = 0, peers = 0;
	n->count = n->control = n->reopen = 0;
	memset(&n->observed, 0, sizeof(n->observed));
	if (!m) {
		memset(n->link, 0, sizeof(n->link));
		return 0;
	}
	all = SH_ALL(m->num_links);
	n->observed.report = *r;
	n->observed.cap = m->self_mld_addr;
	for (i = 0; i < m->no_of_mlo_scb; i++)
		if (sh_equal(&m->msi[i].peer_mld_addr, &r->mld))
			peers++;
	n->control = snap->physical && r->count == m->num_links &&
		r->map_unit == r->unit[0] && peers == r->count &&
		sh_unicast(&n->observed.cap);
	ok = sh_mlo(snap->iface, &r->mld, scb, sizeof(result));
	if (ok && (scb->ver != WL_SCB_MLO_STATS_VER_2 || scb->len < sizeof(*scb) ||
		   scb->len > sizeof(result) || !sh_equal(&r->mld, &scb->mld_addr)))
		ok = n->control = 0;
	if (ok)
		active = scb->active_link_bmp;
	for (i = 0; i < m->num_links && i < SH_LINKS; i++) {
		wl_mlo_link_info_v1_t *local = &m->mli[i];
		struct sh_radio *radio = &snap->radio[i];
		wl_mlo_scb_info_v1_t *peer;
		struct sh_counts now = {0};
		struct sh_link *l;
		int id = local->link_id;
		for (j = 0; j < r->count; j++)
			if (sh_equal(&r->bssid[j], &local->link_addr))
				break;
		if (j == r->count) {
			n->control = 0;
			continue;
		}
		l = &n->link[n->count++];
		if (id != l->id || local->wlc_unit != l->unit)
			l->prev.valid = 0;
		l->id = id;
		l->unit = local->wlc_unit;
		l->band = radio->band;
		l->txop = radio->txop;
		l->obss = radio->obss;
		l->tid = -1;
		l->rssi = 0;
		peer = sh_peer(m, &r->mld, id);
		if (i != j || id != i || r->unit[j] != l->unit || !peer ||
		    peer->active_link_map != (ok ? active : all) ||
		    peer->assoc_linkid_bmp != all || !peer->aid)
			n->control = 0;
		if (peer) {
			n->observed.peer[i] = peer->ea;
			n->observed.aid[i] = peer->aid;
			now.station = peer->ea;
			if (peer->ttlm[0] == peer->ttlm[1])
				l->tid = peer->ttlm[0];
		}
		if (id < SH_LINKS && (active & (1 << id))) {
			l->rssi = sh_rssi(&scb->rssi_perlink[id]);
			now.tx = scb->tx_pkts[id];
			now.rx = scb->rx_pkts[id];
		}
		now.channel = local->chspec;
		now.timestamp = radio->timestamp;
		if (peer && id < SH_LINKS && (active & (1 << id))) {
			int sta = sh_station(radio->iface, peer, &now);
			if (sta < 0)
				n->control = 0;
			now.valid = sta > 0 && l->rssi && l->txop >= 0;
		}
		for (j = 0; peer && j < n->count - 1; j++)
			if (sh_equal(&n->link[j].prev.station, &peer->ea))
				n->control = 0;
		if (!sh_delta(l, now))
			fresh = 0;
	}
	for (j = n->count; j < SH_LINKS; j++)
		n->link[j].prev.valid = 0;
	if (n->owned && !sh_same_association(&n->observed, &n->owner))
		n->control = 0;
	if (ok && active != all) {
		/* An inactive FF anchor must not strand TIDs 0-3 on the only
		 * surviving F0 link. All original stations must remain associated,
		 * all MSI and SCB activity maps must agree and CAP must still show
		 * our exact request. Never infer or renumber a missing link. */
		int expect = n->retry_re ? all : n->requested;
		n->reopen = n->control && n->owned && n->limited &&
			active == n->limited && !(active & (active - 1)) &&
			(expect == (all ^ active) || expect == all) && sh_readback(n, expect);
		n->control = 0;
	}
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
	uint8 tids[SH_LINKS];
	char mac[18], msg[192];
	int i, len, all = SH_ALL(n->count);
	if (!sh_masks(n, set, tids) || (set != all && (!c->enabled || stopping)) ||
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
	    sh_set_cap_tidmap(n->count, n->link[0].unit, tids, &n->report.mld))
		goto failed;
	if (!n->owned)
		n->owner = n->observed;
	n->owned = 1;
	if (!sh_send(msg)) {
		n->retry_re = set == all;
		if (set != all) {
			memset(tids, SH_FULL, sizeof(tids));
			sh_set_cap_tidmap(n->count, n->link[0].unit, tids, &n->report.mld);
		}
		n->requested = 0;
		goto failed;
	}
	n->retry_re = 0;
	if (set != all)
		n->limited = all ^ set;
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

static int sh_quality(const struct sh_link *l)
{
	/* TXOP, RSSI, competing BSS airtime and measured retry pressure.
	 * Use traffic only as a bounded tie breaker, never reward load alone. */
	int q = l->txop + l->rssi + 90 - l->obss / 2;
	if (l->retry >= 0)
		q -= l->retry;
	if (l->exhausted >= 0)
		q -= 2 * l->exhausted;
	return q * 10 + (l->traffic > 900 ? 9 : (int)(l->traffic / 100));
}

static int sh_tx_healthy(const struct sh_link *l, const struct sh_config *c)
{
	/* Neither received traffic nor exhausted frames qualify an anchor. */
	return l->successes >= SH_MIN_FRAMES && l->traffic >= SH_MIN_FRAMES &&
		l->exhausted >= 0 && l->exhausted < SH_EXHAUST_WARN &&
		l->retry >= 0 && l->retry < c->retry;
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
		if (current != all || (l->exhausted < SH_EXHAUST_HIGH &&
		    (l->traffic < SH_MIN_FRAMES || l->retry < 0)))
			continue;
		/* Severe exhaustion is sufficient evidence even when the retry
		 * counter is missing or no successful traffic was observed. */
		poor = (l->txop <= c->low) + (l->rssi <= -78) +
			(l->retry >= c->retry) + (l->obss >= 50) +
			(l->exhausted >= SH_EXHAUST_WARN) + (l->exhausted >= SH_EXHAUST_HIGH);
		score = sh_quality(&n->link[anchor]) - sh_quality(l);
		if (poor >= 2 && score >= 150 && score > best) {
			best = score;
			*next = current & ~(1 << i);
		}
	}
	return best;
}

static int sh_prepare(struct sh_node *n, const struct sh_config *c, int fresh)
{
	int next = 0, score = 0, all = SH_ALL(n->count), i, healthy = 0;
	if (n->owned && n->requested == all &&
	    (n->control || n->reopen) && sh_readback(n, all)) {
		n->owned = n->pending = n->limited = n->reopen = n->retry_re = 0;
		n->wait = c->cooldown;
	}
	if (n->owned && (!fresh || !c->enabled || !sh_matches(n, n->requested))) {
		if (!n->pending)
			n->wait = 0; /* recovery bypasses normal cooldown */
		n->pending = 1;
	}
	if (n->owned && !n->pending) {
		for (i = 0; i < n->count; i++) {
			struct sh_link *l = &n->link[i];
			if ((n->requested & (1 << i)) && (c->mode != 1 || c->anchor == i) &&
			    l->rssi > -78 && l->txop > c->low && sh_tx_healthy(l, c))
				healthy = 1;
		}
		/* Abort on sustained idle, poor remaining path or a lost anchor. */
		n->idle = healthy ? 0 : n->idle + 1;
		if (n->idle >= c->hits || ++n->held >= SH_RECHECK) {
			n->pending = 1;
			n->wait = 0;
		}
	}
	if (n->wait)
		n->wait--;
	else if (n->pending && (n->control || n->reopen))
		sh_request(n, all, c);
	else if (fresh && c->enabled && !n->pending && (n->owned || sh_matches(n, all)))
		score = sh_score(n, c, &next);
	if (!score || n->candidate != next)
		n->hits = 0;
	n->candidate = next;
	if (score && n->hits < c->hits)
		n->hits++;
	return n->hits >= c->hits ? score : 0;
}

static void sh_publish(const struct sh_config *c)
{
	char path[] = SH_STATUS ".XXXXXX";
	int fd = mkstemp(path), i, j, comma = 0, failed;
	FILE *out;
	if (fd < 0)
		return;
	if (fchmod(fd, 0600) || !(out = fdopen(fd, "w"))) {
		close(fd);
		unlink(path);
		return;
	}
	fprintf(out, "{\"uptime\":%lld,\"enabled\":%d,\"nodes\":[", sh_time()/1000, c->enabled);
	for (i = 0; i < SH_NODES; i++) {
		struct sh_node *n = &nodes[i];
		char mac[18];
		if (!n->present)
			continue;
		sh_format(&n->report.mac, mac);
		fprintf(out, "%s{\"mac\":\"%s\",\"control\":%d,\"pending\":%d,\"links\":[",
			comma ? "," : "", mac, n->control, n->pending);
		comma = 1;
		for (j = 0; j < n->count; j++) {
			struct sh_link *l = &n->link[j];
			fprintf(out, "%s{\"id\":%d,\"unit\":%d,\"band\":%d",
				j ? "," : "", l->id, l->unit, l->band);
			if (l->rssi)
				fprintf(out, ",\"rssi\":%d", l->rssi);
			if (l->txop >= 0)
				fprintf(out, ",\"txop\":%d,\"obss\":%d", l->txop, l->obss);
			if (l->retry >= 0)
				fprintf(out, ",\"retry\":%d", l->retry);
			if (l->exhausted >= 0)
				fprintf(out, ",\"exhausted\":%d", l->exhausted);
			if (l->tid >= 0)
				fprintf(out, ",\"tid\":%d", l->tid);
			if (n->requested && (n->control || n->reopen))
				fprintf(out, ",\"requested\":%d", n->requested & (1 << j) ? SH_FULL : SH_LIMIT);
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
		    sh_equal(&n->report.mld, &nodes[i].report.mld))
			return 0;
	return 1;
}

/* Only the event loop enters the sampling path. Reuse the driver's large
 * INFO buffer for releases as well, off the rc stack. */
static struct sh_snapshot snap;

static void sh_tick(const struct sh_config *c, int reset)
{
	wl_mlo_info_v1_t *m = NULL;
	struct sh_node *best = NULL;
	int i, score, high = 0, read = 0;
	for (i = 0; i < SH_NODES; i++) {
		struct sh_node *n = &nodes[i];
		int fresh;
		if (!n->present)
			continue;
		if (!read) {
			m = sh_read(&snap);
			read = 1;
		}
		if (reset)
			memset(n->link, 0, sizeof(n->link));
		fresh = sh_sample(n, &snap, m);
		if (!sh_unique(n))
			n->control = n->reopen = fresh = 0;
		score = sh_prepare(n, c, fresh);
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
	if ((!n->control && !n->reopen) || !sh_request(n, SH_ALL(n->count), &c))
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
		memset(n->link, 0, sizeof(n->link));
	}
	n->present = 1;
	n->report = report;
}

static void sh_receive(int fd)
{
	char buf[4096];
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

int smarthaul_main(void)
{
	struct sigaction sa = {0};
	struct sh_config prev = {0};
	struct pollfd p = {-1, POLLIN, 0};
	long long due = 0;
	int i, ret = 0;
	if (sh_option("re_mode", 0, 1, 0))
		return 0;
	sa.sa_handler = sh_stop;
	sigemptyset(&sa.sa_mask);
	if (sigaction(SIGTERM, &sa, NULL) || sigaction(SIGINT, &sa, NULL))
		return 1;
	p.fd = sh_listen();
	if (p.fd < 0)
		return 1;
	while (!stopping) {
		long long left = due - sh_time();
		int ready;
		if (left <= 0) {
			struct sh_config c = sh_configure();
			if (sh_option("re_mode", 0, 1, 0))
				break;
			sh_tick(&c, memcmp(&prev, &c, sizeof(c)) != 0);
			prev = c;
			due = sh_time() + c.cycle_ms;
			continue;
		}
		ready = poll(&p, 1, left > 1000 ? 1000 : (int)left);
		if (ready < 0 && errno == EINTR)
			continue;
		if (ready < 0 || (p.revents & (POLLERR | POLLHUP | POLLNVAL))) {
			ret = 1;
			break;
		}
		if (!ready && sh_configure().enabled != prev.enabled)
			due = 0;
		if (ready > 0 && (p.revents & POLLIN)) {
			int fd = accept(p.fd, NULL, NULL);
			if (fd >= 0) {
				sh_receive(fd);
				close(fd);
			} else if (errno != EAGAIN && errno != EINTR) {
				ret = 1;
				break;
			}
		}
	}
	close(p.fd);
	unlink(SH_SOCKET);
	for (i = 0; i < SH_NODES; i++)
		sh_release(&nodes[i]);
	unlink(SH_STATUS);
	return ret;
}
