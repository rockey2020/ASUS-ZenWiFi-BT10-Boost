/* BT10 AiMesh egress discovery. Read only. Never infer a radio from SSID,
 * link order, channel number, or the presence of a default route alone. */
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE
#endif
#include <stdio.h>
#include <errno.h>
#include <limits.h>
#include <stddef.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
#include <time.h>
#include <unistd.h>
#include <fcntl.h>
#include <dirent.h>
#include <arpa/inet.h>
#include <net/if.h>
#include <linux/if_bridge.h>
#include <sys/shm.h>
#include <sys/ioctl.h>
#include <sys/sysinfo.h>
#ifndef OFFSETOF
#define OFFSETOF(T,M) offsetof(T,M)
#endif
#include <wlioctl.h>
#ifndef RTCONFIG_MAX_RE
#include <rtconfig.h>
#endif
#include "../cfg_mnt/cfg_slavelist.h"
#include "../shared/bt10_probe.h"
#include "bt10_bh_topology.h"

extern char *nvram_get(const char *);
#if !defined(BT10_BHD_TEST) && !defined(BT10_WL_TEST_STUBS)
#include "bt10_wl_abi.h"
#else
extern int wl_ioctl(char *, int, void *, int);
extern int wl_iovar_getint(char *, char *, int *);
extern int wl_iovar_getbuf(char *, char *, void *, int, void *, int);
#ifndef bt10_wl_drvinfo_ok
static int bt10_wl_drvinfo_ok(const char *name) __attribute__((unused));
static int bt10_wl_drvinfo_ok(const char *name) { (void)name; return 1; }
#endif
#endif

#include "bt10_mlo.h"

/* Same cfg_server ABI as BT10 ARM httpd, including the per-model flags. */
#ifdef __arm__
typedef char check_bt10_cfg_size[sizeof(CM_CLIENT_TABLE) == 20348 ? 1 : -1];
#endif

#define RADIOS 3
#ifndef BRIDGE
#define BRIDGE "/sys/class/net/br0/"
#endif
#ifndef ROUTE_PATH
#define ROUTE_PATH "/proc/net/route"
#endif
typedef struct ether_addr mac_t;
struct outlet {
	char dev[16];
	unsigned idx, brport;
	int unit;
	mac_t remote;
};
struct survey {
	struct outlet wl[RADIOS], wds[BH_PORTS];
	int n, ap[RADIOS], wet[RADIOS], disabled[RADIOS], re, primary, auto_primary;
	uint32_t lan, mask, gateway; /* host byte order */
	time_t now;
};
struct partner {
	mac_t addr[RADIOS], pap[RADIOS], mld;
	int rssi[RADIOS];
	unsigned mask, active, filled, cfg_claimed;
	unsigned age[RADIOS];
	mac_t bssid[RADIOS];
	const char *detail;
	unsigned short aid[RADIOS];
};

static int same(const void *a, const void *b) { return !memcmp(a, b, 6); }
static int unicast(const void *a)
{
	static const unsigned char zero[6];
	return !(*(const unsigned char *)a & 1) && !same(a, zero);
}
static int unit(const char *dev)
{
	if (!dev || strncmp(dev, "wl", 2) || dev[2] < '0' || dev[2] > '2' || dev[3])
		return -1;
	return dev[2] - '0';
}
static int setting(const char *key, const char *value)
{
	const char *s = nvram_get(key);
	return s && !strcmp(s, value);
}
static int listed(const char *key, const char *dev)
{
	const char *p = nvram_get(key);
	while (p && *p) {
		size_t n;
		p += strspn(p, " ");
		n = strcspn(p, " ");
		if (strlen(dev) == n && !memcmp(p, dev, n)) return 1;
		p += n;
	}
	return 0;
}

/* Match shared/files.c's POSIX writer lock, without waiting for cfg_server
 * or creating an empty shared memory segment on an RE. */
static CM_CLIENT_TABLE *clients(void)
{
	struct flock lock = {.l_type = F_RDLCK, .l_whence = SEEK_SET};
	struct shmid_ds st;
	CM_CLIENT_TABLE *copy = NULL;
	void *addr;
	int id, fd = open("/var/lock/" CFG_FILE_LOCK ".lock", O_RDONLY | O_CLOEXEC);
	if (fd < 0) return NULL;
	if (fcntl(fd, F_SETLK, &lock)) goto out;
	id = shmget(KEY_SHM_CFG, sizeof(*copy), 0);
	if (id < 0 || shmctl(id, IPC_STAT, &st) || st.shm_segsz != sizeof(*copy)) goto out;
	addr = shmat(id, NULL, SHM_RDONLY);
	if (addr == (void *)-1) goto out;
	copy = malloc(sizeof(*copy));
	if (copy) memcpy(copy, addr, sizeof(*copy));
	shmdt(addr);
out:
	close(fd);
	return copy;
}

static int bridge_value(const char *dev, const char *key)
{
	char path[96];
	int n = -1;
	FILE *f;
	snprintf(path, sizeof(path), BRIDGE "brif/%s/%s", dev, key);
	f = fopen(path, "r");
	if (f) {
		if (fscanf(f, "%i", &n) != 1) n = -1;
		fclose(f);
	}
	return n;
}

static int forwarding(struct outlet *o)
{
	int port;
	if (bridge_value(o->dev, "state") != BR_STATE_FORWARDING ||
	    (port = bridge_value(o->dev, "port_no")) <= 0) return 0;
	o->brport = port;
	o->idx = if_nametoindex(o->dev);
	return o->idx != 0;
}

static int is_wds(const char *name)
{
	const char *p;
	if (strncmp(name, "wds", 3) || strlen(name) >= 16) return 0;
	p = name + 3;
	for (;;) {
		size_t n = strspn(p, "0123456789");
		if (!n) return 0;
		p += n;
		if (!*p) return 1;
		if (*p++ != '.') return 0;
	}
}

static void find_wds(struct survey *s)
{
	struct dirent64 *de;
	DIR *dir = opendir(BRIDGE "brif");
	if (!dir) { s->n = -1; return; }
	for (;;) {
		errno = 0;
		de = readdir64(dir);
		if (!de) {
			if (errno) s->n = -1;
			break;
		}
		struct outlet o = {0};
		if (!is_wds(de->d_name)) continue;
		strcpy(o.dev, de->d_name);
		if (!forwarding(&o)) continue;
		if (s->n == BH_PORTS ||
		    wl_ioctl(o.dev, WLC_GET_INSTANCE, &o.unit, sizeof(o.unit)) ||
		    o.unit < 0 || o.unit >= RADIOS ||
		    wl_ioctl(o.dev, WLC_WDS_GET_REMOTE_HWADDR, &o.remote, 6) ||
		    !unicast(&o.remote)) {
			s->n = -1;
			break;
		}
		s->wds[s->n++] = o;
	}
	closedir(dir);
}

/* brforward uses the Linux bridge ABI, including the high port byte.
 * Never select an AP port from the FDB alone: it can serve other clients. */
static int fdb_port(const unsigned char *mac)
{
	struct __fdb_entry rows[64];
	int port = 0, n, i, total = 0;
	FILE *f = fopen(BRIDGE "brforward", "rb");
	if (!f) return -1;
	while ((n = fread(rows, sizeof(rows[0]), 64, f)) > 0) {
		total += n;
		if (total > 4096) { port = -1; break; }
		for (i = 0; i < n; i++) {
			int p = rows[i].port_no | (rows[i].port_hi << 8);
			if (!same(rows[i].mac_addr, mac)) continue;
			if (!p || rows[i].is_local || (port && port != p)) {
				fclose(f);
				return -1;
			}
			port = p;
		}
	}
	if (ferror(f)) port = -1;
	fclose(f);
	return port;
}

/* An empty cfg slot is not a conflicting address. To recover one, anchor the
 * group with live per-band cfg stations or a unique exact WDS/FDB endpoint.
 * A management MAC, radio order or MAC prefix is never a peer MLD. */
static int anchor(struct survey *s, struct partner *p, unsigned used, int port,
		  mac_t *mld)
{
	int n = 0;
	for (int u = 0; u < RADIOS; u++) {
		sta_info_t v = {0};
		if (!(used & (1u << u)) || !unicast(&p->addr[u])) continue;
		if (bt10_mlo_sta(s->wl[u].dev, &p->addr[u], &v) != 1 ||
		    !bt10_sta_mld(&v) || !(v.flags & WL_STA_AUTHO) || !(v.aid & 0x3fff)) {
			p->detail = "sta_unverified";
			return 0;
		}
		if (n && !same(mld, &v.peer_mld)) {
			p->detail = "cfg_conflict";
			return 0;
		}
		*mld = v.peer_mld;
		p->aid[u] = v.aid & 0x3fff;
		p->age[u] = v.in;
		n++;
	}
	if (n) return 1;
	p->detail = "cfg_missing";
	/* With no reported EA, require a single forwarding WDS at the
	 * traffic FDB port and an exact station record on its radio. */
	if (port <= 0) return 0;
	for (int i = 0; i < s->n; i++) {
		struct outlet *o = &s->wds[i];
		sta_info_t v = {0};
		if ((int)o->brport != port) continue;
		if (n || !(used & (1u << o->unit)) ||
		    bt10_mlo_sta(s->wl[o->unit].dev, &o->remote, &v) != 1 ||
		    !bt10_sta_mld(&v) || !(v.flags & WL_STA_AUTHO) || !(v.aid & 0x3fff)) return 0;
		*mld = v.peer_mld;
		p->addr[o->unit] = o->remote;
		p->aid[o->unit] = v.aid & 0x3fff;
		p->age[o->unit] = v.in;
		n++;
	}
	return n == 1;
}

/* Resolve radio units through MLI. Never infer link IDs from radio numbers.
 * A subset is accepted only with a corroborated active bitmap.
 * Enforce four invariants on downlink MLO children:
 *  1) claimed pap[u] == link_addr;
 *  2) u not in assoc_units && cfg_claimed(u) => cfg_conflict;
 *  3) u not in assoc_units && !cfg_claimed(u) => skip cleanly;
 *  4) u in assoc_units => verified && WL_STA_AUTHO (plus cross-child check). */
static int aggregate(struct survey *s, struct partner *p, int down, int port)
{
	static union bt10_mlo_buf buf;
	static struct bt10_mlo_group g;
	static const mac_t zero;
	mac_t mld = {{0}};
	unsigned used = 0;
	wl_mlo_info_v1_t *m;
	char *ifaces[RADIOS];
	int map = unit(nvram_get("mlo_map"));
	if (!down && (map < 0 || !(p->mask & (1u << map))) &&
	    s->primary >= 0 && s->primary < RADIOS && (p->mask & (1u << s->primary)))
		map = s->primary;
	if (down && (map < 0 || map >= RADIOS || s->ap[map] != 1 ||
	    (p->cfg_claimed && !(p->cfg_claimed & (1u << map))))) {
		int fb = -1;
		for (int u = 0; u < RADIOS; u++) {
			if (s->ap[u] == 1 && (p->cfg_claimed & (1u << u)) && unicast(&p->addr[u])) {
				fb = u;
				break;
			}
		}
		if (fb < 0 && (map < 0 || map >= RADIOS || s->ap[map] != 1)) {
			for (int u = 0; u < RADIOS; u++) {
				if (s->ap[u] == 1 && (p->cfg_claimed & (1u << u))) {
					fb = u;
					break;
				}
			}
			if (fb < 0) {
				for (int u = 0; u < RADIOS; u++) {
					if (s->ap[u] == 1) {
						fb = u;
						break;
					}
				}
			}
		}
		if (fb >= 0) map = fb;
	}
	p->detail = "no_info";
	if (map < 0 || s->disabled[map] || !(m = bt10_mlo_info(s->wl[map].dev, &buf))) return 0;
	p->detail = "topology";
	if (!m->enab || !m->mlo_active || !unicast(&m->self_mld_addr) ||
	    m->num_links > RADIOS) return 0;
	for (int i = 0; i < RADIOS; i++) ifaces[i] = s->wl[i].dev;
	if (m->num_links == 1) {
		unsigned mask = p->mask;
		if (down) {
			unsigned n = setting("mld0_numlinks","2") ? 2 :
				setting("mld0_numlinks","3") ? 3 : 0;
			mask = bt10_mlo_units(nvram_get("mld0_ifnames"),n);
			if (!mask) return 0;
		}
		if (m->mli[0].wlc_unit != map || !bt10_mlo_expand(m, ifaces, mask)) return 0;
	}
	for (int i = 0; i < m->num_links; i++) {
		wl_mlo_link_info_v1_t *l = &m->mli[i];
		int u = l->wlc_unit;
		if (u >= RADIOS || l->link_id >= 8 || l->bsscfg_unit ||
		    !unicast(&l->link_addr) ||
		    l->mode != (down ? WL_MLO_LINK_MODE_AP : WL_MLO_LINK_MODE_STA)) return 0;
		if (s->disabled[u]) {
			if (down && (p->cfg_claimed & (1u << u))) {
				p->detail = "cfg_conflict";
				return 0;
			}
			if (!down && (p->mask & (1u << u))) return 0;
		} else {
			if (s->ap[u] != down) return 0;
			used |= 1u << u;
		}
		p->bssid[u] = l->link_addr;
		if (down && (p->cfg_claimed & (1u << u))) {
			if (!same(&p->pap[u], &zero) &&
			    (!unicast(&p->pap[u]) || !same(&p->pap[u], &l->link_addr))) {
				p->detail = "cfg_conflict";
				return 0;
			}
		}
		if (same(&p->addr[u],&zero)) {
			if (down) p->filled |= 1u << u;
			/* A local STA can be idle. upstream() independently checked
			 * its BSSID and forwarding state. Match the exact set below. */
			else if (p->mask & (1u << u)) return 0;
		} else if (!unicast(&p->addr[u])) { p->detail = "cfg_conflict"; return 0; }
		for (int j = 0; j < i; j++) {
			if (m->mli[j].link_id == l->link_id || m->mli[j].wlc_unit == u ||
			    same(&m->mli[j].link_addr, &l->link_addr)) return 0;
			if (unicast(&p->addr[u]) && same(&p->addr[m->mli[j].wlc_unit], &p->addr[u])) {
				p->detail = "cfg_conflict";
				return 0;
			}
		}
	}
	if (p->filled && !anchor(s, p, used, port, &mld)) return 0;
	if (!bt10_mlo_collect_ex(&g, m, s->wl[map].dev, ifaces,
	    p->filled ? &mld : NULL, p->filled ? NULL : p->addr, 1)) {
		p->detail = g.reason ?: "topology";
		return 0;
	}
	/* Local MLI units may outnumber the negotiated peer links. Keep
	 * association (group identity) separate from current TX activity. */
	if (!(g.units & (1u << map)) || (g.assoc_units & ~g.units) ||
	    (!down && g.assoc_units != p->mask) ||
	    !g.active_units || (g.active_units & ~g.assoc_units)) return 0;
	p->filled &= g.assoc_units;
	p->detail = "cfg_conflict";
	if (unicast(&mld) && !same(&mld,&g.mld)) return 0;
	for (int u = 0; u < RADIOS; u++) {
		if (g.assoc_units & (1u << u)) continue;
		/* Invariant 2 vs 3: claimed non-member triggers cfg_conflict;
		 * unclaimed static placeholder was already cleared and skips. */
		if ((down && (p->cfg_claimed & (1u << u))) || !same(&p->addr[u], &zero))
			return 0;
	}
	for (int i = 0; i < m->num_links; i++) {
		int u = m->mli[i].wlc_unit;
		if (!(g.assoc_units & (1u << u))) continue;
		if (g.inferred[i]) p->filled |= 1u << u;
		if (!unicast(&g.peer[i].ea) ||
		    (unicast(&p->addr[u]) && !same(&g.peer[i].ea,&p->addr[u]))) return 0;
		if (p->aid[u] && (p->aid[u] != (g.peer[i].aid & 0x3fff) ||
		    p->age[u] > g.sta[i].in)) return 0;
		/* Only an AP can attest authorization of a downstream peer.
		 * A STA's BSSID record need not expose the same flag. */
		if ((down || g.active_units != g.units || p->filled) && !g.verified[i]) {
			p->detail = "sta_unverified";
			return 0;
		}
		if (down && !(g.sta[i].flags & WL_STA_AUTHO)) {
			p->detail = "sta_unauthorized";
			return 0;
		}
		p->addr[u] = g.peer[i].ea;
		p->aid[u] = g.peer[i].aid;
		p->age[u] = g.sta[i].in;
	}
	p->mld = g.mld;
	p->mask = g.assoc_units;
	p->active = g.active_units;
	p->detail = NULL;
	return 1;
}

struct candidate {
	struct partner links;
	struct bh_port port;
	mac_t remote, mld;
	int unit;
};
#include "bt10_airtime.h"

struct tx_sample {
	unsigned index, aid, age, sent, dropped, retried;
	time_t when;
	mac_t remote;
	char group[32];
};
static struct tx_sample previous[BH_PORTS];

static int station(char *dev, mac_t *addr, mac_t *mld, struct tx_sample *tx)
{
	union { sta_info_t sta; uint8 data[2048]; } b = {0};
	sta_info_t *v = &b.sta;
	if (wl_iovar_getbuf(dev, "sta_info", addr, 6, &b, sizeof(b)) ||
	    v->ver != WL_STA_VER_8 || v->len > sizeof(b) ||
	    v->len < offsetof(sta_info_t, tx_pkts_fw_total) ||
	    !(v->flags & WL_STA_ASSOC) || !same(&v->ea, addr)) return 0;
	if (v->len >= offsetof(sta_info_t, peer_mld) + sizeof(v->peer_mld) &&
	    unicast(&v->peer_mld)) *mld = v->peer_mld;
	if (tx) {
		if (!(v->flags & WL_STA_SCBSTATS) || !v->aid) return 0;
		tx->aid = v->aid;
		tx->age = v->in;
		tx->sent = v->tx_pkts_total;
		tx->dropped = v->tx_pkts_retry_exhausted;
		tx->retried = v->tx_pkts_retries;
	}
	return 1;
}

/* This metric is a TX retry-attempt percentage, never a loss rate. A
 * single kernel egress carrying several radios cannot use one SCB's rate. */
static int retries(struct survey *s, struct candidate *c, struct tx_sample *tx)
{
	mac_t mld = {{0}};
	if (!station(s->wl[c->unit].dev, &c->remote, &mld, tx) ||
	    (unicast(&mld) && !same(&mld, &c->mld))) return -1;
	tx->when = s->now;
	tx->index = c->port.index;
	tx->remote = c->remote;
	strcpy(tx->group, c->port.group);
	for (int i = 0; i < BH_PORTS; i++) {
		const struct tx_sample *old = &previous[i];
		uint64_t frames, attempts, drops;
		if (old->index != tx->index || old->aid != tx->aid ||
		    !same(&old->remote, &tx->remote) || strcmp(old->group, tx->group))
			continue;
		if (tx->when <= old->when || tx->when-old->when > 6 ||
		    tx->age < old->age || tx->sent < old->sent ||
		    tx->dropped < old->dropped || tx->retried < old->retried) return -1;
		drops = tx->dropped - old->dropped;
		frames = tx->sent - old->sent + drops;
		attempts = tx->retried - old->retried;
		if (frames < 32 || (!attempts && drops)) return -1;
		return (int)(100 * attempts / (attempts + frames));
	}
	return -1;
}

static void record(struct candidate *c, struct outlet *o, uint32_t ip,
		   int down, const unsigned char *node, struct partner *p)
{
	struct in_addr a = {.s_addr = htonl(ip)};
	const unsigned char *m = p->mld.octet;
	struct bh_port *out = &c->port;
	c->links = *p;
	c->remote = p->addr[o->unit];
	c->mld = p->mld;
	c->unit = o->unit;
	memset(out, 0, sizeof(*out));
	strcpy(out->dev, o->dev);
	inet_ntop(AF_INET, &a, out->peer, sizeof(out->peer));
	snprintf(out->group, sizeof(out->group), "%c%02x%02x%02x%02x%02x%02x-%02x%02x%02x%02x%02x%02x-%x",
		 down ? 'd' : 'u', node[0],node[1],node[2],node[3],node[4],node[5],
		 m[0],m[1],m[2],m[3],m[4],m[5],p->mask & 7);
	out->down = down;
	out->links = __builtin_popcount(p->mask);
	out->active_mask = p->active;
	out->filled = p->filled;
	for (int u = 0; u < RADIOS; u++) {
		if (!(p->mask & (1u << u))) continue;
		memcpy(out->station[u], &p->addr[u], 6);
		out->aid[u] = p->aid[u];
		out->age[u] = p->age[u];
		memcpy(out->bssid[u], &p->bssid[u], 6);
	}
	out->retry = -1;
	out->index = o->idx;
}

static uint32_t address(const unsigned char ip[4])
{
	uint32_t v;
	memcpy(&v, ip, 4);
	return ntohl(v);
}

static int recent(const CM_CLIENT_TABLE *t, int i, time_t now)
{
	time_t seen = t->reportStartTime[i];
	return seen > 0 && seen <= now && now - seen < OFFLINE_THRESHOLD;
}

static int is_onboarding(int re)
{
	if (setting("bt10_ob_auto", "1") || setting("x_Setting", "0"))
		return 1;
	if (re) {
		const char *g = nvram_get("cfg_group");
		if (!g || !*g) return 1;
	}
	return 0;
}

/* Kept apart from candidates so an observer can never claim an egress.
 * Publish them last, and only when no eligible queue row already exists. */
static struct bh_port observers[CFG_CLIENT_NUM + 1];
static int observer_count;

static void add_uplink_observer(const char *dev, const char *reason, const char *detail)
{
	if (observer_count >= (int)(sizeof(observers) / sizeof(observers[0]))) return;
	struct bh_port *o = &observers[observer_count++];
	memset(o, 0, sizeof(*o));
	snprintf(o->dev, sizeof(o->dev), "%s", (dev && *dev) ? dev : "none");
	o->down = 0;
	o->observe = reason;
	o->detail = detail;
}

/* Parse /proc/net/route for br0 default gateway with minimum metric.
 * Ignores VPN/WAN default routes on other interfaces (tun/wg/ppp). */
static uint32_t gateway_route(uint32_t lan, uint32_t mask)
{
	char line[512], dev[16];
	unsigned dest, gw, flags, refcnt, use, metric, rmask;
	uint32_t best = 0;
	unsigned best_metric = UINT_MAX;
	int tie = 0;
	FILE *f = fopen(ROUTE_PATH, "r");
	if (!f) return 0;
	while (fgets(line, sizeof(line), f)) {
		if (sscanf(line, "%15s%x%x%x%u%u%u%x", dev, &dest, &gw, &flags,
			   &refcnt, &use, &metric, &rmask) != 8)
			continue;
		if (strcmp(dev, "br0") || dest != 0 || rmask != 0 ||
		    (flags & 3) != 3 || !gw)
			continue;
		uint32_t ip = ntohl(gw);
		if (!bt10_on_lan(ip, lan, mask)) continue;
		if (!best || metric < best_metric) {
			best = ip;
			best_metric = metric;
			tie = 0;
		} else if (metric == best_metric && ip != best) {
			tie = 1;
		}
	}
	fclose(f);
	return tie ? 0 : best;
}

static uint32_t gateway_nvram(uint32_t lan, uint32_t mask)
{
	const char *s = nvram_get("cfg_masterip");
	struct in_addr a;
	if (!s || !*s || inet_pton(AF_INET, s, &a) != 1) return 0;
	uint32_t ip = ntohl(a.s_addr);
	return bt10_on_lan(ip, lan, mask) ? ip : 0;
}

static uint32_t parent_ip_from_table(const struct survey *s, const CM_CLIENT_TABLE *t, int self)
{
	if (!t || self <= 0 || self >= t->count || t->count < 2 || t->count > CFG_CLIENT_NUM)
		return 0;
	int want_level = t->level[self] - 1;
	if (want_level < 0) return 0;
	uint32_t chosen = 0;
	int hits = 0;
	for (int i = 0; i < t->count; i++) {
		if (i == self) continue;
		if (i > 0 && !recent(t, i, s->now)) continue;
		if (t->level[i] != want_level) continue;
		uint32_t ip = address(t->ipAddr[i]);
		if (!bt10_on_lan(ip, s->lan, s->mask)) continue;
		int dup = 0;
		for (int j = 0; j < t->count; j++)
			if (j != i && (j == 0 || recent(t, j, s->now)) &&
			    address(t->ipAddr[j]) == ip) { dup = 1; break; }
		if (dup) continue;
		chosen = ip;
		hits++;
	}
	return hits == 1 ? chosen : 0;
}

static uint32_t resolve_re_peer_ip(const struct survey *s, const CM_CLIENT_TABLE *t, int self)
{
	uint32_t ip = parent_ip_from_table(s, t, self);
	if (ip) return ip;
	ip = gateway_route(s->lan, s->mask);
	if (ip) return ip;
	return gateway_nvram(s->lan, s->mask);
}

static int is_wireless_brif(const char *name)
{
	return !strncmp(name, "wl", 2) || !strncmp(name, "wds", 3);
}

static int non_wireless_brport_name(int port, char out[16])
{
	struct dirent64 *de;
	DIR *dir = opendir(BRIDGE "brif");
	int found = 0;
	out[0] = 0;
	if (!dir || port <= 0) { if (dir) closedir(dir); return 0; }
	while ((de = readdir64(dir))) {
		const char *name = de->d_name;
		if (!*name || name[0] == '.' || strlen(name) >= 16) continue;
		if (bridge_value(name, "state") != BR_STATE_FORWARDING) continue;
		if (bridge_value(name, "port_no") != port) continue;
		if (!is_wireless_brif(name)) {
			strcpy(out, name);
			found = 1;
		}
		break;
	}
	closedir(dir);
	return found;
}

static int re_is_wired(const struct survey *s, const CM_CLIENT_TABLE *t, int self,
		       char wired_dev[16], const char **detail)
{
	wired_dev[0] = 0;
	if (t && self > 0 && self < t->count && t->activePath[self] == 1) {
		int p = -1;
		if (unicast(t->macAddr[0])) p = fdb_port(t->macAddr[0]);
		if ((p <= 0 || !non_wireless_brport_name(p, wired_dev)) &&
		    unicast(t->realMacAddr[0]) && !same(t->realMacAddr[0], t->macAddr[0])) {
			p = fdb_port(t->realMacAddr[0]);
			if (p > 0) non_wireless_brport_name(p, wired_dev);
		}
		if (!wired_dev[0]) strcpy(wired_dev, "eth");
		*detail = "activePath";
		return 1;
	}
	if (t && t->count >= 2 && self > 0 && self < t->count) {
		int p = -1;
		if (unicast(t->macAddr[0])) p = fdb_port(t->macAddr[0]);
		if (p > 0 && non_wireless_brport_name(p, wired_dev)) {
			*detail = "fdb";
			return 1;
		}
		if (unicast(t->realMacAddr[0]) && !same(t->realMacAddr[0], t->macAddr[0])) {
			p = fdb_port(t->realMacAddr[0]);
			if (p > 0 && non_wireless_brport_name(p, wired_dev)) {
				*detail = "fdb";
				return 1;
			}
		}
	}
	(void)s;
	return 0;
}

static int upstream(struct survey *s, const CM_CLIENT_TABLE *t, int self,
		    struct candidate *out, int capacity)
{
	struct partner p = {0};
	int i, n = 0, a = s->primary;
	char wired_dev[16] = {0};
	const char *wired_detail = NULL;
	if (!s->re) return 0;
	if (is_onboarding(1)) {
		add_uplink_observer("none", "onboarding", "cfg_group_or_setup");
		return 0;
	}
	if (listed("sta_phy_ifnames", "dpsta")) {
		add_uplink_observer("dpsta", "dpsta", "unsupported");
		return 0;
	}
	if (re_is_wired(s, t, self, wired_dev, &wired_detail)) {
		add_uplink_observer(wired_dev, "wired", wired_detail);
		return 0;
	}
	if (!s->gateway) s->gateway = resolve_re_peer_ip(s, t, self);
	if (!bt10_on_lan(s->gateway, s->lan, s->mask)) {
		add_uplink_observer(a >= 0 && a < RADIOS ? s->wl[a].dev : "none",
				    "no_peer_ip", "lan_check");
		return 0;
	}
	for (i = 0; i < RADIOS; i++) {
		char *dev = s->wl[i].dev;
		if (s->disabled[i]) {
			if (s->wl[i].idx || (a >= 0 && i == a && !s->auto_primary)) {
				add_uplink_observer(dev, "sta_config", "disabled");
				return 0;
			}
			continue;
		}
		if (s->ap[i] == 1) continue;
		if (s->ap[i] || !listed("sta_ifnames", dev) || !listed("sta_phy_ifnames", dev)) {
			add_uplink_observer(dev, "sta_config", s->ap[i] ? "ap_mode" : "unlisted");
			return 0;
		}
		if (wl_ioctl(dev, WLC_GET_BSSID, &p.addr[i], 6)) {
			/* The Linux wrapper collapses BCME_NOTASSOCIATED to -1.
			 * Require a second successful query proving no associated
			 * station, only on an unused, non-forwarding radio. */
			struct { uint32 count; mac_t ea[512]; } *list;
			int idle_ok = 0;
			if (!((a >= 0 && i == a && !s->auto_primary) || s->wl[i].idx)) {
				list = calloc(1, sizeof(*list));
				if (list) {
					list->count = 512;
					if (!wl_ioctl(dev, WLC_GET_ASSOCLIST, list, (int)sizeof(*list)) &&
					    !list->count)
						idle_ok = 1;
					free(list);
				}
			}
			if (!idle_ok) {
				add_uplink_observer(dev, "bssid", "unverified_idle");
				return 0;
			}
			continue;
		}
		if (!unicast(&p.addr[i])) {
			static const mac_t zero;
			if (!same(&p.addr[i], &zero) || s->wl[i].idx) {
				add_uplink_observer(dev, "bssid", "invalid_bssid");
				return 0;
			}
			continue;
		}
		p.mask |= 1u << i;
	}
	/* Dynamically pick the actual forwarding STA uplink (br0 state==3)
	 * without requiring wet==1 or auxiliary links to be bridge members. */
	if (a < 0 || a >= RADIOS || !(p.mask & (1u << a)) || !s->wl[a].idx || s->ap[a]) {
		if (!s->auto_primary && a < 0) {
			add_uplink_observer("none", "no_primary", "amas_ifname");
			return 0;
		}
		int map_u = unit(nvram_get("mlo_map"));
		int picked = -1, wet_picked = -1, wet_hits = 0, fwd_hits = 0;
		for (i = 0; i < RADIOS; i++) {
			if (s->ap[i] || !(p.mask & (1u << i)) || !s->wl[i].idx) continue;
			fwd_hits++;
			if (i == map_u) picked = i;
			if (s->wet[i] == 1) { wet_picked = i; wet_hits++; }
			if (picked < 0) picked = i;
		}
		if (map_u >= 0 && (p.mask & (1u << map_u)) && s->wl[map_u].idx && !s->ap[map_u])
			a = map_u;
		else if (wet_hits == 1)
			a = wet_picked;
		else if (fwd_hits >= 1)
			a = picked;
		else {
			add_uplink_observer(a >= 0 && a < RADIOS ? s->wl[a].dev : "none",
					    "no_forwarding_uplink",
					    p.mask ? "not_forwarding" : "not_associated");
			return 0;
		}
		s->primary = a;
	}
	if (!(p.mask & (1u << a)) || !s->wl[a].idx || s->ap[a]) {
		add_uplink_observer(s->wl[a].dev, "no_forwarding_uplink", "primary_mismatch");
		return 0;
	}
	if (p.mask == (1u << a)) {
		sta_info_t v = {0};
		if (bt10_mlo_sta(s->wl[a].dev,&p.addr[a],&v) != 1 || !(v.aid & 0x3fff)) {
			add_uplink_observer(s->wl[a].dev, "sta_unverified", "single");
			return 0;
		}
		if (bt10_sta_mld(&v)) {
			/* 1-of-N MLO link: validate via aggregate (min_links=1). */
			if (!aggregate(s, &p, 0, 0)) {
				add_uplink_observer(s->wl[a].dev, "mlo", p.detail ?: "topology");
				return 0;
			}
		} else {
			if ((unsigned)a < RADIOS) {
				p.aid[a] = v.aid & 0x3fff;
				p.age[a] = v.in;
			}
			p.active = p.mask;
		}
	} else if (!aggregate(s, &p, 0, 0)) {
		add_uplink_observer(s->wl[a].dev, "mlo", p.detail ?: "topology");
		return 0;
	}
	/* A sole forwarding primary STA may carry the whole MLD. With
	 * separate egresses, never select an inactive member. */
	unsigned fwd = 0;
	for (i = 0; i < RADIOS; i++)
		if ((p.mask & (1u << i)) && s->wl[i].idx) fwd |= 1u << i;
	if (fwd != (1u << a)) {
		if (p.active & ~fwd) {
			add_uplink_observer(s->wl[a].dev, "forwarding", "inactive_member");
			return 0;
		}
		fwd &= p.active;
	}
	for (i = 0; i < RADIOS; i++) {
		if (!(fwd & (1u << i))) continue;
		if (n == capacity) return 0;
		record(out + n++, &s->wl[i], s->gateway, 0, p.addr[a].octet, &p);
	}
	return n;
}

/* macAddr is the node's traffic identity; realMacAddr is its management
 * identity. For MLO, bind every selected SCB to the node's per-band STA. */
static int child(struct survey *s, CM_CLIENT_TABLE *t, int i, int self,
		 int port, struct candidate *out, int cap, const char **why, const char **detail)
{
	struct partner p = {0};
	uint32_t ip = address(t->ipAddr[i]);
	unsigned mask = 0, covered = 0;
	int path = t->activePath[i], n = 0, j, match = 0;
	if (!recent(t, i, s->now) ||
	    t->level[i] != t->level[self] + 1 || !unicast(t->realMacAddr[i]) ||
	    !bt10_on_lan(ip, s->lan, s->mask)) return 0;
	for (j = 0; j < t->count; j++)
		if (j != i && (j == 0 || recent(t, j, s->now)) &&
		    (address(t->ipAddr[j]) == ip ||
		     same(t->realMacAddr[i], t->realMacAddr[j]) ||
		     (unicast(t->macAddr[i]) && same(t->macAddr[i], t->macAddr[j])))) return 0;
	memcpy(&p.addr[0], t->sta6g[i], 6);
	memcpy(&p.addr[1], t->sta5g[i], 6);
	memcpy(&p.addr[2], t->sta2g[i], 6);
	memcpy(&p.pap[0], t->pap6g[i], 6);
	memcpy(&p.pap[1], t->pap5g[i], 6);
	memcpy(&p.pap[2], t->pap2g[i], 6);
	p.rssi[0] = t->rssi6g[i];
	p.rssi[1] = t->rssi5g[i];
	p.rssi[2] = t->rssi2g[i];
	switch (path) {
	case 2: p.mask = 4; break;
	case 4: case 8: p.mask = 2; break;
	case 128: p.mask = 1; break;
	case 512: break;
	default: return 0; /* wired, mixed, unknown */
	}
	if (path == 512) {
		static const mac_t zero;
		int any_pap = 0;
		for (int u = 0; u < RADIOS; u++)
			if (!same(&p.pap[u], &zero) || p.rssi[u] != 0) any_pap = 1;
		for (int u = 0; u < RADIOS; u++) {
			if (any_pap) {
				/* Unassociated static placeholder from cfg_server:
				 * !unicast(pap) && rssi == 0 -> clear addr and leave
				 * cfg_claimed unset. If rssi != 0, keep to catch conflict. */
				if (!unicast(&p.pap[u]) && p.rssi[u] == 0) {
					if (same(&p.pap[u], &zero) && unicast(&p.addr[u]))
						memset(&p.addr[u], 0, 6);
					else if (!same(&p.pap[u], &zero))
						p.cfg_claimed |= 1u << u;
				} else {
					p.cfg_claimed |= 1u << u;
				}
			} else if (!same(&p.addr[u], &zero)) {
				p.cfg_claimed |= 1u << u;
			}
		}
	}
	/* From this point a recent, unique, direct wireless child may supply
	 * an observation-only RTT even if there is no controllable port. */
	*why = "mlo";
	if (path == 512) {
		if (!aggregate(s, &p, 1, unicast(t->macAddr[i]) ? port : 0)) {
			*detail = p.detail;
			return 0;
		}
	} else {
		int u = __builtin_ctz(p.mask);
		if ((unsigned)u >= RADIOS) return 0;
		sta_info_t v = {0};
		*why = "shared";
		*detail = "sta_unverified";
		if (s->disabled[u]) { *detail = "iface_down"; return 0; }
		if (bt10_mlo_sta(s->wl[u].dev,&p.addr[u],&v) != 1 ||
		    !(v.aid & 0x3fff) || bt10_sta_mld(&v)) return 0;
		if (!(v.flags & WL_STA_AUTHO)) { *detail = "sta_unauthorized"; return 0; }
		p.aid[u] = v.aid & 0x3fff;
		p.age[u] = v.in;
		p.active = p.mask;
		*detail = NULL;
	}
	*why = "ambiguous";
	for (j = 0; j < RADIOS; j++) {
		if (!(p.mask & (1u << j))) continue;
		if (!unicast(&p.addr[j])) return 0;
		for (int k = 0; k < RADIOS; k++)
			if (j != k && same(&p.addr[j], &p.addr[k])) return 0;
		for (int k = 0; k < t->count; k++) {
			if (k == i || (k && !recent(t, k, s->now))) continue;
			if (same(&p.addr[j], t->sta6g[k]) || same(&p.addr[j], t->sta5g[k]) ||
			    same(&p.addr[j], t->sta2g[k])) return 0;
		}
	}
	*why = "fdb";
	if (port < 0) return 0;
	int mgmt = !unicast(t->macAddr[i]) || same(t->macAddr[i], t->realMacAddr[i]) ?
		port : fdb_port(t->realMacAddr[i]);
	if (mgmt < 0 || (mgmt && port && mgmt != port)) return 0;
	if (s->n < 0) { *why = "wds"; return 0; }
	/* A single WDS endpoint may carry all MLO traffic. It is one kernel
	 * queue, even when the driver confirms two or three active links. */
	for (j = 0; j < s->n; j++) {
		struct outlet *o = &s->wds[j];
		unsigned bit = 1u << o->unit;
		if (!(p.mask & bit) || (!same(&o->remote, &p.addr[o->unit]) &&
		    !same(&o->remote, &p.mld))) {
			/* An unrelated WDS is harmless. An excluded radio claiming
			 * the same MLD or a member EA makes ownership ambiguous. */
			if (path != 512) continue;
			int conflict = same(&o->remote, &p.mld);
			for (int u = 0; u < RADIOS; u++)
				if ((p.mask & (1u << u)) && same(&o->remote, &p.addr[u])) conflict = 1;
			if (!conflict) continue;
			*why = "wds";
			return 0;
		}
		if (mask & bit || n == cap) { *why = "wds"; return 0; }
		if ((int)o->brport == port) match++;
		mask |= bit;
		record(out+n++, o, ip, 1, t->realMacAddr[i], &p);
	}
	if (n) {
		/* A management-only FDB hit can corroborate a single exact WDS
		 * peer, never a shared AP or several ambiguous outlets. */
		if (!port && n == 1 && mgmt > 0)
			for (j = 0; j < s->n; j++)
				if (s->wds[j].idx == out[0].port.index &&
				    (int)s->wds[j].brport == mgmt) match++;
		if (match != 1) return 0;
		if (n == 1) return 1;
		*why = "wds";
		if (p.active & ~mask) return 0;
		int selected = 0;
		for (j = 0; j < n; j++) {
			if (!(p.active & (1u << out[j].unit))) continue;
			if (selected != j) out[selected] = out[j];
			selected++;
		}
		/* The observed traffic path must itself be active. */
		for (j = 0; j < s->n; j++)
			if ((int)s->wds[j].brport == port && (p.active & (1u << s->wds[j].unit)))
				return selected;
		return 0;
	}
	if (!port) return 0;
	*why = "shared";
	/* AP fallback is limited to a sole associated peer on the actual FDB
	 * port. A group must not mix a WDS queue with a radio-level queue. */
	for (j = 0; j < RADIOS; j++) {
		struct outlet *o = &s->wl[j];
		mac_t id = {{0}};
		struct { uint32 count; mac_t ea[512]; } *list;
		int sole_ok = 0;
		if (!(p.active & (1u << j)) || !o->idx) continue;
		if (s->ap[j] != 1 || n == cap) return 0;
		for (int k = 0; k < s->n; k++) if (s->wds[k].unit == j) return 0;
		list = calloc(1, sizeof(*list));
		if (!list) return 0;
		list->count = 512;
		sole_ok = !wl_ioctl(o->dev, WLC_GET_ASSOCLIST, list, (int)sizeof(*list)) &&
			list->count == 1 && same(&list->ea[0], &p.addr[j]);
		free(list);
		if (!sole_ok ||
		    !station(o->dev, &p.addr[j], &id, NULL) ||
		    (path == 512 ? !same(&id, &p.mld) : unicast(&id))) return 0;
		if ((int)o->brport == port) match++;
		covered |= 1u << j;
		record(out+n++, o, ip, 1, t->realMacAddr[i], &p);
	}
	return match == 1 && (covered == p.active || (n == 1 && p.active == p.mask)) ? n : 0;
}

static void survey_radios(struct survey *s) __attribute__((noinline));
static void survey_radios(struct survey *s)
{
	for (int i = 0; i < RADIOS; i++) {
		struct outlet *o = &s->wl[i];
		int id = -1;
		snprintf(o->dev, sizeof(o->dev), "wl%d", i);
		o->unit = i;
		s->wet[i] = -1;
		s->disabled[i] = 0;
		if (!bt10_mlo_iface_ready(i, o->dev)) {
			s->disabled[i] = 1;
			s->ap[i] = -1;
			forwarding(o);
			continue;
		}
		if (wl_ioctl(o->dev, WLC_GET_INSTANCE, &id, sizeof(id)) || id != i ||
		    (wl_iovar_getint(o->dev, "ap", &s->ap[i]) &&
		     wl_ioctl(o->dev, WLC_GET_AP, &s->ap[i], sizeof(int))))
			s->ap[i] = -1;
		else if (s->ap[i] == 0) {
			if (wl_iovar_getint(o->dev, "wet_enab", &s->wet[i]) &&
			    wl_iovar_getint(o->dev, "wet", &s->wet[i]))
				s->wet[i] = -1;
		}
		forwarding(o);
	}
}

static int survey_lan(struct survey *s)
{
	struct ifreq req = {.ifr_name = "br0"};
	struct sysinfo si;
	int fd = socket(AF_INET, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (fd < 0) return 0;
	if (!ioctl(fd, SIOCGIFADDR, &req)) {
		s->lan = ntohl(((struct sockaddr_in *)&req.ifr_addr)->sin_addr.s_addr);
		if (!ioctl(fd, SIOCGIFNETMASK, &req))
			s->mask = ntohl(((struct sockaddr_in *)&req.ifr_netmask)->sin_addr.s_addr);
	}
	close(fd);
	if (!s->mask || !bt10_private_ip(s->lan) || sysinfo(&si)) return 0;
	s->now = si.uptime;
	s->re = setting("re_mode", "1");
	s->primary = unit(nvram_get("amas_ifname"));
	s->auto_primary = 1;
	s->gateway = 0;
	survey_radios(s);
	return 1;
}

/* Never retain the first claimant on an ambiguous outlet. Resolve all
 * candidates, even those past the requested output capacity. */
static int publish(struct survey *s, struct candidate *items, int n,
		   struct bh_port *out, int capacity) __attribute__((noinline));
static int publish(struct survey *s, struct candidate *items, int n,
		   struct bh_port *out, int capacity)
{
	struct tx_sample next[BH_PORTS] = {0};
	static struct bh_air_sample air_next[BH_PORTS];
	int used = 0;
	memset(air_next, 0, sizeof(air_next));
	for (int u = 0; u < RADIOS; u++) air_table[u].status = 0;
	for (int i = 0; i < n;) {
		int j = i + 1, conflict = 0;
		while (j < n && !strcmp(items[i].port.group, items[j].port.group)) j++;
		for (int k = i; k < j; k++) {
			const struct bh_port *p = &items[k].port;
			for (int l = 0; l < n; l++)
				if (l != k && (items[l].port.index == p->index ||
				    !strcmp(items[l].port.dev, p->dev) ||
				    (strcmp(items[l].port.group, p->group) && unicast(&items[k].mld) &&
				     same(&items[l].mld, &items[k].mld)))) conflict = 1;
		}
		if (!conflict && used + j-i <= capacity) {
			for (int k = i; k < j; k++) {
				out[used] = items[k].port;
				for (int m = i; m < j; m++)
					out[used].members[items[m].unit] = items[m].port.index;
				unsigned active = out[used].active_mask ?: items[k].links.mask;
				out[used].air_us = -1;
				out[used].air_busy = j-i == 1 || j-i == __builtin_popcount(active) ?
					air_sample(s, &items[k], &air_next[used], j-i == 1, &out[used].air_us) : -1;
				if (j-i == __builtin_popcount(active) &&
				    (active & (1u << items[k].unit)))
					out[used].retry = retries(s, &items[k], &next[used]);
				used++;
			}
		}
		i = j;
	}
	memcpy(previous, next, sizeof(previous));
	memcpy(air_history, air_next, sizeof(air_history));
	return used;
}

static int append_observers(struct bh_port *out, int n, int capacity)
{
	for (int i = 0; i < observer_count && n < capacity; i++) {
		int j;
		for (j = 0; j < n; j++) {
			if (out[j].down != observers[i].down) continue;
			if (!observers[i].down) break;
			if (!strcmp(out[j].peer, observers[i].peer)) break;
		}
		if (j == n) out[n++] = observers[i];
	}
	return n;
}

static int resolve(struct survey s, CM_CLIENT_TABLE *t, struct bh_port *out, int capacity) __attribute__((noinline));
static int resolve(struct survey s, CM_CLIENT_TABLE *t, struct bh_port *out, int capacity)
{
	struct candidate *items = NULL;
	int n = 0, self = -1, valid_table = 0, ret = 0;
	observer_count = 0;
	if (!s.re && is_onboarding(0)) return 0;
	if (s.re && is_onboarding(1)) {
		add_uplink_observer("none", "onboarding", "cfg_group_or_setup");
		return 0;
	}
	items = calloc(CFG_CLIENT_NUM * RADIOS, sizeof(*items));
	if (!items) return 0;
	if (t && t->count >= 2 && t->count <= CFG_CLIENT_NUM) {
		valid_table = 1;
		for (int i = 0; i < t->count; i++) {
			if (address(t->ipAddr[i]) != s.lan) continue;
			if (self >= 0 || (i != 0) != s.re || (i && !recent(t, i, s.now))) {
				self = -1;
				valid_table = 0;
				break;
			}
			self = i;
		}
		if (self < 0) valid_table = 0;
	}
	n = upstream(&s, valid_table ? t : NULL, self, items, RADIOS);
	if (!valid_table || self < 0) goto done;
	find_wds(&s);
	for (int i = 1; i < t->count; i++) {
		int port;
		const char *why = NULL, *detail = NULL;
		if (i == self || !recent(t, i, s.now)) continue;
		port = fdb_port(unicast(t->macAddr[i]) ? t->macAddr[i] : t->realMacAddr[i]);
		int found = child(&s, t, i, self, port, items+n, RADIOS, &why, &detail);
		n += found;
		if (why) {
			const unsigned char *mac = t->realMacAddr[i];
			struct bh_port *o = &observers[observer_count++];
			struct in_addr a = {.s_addr = htonl(address(t->ipAddr[i]))};
			memset(o, 0, sizeof(*o));
			inet_ntop(AF_INET, &a, o->peer, sizeof(o->peer));
			snprintf(o->group, sizeof(o->group), "%02x%02x%02x%02x%02x%02x",
				mac[0],mac[1],mac[2],mac[3],mac[4],mac[5]);
			o->down = 1;
			o->observe = found ? "ambiguous" : why;
			o->detail = detail;
		}
	}
done:
	ret = publish(&s, items, n, out, capacity);
	free(items);
	return ret;
}

int bh_discover(struct bh_port *out, int capacity)
{
	struct survey s = {0};
	CM_CLIENT_TABLE *t;
	int n;
	if (!out || capacity <= 0 || !setting("productid","BT10") ||
	    !setting("lan_ifname","br0") || !survey_lan(&s)) return 0;
	if (capacity > BH_PORTS) capacity = BH_PORTS;
	t = clients();
	n = resolve(s, t, out, capacity);
	free(t);
	return append_observers(out, n, capacity);
}
