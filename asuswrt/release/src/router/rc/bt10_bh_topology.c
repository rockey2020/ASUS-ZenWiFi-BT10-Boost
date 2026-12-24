/* BT10 AiMesh egress discovery. Read only. Never infer a radio from SSID,
 * link order, channel number, or the presence of a default route alone. */
#ifndef _LARGEFILE64_SOURCE
#define _LARGEFILE64_SOURCE
#endif
#include <stdio.h>
#include <errno.h>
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
extern int wl_ioctl(char *, int, void *, int);
extern int wl_iovar_getbuf(char *, char *, void *, int, void *, int);

/* Same cfg_server ABI as BT10 ARM httpd, including the per-model flags. */
#ifdef __arm__
typedef char check_bt10_cfg_size[sizeof(CM_CLIENT_TABLE) == 20348 ? 1 : -1];
#endif

#define RADIOS 3
#ifndef BRIDGE
#define BRIDGE "/sys/class/net/br0/"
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
	int n, ap[RADIOS], re, primary;
	uint32_t lan, mask, gateway; /* host byte order */
	time_t now;
};
struct partner {
	mac_t addr[RADIOS], mld;
	unsigned mask;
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
	if (!f) return 0;
	while ((n = fread(rows, sizeof(rows[0]), 64, f)) > 0) {
		total += n;
		if (total > 4096) { port = 0; break; }
		for (i = 0; i < n; i++) {
			int p = rows[i].port_no | (rows[i].port_hi << 8);
			if (!same(rows[i].mac_addr, mac)) continue;
			if (rows[i].is_local || (port && port != p)) {
				fclose(f);
				return 0;
			}
			port = p;
		}
	}
	if (ferror(f)) port = 0;
	fclose(f);
	return port;
}

static int mlo(char *dev, mac_t *peer, void *data, int len)
{
	struct { uint16 cmd, len; uint8 payload[8]; } req = {0};
	req.cmd = peer ? WL_MLO_CMD_SCB_STATS : WL_MLO_CMD_INFO;
	req.len = peer ? 6 : 4;
	if (peer) memcpy(req.payload, peer, 6);
	return !wl_iovar_getbuf(dev, "mlo", &req, peer ? 12 : 8, data, len);
}

struct tx_sample;
static int station(char *dev, mac_t *addr, mac_t *mld, struct tx_sample *tx);

/* Resolve link IDs through MLI, not the driver's array positions. Only
 * accept an exact set of active, associated SCBs sharing a single MLD. */
static int aggregate(struct survey *s, struct partner *p, int down)
{
	union { uint64 align; unsigned char data[16384]; } buf = {0};
	union { wl_scb_mlo_stats_v2_t v; unsigned char data[1536]; } stats = {0};
	wl_mlo_info_v1_t *m = (void *)buf.data;
	int i, j, map = unit(nvram_get("mlo_map"));
	unsigned ids = 0, mask = 0;
	if (map < 0 || !mlo(s->wl[map].dev, NULL, m, sizeof(buf)) ||
	    m->ver != WL_MLO_INFO_VER_1 || !m->enab || !m->mlo_active ||
	    !unicast(&m->self_mld_addr) || m->len > sizeof(buf) ||
	    m->num_links < 2 || m->num_links > RADIOS ||
	    m->no_of_mlo_scb > WL_MAX_MLO_SCB ||
	    m->len < offsetof(wl_mlo_info_v1_t, msi) + m->no_of_mlo_scb * sizeof(*m->msi))
		return 0;
	for (i = 0; i < m->num_links; i++) {
		wl_mlo_link_info_v1_t *l = &m->mli[i];
		int u = l->wlc_unit;
		if (u >= RADIOS || l->link_id >= 8 || !unicast(&l->link_addr) ||
		    l->mode != (down ? WL_MLO_LINK_MODE_AP : WL_MLO_LINK_MODE_STA))
			return 0;
		for (j = 0; j < i; j++)
			if (m->mli[j].link_id == l->link_id || m->mli[j].wlc_unit == u ||
			    same(&m->mli[j].link_addr, &l->link_addr))
				return 0;
		for (j = 0; j < m->no_of_mlo_scb; j++) {
			wl_mlo_scb_info_v1_t *r = &m->msi[j];
			if (r->scb_link_id != l->link_id || !same(&p->addr[u], &r->ea) ||
			    !unicast(&r->ea)) continue;
			if (!unicast(&r->peer_mld_addr) || (mask & (1u << u)) ||
			    (mask && !same(&p->mld, &r->peer_mld_addr))) return 0;
			p->mld = r->peer_mld_addr;
			ids |= 1u << l->link_id;
			mask |= 1u << u;
		}
	}
	if (!mask || !(mask & (mask-1)) || (!down && mask != p->mask)) return 0;
	j = 0;
	for (i = 0; i < m->no_of_mlo_scb; i++) {
		wl_mlo_scb_info_v1_t *r = &m->msi[i];
		if (!same(&r->peer_mld_addr, &p->mld)) continue;
		if (r->active_link_map != ids || r->assoc_linkid_bmp != ids ||
		    r->scb_link_id >= 8 || !(ids & (1u << r->scb_link_id))) return 0;
		j++;
	}
	if (j != __builtin_popcount(mask)) return 0;
	for (i = 0; i < RADIOS; i++)
		for (j = 0; j < i; j++)
			if ((mask & (1u << i)) && (mask & (1u << j)) &&
			    same(&p->addr[i], &p->addr[j])) return 0;
	if (mlo(s->wl[map].dev, &p->mld, &stats, sizeof(stats))) {
		if (stats.v.ver != WL_SCB_MLO_STATS_VER_2 ||
		    stats.v.len < sizeof(stats.v) || stats.v.len > sizeof(stats) ||
		    !same(&stats.v.mld_addr, &p->mld) ||
		    (unsigned)stats.v.active_link_bmp != ids) return 0;
	} else {
		/* Some builds expose association data without SCB MLO counters.
		 * Require independent, current STA confirmation on every radio.
		 * A malformed or contradictory SCB reply above always vetoes. */
		for (i = 0; i < RADIOS; i++) {
			mac_t id = {{0}};
			if (!(mask & (1u << i))) continue;
			if (!station(s->wl[i].dev, &p->addr[i], &id, NULL) ||
			    !same(&id, &p->mld)) return 0;
		}
	}
	p->mask = mask;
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
	out->retry = -1;
	out->index = o->idx;
}

static int upstream(struct survey *s, struct candidate *out, int capacity)
{
	struct partner p = {0};
	mac_t id = {{0}};
	int i, n = 0, a = s->primary;
	if (!s->re || a < 0 || !s->wl[a].idx || s->ap[a] ||
	    !bt10_on_lan(s->gateway, s->lan, s->mask)) return 0;
	for (i = 0; i < RADIOS; i++) {
		char *dev = s->wl[i].dev;
		if (s->ap[i] == 1) continue;
		if (s->ap[i] || !listed("sta_ifnames", dev) || !listed("sta_phy_ifnames", dev))
			return 0;
		if (wl_ioctl(dev, WLC_GET_BSSID, &p.addr[i], 6)) {
			/* The Linux wrapper collapses BCME_NOTASSOCIATED to -1.
			 * Require a second successful query proving no associated
			 * station, only on an unused, non-forwarding radio. */
			struct { uint32 count; mac_t ea; } list = {.count=1};
			if (i == a || s->wl[i].idx ||
			    wl_ioctl(dev, WLC_GET_ASSOCLIST, &list, sizeof(list)) || list.count)
				return 0;
			continue;
		}
		if (!unicast(&p.addr[i])) {
			static const mac_t zero;
			if (!same(&p.addr[i], &zero) || s->wl[i].idx) return 0;
			continue;
		}
		p.mask |= 1u << i;
	}
	if (!(p.mask & (1u << a))) return 0;
	if (p.mask == (1u << a)) {
		if (!station(s->wl[a].dev, &p.addr[a], &id, NULL) || unicast(&id)) return 0;
	} else if (!aggregate(s, &p, 0)) return 0;
	for (i = 0; i < RADIOS; i++) {
		if (!(p.mask & (1u << i)) || !s->wl[i].idx) continue;
		if (n == capacity) return 0;
		record(out + n++, &s->wl[i], s->gateway, 0, p.addr[a].octet, &p);
	}
	return n;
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

/* macAddr is the node's traffic identity; realMacAddr is its management
 * identity. For MLO, bind every selected SCB to the node's per-band STA. */
static int child(struct survey *s, CM_CLIENT_TABLE *t, int i, int self,
		 int port, struct candidate *out, int cap)
{
	struct partner p = {0};
	uint32_t ip = address(t->ipAddr[i]);
	unsigned mask = 0, covered = 0;
	int path = t->activePath[i], n = 0, j, match = 0;
	if (port <= 0 || !recent(t, i, s->now) ||
	    t->level[i] != t->level[self] + 1 || !unicast(t->realMacAddr[i]) ||
	    !bt10_on_lan(ip, s->lan, s->mask)) return 0;
	for (j = 0; j < t->count; j++)
		if (j != i && (j == 0 || recent(t, j, s->now)) &&
		    (address(t->ipAddr[j]) == ip ||
		     same(t->realMacAddr[i], t->realMacAddr[j]))) return 0;
	memcpy(&p.addr[0], t->sta6g[i], 6);
	memcpy(&p.addr[1], t->sta5g[i], 6);
	memcpy(&p.addr[2], t->sta2g[i], 6);
	switch (path) {
	case 2: p.mask = 4; break;
	case 4: case 8: p.mask = 2; break;
	case 128: p.mask = 1; break;
	case 512: if (!aggregate(s, &p, 1)) return 0; break;
	default: return 0; /* wired, mixed, unknown */
	}
	for (j = 0; j < RADIOS; j++) {
		if (!(p.mask & (1u << j))) continue;
		if (!unicast(&p.addr[j])) return 0;
		for (int k = 0; k < t->count; k++) {
			if (k == i || (k && !recent(t, k, s->now))) continue;
			if (same(&p.addr[j], t->sta6g[k]) || same(&p.addr[j], t->sta5g[k]) ||
			    same(&p.addr[j], t->sta2g[k])) return 0;
		}
	}
	/* A single WDS endpoint may carry all MLO traffic. It is one kernel
	 * queue, even when the driver confirms two or three active links. */
	for (j = 0; j < s->n; j++) {
		struct outlet *o = &s->wds[j];
		unsigned bit = 1u << o->unit;
		if (!(p.mask & bit) || (!same(&o->remote, &p.addr[o->unit]) &&
		    !same(&o->remote, &p.mld))) continue;
		if (mask & bit || n == cap) return 0;
		if ((int)o->brport == port) match++;
		mask |= bit;
		record(out+n++, o, ip, 1, t->realMacAddr[i], &p);
	}
	if (n) return match == 1 ? n : 0;
	/* AP fallback is limited to a sole associated peer on the actual FDB
	 * port. A group must not mix a WDS queue with a radio-level queue. */
	for (j = 0; j < RADIOS; j++) {
		struct outlet *o = &s->wl[j];
		mac_t id = {{0}};
		struct { uint32 count; mac_t ea[2]; } list = {.count = 2};
		if (!(p.mask & (1u << j)) || !o->idx) continue;
		if (s->ap[j] != 1 || n == cap) return 0;
		for (int k = 0; k < s->n; k++) if (s->wds[k].unit == j) return 0;
		if (wl_ioctl(o->dev, WLC_GET_ASSOCLIST, &list, sizeof(list)) ||
		    list.count != 1 || !same(&list.ea[0], &p.addr[j]) ||
		    !station(o->dev, &p.addr[j], &id, NULL) ||
		    (path == 512 ? !same(&id, &p.mld) : unicast(&id))) return 0;
		if ((int)o->brport == port) match++;
		covered |= 1u << j;
		record(out+n++, o, ip, 1, t->realMacAddr[i], &p);
	}
	return match == 1 && (covered == p.mask || n == 1) ? n : 0;
}

static uint32_t gateway(void)
{
	char line[512], dev[16];
	unsigned dest, gw, flags;
	uint32_t result = 0;
	FILE *f = fopen("/proc/net/route", "r");
	if (!f) return 0;
	while (fgets(line, sizeof(line), f)) {
		if (sscanf(line, "%15s%x%x%x", dev, &dest, &gw, &flags) != 4 ||
		    dest || !(flags & 1)) continue;
		if (result || strcmp(dev, "br0") || !(flags & 2) || !gw) {
			result = 0;
			break;
		}
		result = ntohl(gw);
	}
	fclose(f);
	return result;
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
	if (s->re) s->gateway = gateway();
	for (int i = 0; i < RADIOS; i++) {
		struct outlet *o = &s->wl[i];
		int id = -1;
		snprintf(o->dev, sizeof(o->dev), "wl%d", i);
		o->unit = i;
		if (wl_ioctl(o->dev, WLC_GET_INSTANCE, &id, sizeof(id)) || id != i ||
		    wl_ioctl(o->dev, WLC_GET_AP, &s->ap[i], sizeof(int)))
			s->ap[i] = -1;
		forwarding(o);
	}
	return 1;
}

/* Never retain the first claimant on an ambiguous outlet. Resolve all
 * candidates, even those past the requested output capacity. */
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
				    !strcmp(items[l].port.dev, p->dev))) conflict = 1;
		}
		if (!conflict && used + j-i <= capacity) {
			for (int k = i; k < j; k++) {
				out[used] = items[k].port;
				out[used].air_busy = j-i == 1 || j-i == (int)out[used].links ?
					air_sample(s, &items[k], &air_next[used], j-i == 1) : -1;
				if (j-i == (int)out[used].links)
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

static int resolve(struct survey s, CM_CLIENT_TABLE *t, struct bh_port *out, int capacity)
{
	struct candidate items[CFG_CLIENT_NUM * RADIOS];
	int n, self = -1;
	n = upstream(&s, items, RADIOS);
	if (!t || t->count < 2 || t->count > CFG_CLIENT_NUM) goto done;
	for (int i = 0; i < t->count; i++) {
		if (address(t->ipAddr[i]) != s.lan) continue;
		if (self >= 0 || (i != 0) != s.re || (i && !recent(t, i, s.now))) goto done;
		self = i;
	}
	if (self < 0) goto done;
	find_wds(&s);
	if (s.n < 0) goto done;
	for (int i = 1; i < t->count; i++) {
		int port;
		if (i == self || !recent(t, i, s.now)) continue;
		port = fdb_port(unicast(t->macAddr[i]) ? t->macAddr[i] : t->realMacAddr[i]);
		n += child(&s, t, i, self, port, items+n, RADIOS);
	}
done:
	return publish(&s, items, n, out, capacity);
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
	return n;
}
