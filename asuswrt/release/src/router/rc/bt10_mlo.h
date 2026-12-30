#ifndef BT10_MLO_H
#define BT10_MLO_H
/* impl103 read-only MLO snapshots. MLI array positions, link IDs and radio
 * units are three separate namespaces. Index peer/sta by MLI position.
 * The two callers each run a single sampling loop in their own process. */
#include <errno.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <wlioctl.h>
extern char *nvram_get(const char *);
#ifndef BH_SYS_NET
#ifdef DIAG_SYS_NET
#define BH_SYS_NET DIAG_SYS_NET
#else
#define BH_SYS_NET "/sys/class/net"
#endif
#endif
#ifndef BT10_WL_LOCAL_WRAPPERS
extern int wl_ioctl(char *, int, void *, int);
extern int wl_iovar_getbuf(char *, char *, void *, int, void *, int);
#if !defined(bt10_wl_drvinfo_ok) && !defined(BT10_BHD_TEST) && !defined(BT10_WL_TEST_STUBS)
#include <unistd.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <net/if.h>
#include <linux/types.h>
#include <linux/sockios.h>
#include <linux/ethtool.h>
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
#endif
#endif

#define BT10_MLO_MAX 3
_Static_assert(sizeof(wl_mlo_scb_info_v1_t) == 24, "wl_mlo_scb_info_v1_t 24B ABI");
union bt10_mlo_buf { uint64 align; char bytes[16384]; };
struct bt10_mlo_group {
	struct ether_addr mld;
	wl_mlo_scb_info_v1_t peer[BT10_MLO_MAX];
	sta_info_t sta[BT10_MLO_MAX];
	wl_scb_mlo_stats_v2_t stats;
	/* ids/units describe the local MLI table. reported_assoc is a raw
	 * primary MSI value. Only a successful collect establishes assoc. */
	unsigned ids, units, reported_assoc, assoc, assoc_units;
	unsigned active, active_units, scb_source;
	const char *lookup[BT10_MLO_MAX];
	int present[3], secondary[3], verified[3], inferred[3], alias, local;
	unsigned scb_tries, scb_zero, scb_exact, scb_foreign, scb_local, scb_alias, scb_bad, scb_io;
	const char *issue[3], *reason, *scb;
};

static inline int bt10_eq(const struct ether_addr *a, const struct ether_addr *b)
{
	return !memcmp(a, b, 6);
}

static inline int bt10_zero(const struct ether_addr *a)
{
	static const struct ether_addr zero;
	return bt10_eq(a, &zero);
}

static inline int bt10_zero_ea(const struct ether_addr *a)
{
	return bt10_zero(a);
}

static inline int bt10_mac(const struct ether_addr *a)
{
	return !(a->octet[0] & 1) && !bt10_zero(a);
}

/* Strict 24-byte full-zero Form 1C empty MSI slot predicate. Any slot with
 * zero ea/peer_mld_addr but non-zero trailing fields is a malformed dirty row. */
static inline int bt10_msi_row_zero(const wl_mlo_scb_info_v1_t *q)
{
	static const wl_mlo_scb_info_v1_t z;
	return !memcmp(q, &z, sizeof(*q));
}

/* Read-only 3-step interface readiness pre-gate (0-ioctl on disabled/DOWN):
 *   Step 1: NVRAM wl%d_radio == "0" -> 0 fopen, 0 SIOCETHTOOL, 0 SIOCDEVPRIVATE
 *   Step 2: NVRAM wl%d_bss_enabled == "0" (or <dev>_bss_enabled for VIFs) -> 0 fopen, 0 ioctl
 *   Step 3: sysfs IFF_UP (0x1) -> 0 SIOCETHTOOL/SIOCDEVPRIVATE when DOWN; then drvinfo check. */
static int bt10_mlo_iface_ready(int u, const char *dev) __attribute__((noinline, unused));
static int bt10_mlo_iface_ready(int u, const char *dev)
{
	char key[32], path[160], line[64];
	if (u < 0 || u >= BT10_MLO_MAX || !dev || !*dev || strlen(dev) >= 16)
		return 0;
	snprintf(key, sizeof(key), "wl%d_radio", u);
	const char *radio = nvram_get(key);
	if (radio && !strcmp(radio, "0"))
		return 0;
	if (strchr(dev, '.'))
		snprintf(key, sizeof(key), "%.15s_bss_enabled", dev);
	else
		snprintf(key, sizeof(key), "wl%d_bss_enabled", u);
	const char *bss = nvram_get(key);
	if (bss && !strcmp(bss, "0"))
		return 0;
	snprintf(path, sizeof(path), BH_SYS_NET "/%.15s/flags", dev);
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
	if (errno || !end || end == line || (flags & 0x1UL) == 0)
		return 0;
	return bt10_wl_drvinfo_ok(dev) != 0;
}

/* SCB_STATS carries only the address. No clear flag. */
static inline int bt10_mlo_get_rc(char *dev, struct ether_addr *peer, void *out, int len)
{
	struct { uint16 cmd, len; uint8 bytes[8]; } req = {0};
	req.cmd = peer ? WL_MLO_CMD_SCB_STATS : WL_MLO_CMD_INFO;
	req.len = peer ? 6 : 4;
	if (peer) memcpy(req.bytes, peer, 6);
	memset(out, 0, len);
	errno = 0;
	return wl_iovar_getbuf(dev, "mlo", &req, peer ? 12 : 8, out, len);
}

static inline int bt10_mlo_get(char *dev, struct ether_addr *peer, void *out, int len)
{
	return !bt10_mlo_get_rc(dev, peer, out, len);
}

static inline wl_mlo_info_v1_t *bt10_mlo_info_raw(char *dev, union bt10_mlo_buf *buf)
{
	wl_mlo_info_v1_t *m = (void *)buf->bytes;
	if (!dev || !*dev || !bt10_mlo_get(dev, NULL, m, sizeof(*buf)) ||
	    m->ver != WL_MLO_INFO_VER_1 || m->len > sizeof(*buf) ||
	    m->num_links > BT10_MLO_MAX ||
	    m->no_of_mlo_scb > WL_MAX_MLO_SCB ||
	    m->len < offsetof(wl_mlo_info_v1_t, msi) + m->no_of_mlo_scb * sizeof(*m->msi))
		return NULL;
	return m;
}

static inline wl_mlo_info_v1_t *bt10_mlo_info(char *dev, union bt10_mlo_buf *buf)
{
	wl_mlo_info_v1_t *m = bt10_mlo_info_raw(dev, buf);
	return (m && m->num_links) ? m : NULL;
}

/* A count is not a radio list. A two-member group need not be wl0+wl1. */
static inline unsigned bt10_mlo_units(const char *p, unsigned count)
{
	unsigned bits = 0;
	if (count < 2 || count > BT10_MLO_MAX) return 0;
	while (p && *p) {
		unsigned bit;
		p += strspn(p," ");
		if (!*p) break;
		if (strncmp(p,"wl",2) || p[2] < '0' || p[2] > '2' ||
		    (p[3] && p[3] != ' ')) return 0;
		bit = 1u << (p[2]-'0');
		if (bits & bit) return 0;
		bits |= bit;
		p += 3;
	}
	return (unsigned)__builtin_popcount(bits) == count ? bits : 0;
}

/* Some BSS-scoped INFO replies contain only the local MLI. Rebuild
 * the list only from independent local interfaces of that exact MLD.
 * No peer record is added here. Each MSI must still survive collection. */
static inline int bt10_mlo_expand(wl_mlo_info_v1_t *m, char **dev, unsigned units)
{
	static union bt10_mlo_buf buf;
	wl_mlo_link_info_v1_t extra[3];
	unsigned ids;
	int i, j, n = 1;
	if (!m || !dev || m->num_links != 1 || !m->enab || !m->mlo_active ||
	    !bt10_mac(&m->self_mld_addr) || (units & ~7u) || m->mli[0].wlc_unit >= 3 ||
	    !(units & (1u << m->mli[0].wlc_unit)) || m->mli[0].link_id >= 3)
		return 0;
	extra[0] = m->mli[0];
	ids = 1u << extra[0].link_id;
	for (i=0; i<3; i++) {
		wl_mlo_info_v1_t *b;
		wl_mlo_link_info_v1_t *l;
		if (!(units & (1u << i)) || i == extra[0].wlc_unit) continue;
		if (!bt10_mlo_iface_ready(i, dev[i])) return 0;
		b = bt10_mlo_info(dev[i],&buf);
		if (!b || b->num_links != 1 || !b->enab || !b->mlo_active ||
		    b->mld_unit != m->mld_unit || !bt10_eq(&b->self_mld_addr,&m->self_mld_addr))
			return 0;
		l = &b->mli[0];
		if (l->wlc_unit != i || l->link_id >= 3 || (ids & (1u << l->link_id)) ||
		    l->mode != extra[0].mode || !bt10_mac(&l->link_addr)) return 0;
		for (j=0; j<n; j++)
			if (bt10_eq(&l->link_addr,&extra[j].link_addr)) return 0;
		ids |= 1u << l->link_id;
		extra[n++] = *l;
	}
	if (n < 2 || ids != ((1u << n)-1)) return 0;
	for (i=0; i<m->no_of_mlo_scb; i++) {
		if (bt10_msi_row_zero(&m->msi[i]))
			continue;
		if (bt10_zero_ea(&m->msi[i].ea) && bt10_zero_ea(&m->msi[i].peer_mld_addr))
			return 0;
		if (m->msi[i].scb_link_id >= MAX_MLO_LINKS ||
		    !(ids & (1u << m->msi[i].scb_link_id))) return 0;
	}
	memcpy(m->mli,extra,n*sizeof(*extra));
	m->num_links = n;
	return 1;
}

static inline int bt10_mlo_sta(char *dev, struct ether_addr *ea, sta_info_t *sta)
{
	union { sta_info_t v; char data[2048]; } b = {0};
	sta_info_t *v = &b.v;
	if (!bt10_mac(ea) || wl_iovar_getbuf(dev, "sta_info", ea, 6, v, sizeof(b)) ||
	    v->ver != WL_STA_VER_8 || v->len < offsetof(sta_info_t, tx_pkts_fw_total) ||
	    v->len > sizeof(b)) return 0;
	if (!bt10_eq(&v->ea, ea) || !(v->flags & WL_STA_ASSOC)) return -1;
	*sta = *v;
	return 1;
}

static inline int bt10_sta_mld(const sta_info_t *v)
{
	return v->len >= offsetof(sta_info_t, peer_mld) + sizeof(v->peer_mld) &&
	       bt10_mac(&v->peer_mld);
}

static inline int bt10_mlo_sta_unassoc_ok_ex(const char *ifname, const struct ether_addr *ea,
					     int require_zero_mld)
{
	static union { sta_info_t v; char data[2048]; } b;
	char dev[16];
	struct ether_addr addr;
	int rc, saved_errno;
	if (!ifname || !*ifname || strlen(ifname) >= sizeof(dev) || !ea || !bt10_mac(ea))
		return 0;
	strcpy(dev, ifname);
	addr = *ea;
	memset(&b, 0, sizeof(b));
	errno = 0;
	rc = wl_iovar_getbuf(dev, "sta_info", &addr, 6, &b.v, sizeof(b));
	saved_errno = errno;
	if (rc == -EFAULT || rc == -ENOENT ||
	    (rc == -1 && (saved_errno == EFAULT || saved_errno == ENOENT)))
		return 1;
	if (rc == 0 && b.v.ver == WL_STA_VER_8 &&
	    b.v.len >= offsetof(sta_info_t, ea) + sizeof(b.v.ea) &&
	    b.v.len <= sizeof(b) &&
	    bt10_eq(&b.v.ea, &addr) &&
	    !(b.v.flags & WL_STA_ASSOC)) {
		if (require_zero_mld &&
		    (b.v.len < offsetof(sta_info_t, peer_mld) + sizeof(b.v.peer_mld) ||
		     !bt10_zero_ea(&b.v.peer_mld)))
			return 0;
		return 1;
	}
	return 0;
}

static inline int bt10_mlo_sta_unassoc_ok(const char *ifname, const struct ether_addr *ea)
{
	return bt10_mlo_sta_unassoc_ok_ex(ifname, ea, 0);
}

static inline int bt10_mlo_local_ex(wl_mlo_info_v1_t *m, wl_mlo_info_v1_t *aux,
				    wl_mlo_link_info_v1_t *local, int allow_chspec_drift)
{
	int i, n = 0;
	if (!m || !aux || !local ||
	    m->enab != 1 || m->mlo_active != 1 || !bt10_mac(&m->self_mld_addr) ||
	    aux->enab != 1 || aux->mlo_active != 1 || aux->mld_unit != m->mld_unit ||
	    !bt10_eq(&aux->self_mld_addr, &m->self_mld_addr)) return 0;
	for (i = 0; i < aux->num_links; i++) {
		wl_mlo_link_info_v1_t *x = &aux->mli[i];
		if (x->link_id != local->link_id) {
			if (x->wlc_unit == local->wlc_unit || bt10_eq(&x->link_addr,&local->link_addr))
				return 0;
			continue;
		}
		if (x->wlc_unit != local->wlc_unit || x->bsscfg_unit != local->bsscfg_unit ||
		    x->mode != local->mode ||
		    (!allow_chspec_drift && x->chspec != local->chspec) ||
		    !bt10_eq(&local->link_addr, &x->link_addr)) return 0;
		n++;
	}
	return n == 1;
}

static inline int bt10_mlo_local(wl_mlo_info_v1_t *m, wl_mlo_info_v1_t *aux,
				wl_mlo_link_info_v1_t *local)
{
	return bt10_mlo_local_ex(m, aux, local, 0);
}

/* An EA reported as the group address is only a candidate. Require live
 * STA confirmation on every link before using the canonical MLD. */
static inline int bt10_mlo_root(struct bt10_mlo_group *g, wl_mlo_info_v1_t *m,
			      char *primary, const struct ether_addr *reported,
			      const struct ether_addr *known, char **dev,
			      unsigned ready_units, int primary_ready)
{
	int i, j, k;
	for (i = 0; i < m->no_of_mlo_scb; i++) {
		wl_mlo_scb_info_v1_t *p = &m->msi[i];
		struct ether_addr candidate = p->peer_mld_addr;
		if (!bt10_mac(&p->ea) || !bt10_mac(&candidate)) continue;
		for (j=0; j<m->num_links; j++)
			if (m->mli[j].link_id == p->scb_link_id) break;
		if (j == m->num_links) continue;
		k = j;
		if (reported) {
			if (!bt10_eq(reported,&p->ea) && !bt10_eq(reported,&candidate))
				continue;
		} else {
			for (k=0; k<m->num_links; k++)
				if (bt10_eq(&known[m->mli[k].wlc_unit],&p->ea)) break;
			if (k == m->num_links) continue;
		}
		/* A driver may echo EA both as the link and group address. Only
		 * a matching, associated v8 STA can resolve that ambiguity.
		 * Probe primary first, then mli[k] and remaining ready mli[] links so
		 * non-unit-0 primary association links (scb_link_id 1 or 2) are symmetric. */
		if (bt10_eq(&p->ea,&candidate)) {
			sta_info_t v = {0};
			int ku = m->mli[k].wlc_unit;
			char *sta_dev = dev[ku];
			int ok = primary_ready ? bt10_mlo_sta(primary,&p->ea,&v) : 0;
			if (ok <= 0 && strcmp(sta_dev, primary) && (ready_units & (1u << ku)))
				ok = bt10_mlo_sta(sta_dev,&p->ea,&v);
			for (int t = 0; ok <= 0 && t < m->num_links; t++) {
				int tu = m->mli[t].wlc_unit;
				char *td = dev[tu];
				if (!strcmp(td, primary) || t == k || !(ready_units & (1u << tu))) continue;
				ok = bt10_mlo_sta(td,&p->ea,&v);
			}
			if (ok > 0 && bt10_sta_mld(&v) && (v.aid & 0x3fff) &&
			    !((v.aid ^ p->aid) & 0x3fff))
				candidate = v.peer_mld;
		}
		if (bt10_mac(&g->mld) && !bt10_eq(&g->mld,&candidate)) return 0;
		g->mld = candidate;
	}
	if (reported) {
		if (!bt10_mac(&g->mld)) g->mld = *reported;
		g->alias = !bt10_eq(reported,&g->mld);
	}
	return bt10_mac(&g->mld);
}

static inline int bt10_mlo_verify(char *dev, const struct ether_addr *mld,
				  const wl_mlo_scb_info_v1_t *p)
{
	sta_info_t v = {0};
	struct ether_addr ea = p->ea;
	return bt10_mac(&ea) && (p->aid & 0x3fff) &&
	       bt10_mlo_sta(dev, &ea, &v) > 0 &&
	       bt10_sta_mld(&v) && bt10_eq(&v.peer_mld, mld) &&
	       (v.aid & 0x3fff) && !((v.aid ^ p->aid) & 0x3fff);
}

/* Reject duplicate records, including duplicates with different AIDs.
 * Only consider an alias if the driver reports that link's own exact EA
 * and the independent STA record confirms the same canonical MLD.
 * On impl103, a radio's own BSS INFO may store the peer's primary
 * association link ID in scb_link_id rather than this radio's link_id. */
static inline void bt10_mlo_peer(struct bt10_mlo_group *g, int i, int id, char *dev,
				wl_mlo_info_v1_t *m, const struct ether_addr *known,
				int own_bss, const struct ether_addr *primary_ea,
				int u_ready)
{
	int j, tries = 0;
	for (j = 0; j < m->no_of_mlo_scb; j++) {
		wl_mlo_scb_info_v1_t *p = &m->msi[j];
		if (bt10_msi_row_zero(p)) continue;
		if (bt10_zero_ea(&p->ea) && bt10_zero_ea(&p->peer_mld_addr)) {
			g->reason = "msi_conflict";
			g->issue[i] = "msi_conflict";
			g->present[i] = 0;
			return;
		}
		int exact = bt10_eq(&p->peer_mld_addr, &g->mld);
		if (exact && (p->scb_link_id >= 8 || !(g->ids & (1u << p->scb_link_id)))) {
			g->reason = "msi_conflict";
			continue;
		}
		if (p->scb_link_id != id) continue;
		if (!own_bss && primary_ea && bt10_eq(&p->ea, primary_ea)) continue;
		if (!exact) {
			sta_info_t alias = {0};
			if (!u_ready || !bt10_eq(&p->ea,&p->peer_mld_addr) ||
			    (known && !bt10_eq(known,&p->ea))) continue;
			if (++tries > 8) { g->issue[i] = "msi_conflict"; return; }
			if (bt10_mlo_sta(dev,&p->ea,&alias) <= 0 || !bt10_sta_mld(&alias) ||
			    !bt10_eq(&alias.peer_mld,&g->mld)) continue;
			g->alias = 1;
		}
		if (g->present[i] || !bt10_mac(&p->ea) || (known && !bt10_eq(known,&p->ea))) {
			g->issue[i] = g->present[i] ? "duplicate" : "msi_conflict";
			g->present[i] = 0;
			return;
		}
		g->peer[i] = *p;
		g->present[i] = 1;
	}
	if (own_bss && u_ready && !g->present[i] && !g->issue[i]) {
		int found_j = -1;
		for (j = 0; j < m->no_of_mlo_scb; j++) {
			wl_mlo_scb_info_v1_t *p = &m->msi[j];
			if (bt10_msi_row_zero(p)) continue;
			int exact = bt10_eq(&p->peer_mld_addr, &g->mld);
			if (p->scb_link_id == id) continue;
			if (p->scb_link_id >= MAX_MLO_LINKS ||
			    !(g->ids & (1u << p->scb_link_id)) ||
			    !(p->assoc_linkid_bmp & (1u << p->scb_link_id)) ||
			    !(p->assoc_linkid_bmp & (1u << id)))
				continue;
			if (!exact) {
				if (!bt10_eq(&p->ea,&p->peer_mld_addr) ||
				    (known && !bt10_eq(known,&p->ea))) continue;
				if (++tries > 8) { g->issue[i] = "msi_conflict"; return; }
			}
			if (!bt10_mac(&p->ea)) {
				g->issue[i] = "msi_conflict";
				g->present[i] = 0;
				return;
			}
			if (known && !bt10_eq(known,&p->ea)) continue;
			if (!bt10_mlo_verify(dev, &g->mld, p)) {
				if (exact && known) g->issue[i] = "sta_conflict";
				continue;
			}
			if (!exact) g->alias = 1;
			if (g->present[i]) {
				g->issue[i] = bt10_eq(&g->peer[i].ea,&p->ea) ?
					"duplicate" : "msi_conflict";
				g->present[i] = 0;
				return;
			}
			g->peer[i] = *p;
			g->present[i] = 1;
			found_j = j;
		}
		if (g->present[i]) {
			for (j = 0; j < m->no_of_mlo_scb; j++) {
				wl_mlo_scb_info_v1_t *q = &m->msi[j];
				if (j == found_j) continue;
				if (bt10_msi_row_zero(q)) continue;
				if (bt10_eq(&q->peer_mld_addr,&g->mld) &&
				    !bt10_eq(&q->ea,&g->peer[i].ea)) {
					g->issue[i] = "msi_conflict";
					g->present[i] = 0;
					return;
				}
			}
		}
	}
	/* A second row can claim the same station for a different group,
	 * even though it did not pass the MLD filter above. Check the
	 * entire source table, including a BSS-scoped auxiliary reply. */
	if (g->present[i]) {
		int seen = 0;
		for (j=0; j<m->no_of_mlo_scb; j++) {
			wl_mlo_scb_info_v1_t *q = &m->msi[j];
			if (bt10_msi_row_zero(q)) continue;
			if (!bt10_eq(&q->ea,&g->peer[i].ea)) continue;
			if (bt10_eq(&q->peer_mld_addr,&g->peer[i].peer_mld_addr)) {
				if (++seen == 1) continue;
				g->issue[i] = "duplicate";
			} else g->issue[i] = "msi_conflict";
			g->present[i] = 0;
			break;
		}
	}
}

/* The wireless log enumerates authe_sta_list. Its entries alone do
 * not prove association, authorization, or membership. Only use it to
 * find a candidate if ASSOCLIST returned none. Never retry ambiguity
 * or partial data against a more permissive list. */
static inline int bt10_mlo_unique_sta(char *dev, struct bt10_mlo_group *g,
				      const struct ether_addr *known, sta_info_t *out,
				      const char **lookup)
{
	/* impl103 WLC_GET_ASSOCLIST requires >= 3076 bytes (512 MACs). */
	struct { uint32 count; struct ether_addr ea[512]; } *list;
	sta_info_t picked = {0};
	unsigned pass, i, found = 0;
	int ret = 0;
	*lookup = "no_list";
	list = calloc(1, sizeof(*list));
	if (!list) return -1;
	for (pass=0; pass<2; pass++) {
		memset(list,0,sizeof(*list));
		if (!pass) {
			list->count = 512;
			if (wl_ioctl(dev,WLC_GET_ASSOCLIST,list,(int)sizeof(*list))) continue;
		} else if (wl_iovar_getbuf(dev,"authe_sta_list",NULL,0,list,(int)sizeof(*list)))
			continue;
		/* Keep the same bounded work limit for both lists. A full
		 * buffer or unknown count flags might conceal duplicates. */
		*lookup = "incomplete";
		if (list->count >= 16) { ret = -1; goto done; }
		for (i=0; i<list->count; i++) {
			sta_info_t v = {0};
			if (bt10_mlo_sta(dev,&list->ea[i],&v) <= 0 ||
			    v.len < offsetof(sta_info_t,peer_mld) + sizeof(v.peer_mld))
				{ ret = -1; goto done; }
			if (!bt10_eq(&v.peer_mld,&g->mld)) continue;
			if (found++ || !(v.aid & 0x3fff) || (known && !bt10_eq(&v.ea,known))) {
				*lookup = "ambiguous";
				ret = -1;
				goto done;
			}
			picked = v;
		}
		if (found) {
			*out = picked;
			*lookup = pass ? "auth" : "assoc";
			ret = 1;
			goto done;
		}
		*lookup = "no_match";
	}
done:
	free(list);
	return ret;
}

static inline int bt10_mlo_self(wl_mlo_info_v1_t *m, const struct ether_addr *ea)
{
	int i;
	if (bt10_eq(&m->self_mld_addr,ea)) return 1;
	for (i=0; i<m->num_links; i++)
		if (bt10_eq(&m->mli[i].link_addr,ea)) return 1;
	return 0;
}

/* An exact MLD on the first GET is the common path. Otherwise exhaust
 * the bounded, de-duplicated candidates, even on successful transport.
 * An all-zero identity provides no statistics. A foreign or local address
 * is contradictory evidence, even if a subsequent response is correct. */
static inline const char *bt10_mlo_scb(struct bt10_mlo_group *g, wl_mlo_info_v1_t *m,
				      char *primary, char **dev,
				      unsigned ready_units, int primary_ready)
{
	static const struct ether_addr zero;
	static unsigned unsup_units;
	static int aux_ea_fault;
	static char unsup_primary[16];
	union { wl_scb_mlo_stats_v2_t v; char data[1536]; } b;
	const char *bad = NULL;
	int i, j, k = 0, accepted = 0, mismatch = 0;
	if (strcmp(unsup_primary, primary)) {
		snprintf(unsup_primary, sizeof(unsup_primary), "%s", primary);
		unsup_units = 0;
		aux_ea_fault = 0;
	}
	for (i=-1; i<m->num_links; i++) {
		char *own = i < 0 ? primary : dev[m->mli[i].wlc_unit];
		struct ether_addr *target = i < 0 ? &g->mld : &g->sta[i].ea;
		if (i >= 0 && (!g->verified[i] || g->issue[i] ||
		    !(ready_units & (1u << m->mli[i].wlc_unit)) ||
		    bt10_eq(target,&g->mld) || bt10_mlo_self(m,target))) continue;
		/* MLD on every ready BSS, then each verified EA on its home BSS
		 * and on the primary interface that may own the aggregate. */
		for (j=-1; j<(i < 0 ? m->num_links : 1); j++) {
			int aux_unit = j < 0 ? -1 : i < 0 ? m->mli[j].wlc_unit : m->mli[i].wlc_unit;
			char *iface = j < 0 ? primary : i < 0 ? dev[aux_unit] : own;
			int is_aux_ea_on_primary = i >= 0 && j < 0 && strcmp(own, primary);
			int exact, rc;
			if (j < 0 && !primary_ready) continue;
			if (j >= 0 && !strcmp(iface,primary)) continue;
			if (aux_unit >= 0 && aux_unit < BT10_MLO_MAX &&
			    (!(ready_units & (1u << aux_unit)) ||
			     (unsup_units & (1u << aux_unit)))) continue;
			if (is_aux_ea_on_primary && aux_ea_fault && g->scb_zero && !accepted)
				continue;
			g->scb_tries++;
			rc = bt10_mlo_get_rc(iface,target,&b,sizeof(b));
			if (rc) {
				if (aux_unit >= 0 && aux_unit < BT10_MLO_MAX &&
				    (rc == -EOPNOTSUPP || errno == EOPNOTSUPP)) {
					unsup_units |= 1u << aux_unit;
					continue;
				}
				if (is_aux_ea_on_primary && (rc == -EFAULT || errno == EFAULT)) {
					aux_ea_fault = 1;
					continue;
				}
				g->scb_io++;
				continue;
			}
			if (b.v.ver != WL_SCB_MLO_STATS_VER_2 ||
			    b.v.len < sizeof(b.v) || b.v.len > sizeof(b)) {
				g->scb_bad++;
				bad = b.v.ver != WL_SCB_MLO_STATS_VER_2 ? "scb_version" : "scb_length";
				continue;
			}
			if (bt10_eq(&b.v.mld_addr,&zero)) { g->scb_zero++; continue; }
			if (bt10_mlo_self(m,&b.v.mld_addr)) { g->scb_local++; continue; }
			exact = bt10_eq(&b.v.mld_addr,&g->mld);
			if (!exact) {
				for (k=0; k<m->num_links; k++)
					if (g->verified[k] && !g->issue[k] &&
					    (g->sta[k].flags & WL_STA_AUTHO) &&
					    bt10_eq(&b.v.mld_addr,&g->sta[k].ea)) break;
				if (k == m->num_links) { g->scb_foreign++; continue; }
				g->scb_alias++;
				g->alias = 1;
			} else g->scb_exact++;
			if (accepted && g->stats.active_link_bmp != b.v.active_link_bmp)
				mismatch = 1;
			if (!accepted || (exact && g->scb_exact == 1)) {
				g->stats = b.v;
				/* Keep deltas within the same request EA, BSS and
				 * response identity. Zero is reserved for STA counters. */
				g->scb_source = 1 + 16*(i+1) + 4*(j+1) + (exact ? 0 : k+1);
			}
			accepted = 1;
			if (exact && g->scb_tries == 1) return NULL;
		}
	}
	if (g->scb_foreign || g->scb_local) return "scb_peer";
	if (mismatch) return "bitmap";
	if (accepted) return NULL;
	return bad ? bad : g->scb_zero ? "scb_zero" : "no_scb";
}

/* Retain the bounded MSI rows, not the driver's reusable output buffer.
 * A BSS can repeat records for other links. A conflicting copy must not
 * be hidden by selecting just the row for the interface being queried. */
struct bt10_mlo_rows {
	unsigned count;
	wl_mlo_scb_info_v1_t rows[WL_MAX_MLO_SCB];
};

static inline int bt10_mlo_consistent(const struct bt10_mlo_group *g,
				      const wl_mlo_info_v1_t *m, const struct bt10_mlo_rows *aux)
{
	unsigned seen = 0;
	for (unsigned j=0; j<aux->count; j++) {
		const wl_mlo_scb_info_v1_t *q = &aux->rows[j];
		if (bt10_msi_row_zero(q)) continue;
		int group = bt10_eq(&q->peer_mld_addr,&g->mld);
		int i;
		for (i=0; i<m->num_links; i++)
			if ((g->present[i] || g->verified[i]) && bt10_eq(&q->ea,&g->peer[i].ea)) break;
		if (i == m->num_links) {
			if (group || bt10_eq(&q->ea,&g->mld) ||
			    !bt10_mac(&q->peer_mld_addr) || !bt10_mac(&q->ea)) return 0;
			continue; /* Unrelated station on the same AP. */
		}
		const wl_mlo_scb_info_v1_t *p = &g->peer[i];
		if (!g->present[i] || (seen & (1u<<i)) ||
		    (!group && !bt10_eq(&q->peer_mld_addr,&p->peer_mld_addr)) ||
		    q->scb_link_id != p->scb_link_id || q->aid != p->aid ||
		    q->assoc_linkid_bmp != p->assoc_linkid_bmp ||
		    q->active_link_map != p->active_link_map ||
		    memcmp(q->ttlm,p->ttlm,sizeof(q->ttlm))) return 0;
		seen |= 1u << i;
	}
	return 1;
}

/* Strict Fail-Closed exemption predicate for a single benign pre-allocated or
 * teardown-inactive unassociated standby STA SCB on impl103:
 *   Branch A (prealloc_mld_scb, 1A/1E): peer_mld == g->mld, non-colliding EA
 *   Branch B (zero_init_scb / teardown_inactive, 1B / wsec_key stub): all 8
 *     MLD metadata fields strictly zero + legal 14-bit STA AID (0..2007, high
 *     2 bits zero); allows q->ea == g->mld or member BSSID.
 * Never exempts AP mode, non-matching self_mld/MLI, multi-row tables,
 * aid14/link_id/assoc mismatches, or any associated/unverified sta_info. */
static inline int bt10_mlo_nonmember_sta_row_benign(
	const struct bt10_mlo_group *g,
	wl_mlo_info_v1_t *m,
	wl_mlo_info_v1_t *aux,
	wl_mlo_link_info_v1_t *l,
	int anchor,
	unsigned assoc_mask,
	const struct ether_addr *known,
	char **dev,
	const wl_mlo_scb_info_v1_t *q)
{
	unsigned s_star, nl;
	int branch_a = 0, branch_b, member_ea_hit = 0, k;
	/* P1: strictly non-member STA radio with valid associated anchor */
	if (!g || !m || !aux || !l || !dev || !q ||
	    anchor < 0 || anchor >= BT10_MLO_MAX ||
	    g->issue[anchor] || !g->present[anchor])
		return 0;
	if (l->mode != WL_MLO_LINK_MODE_STA || l->bsscfg_unit != 0 ||
	    l->wlc_unit >= BT10_MLO_MAX || l->link_id >= 8)
		return 0;
	if (!assoc_mask || (assoc_mask & (1u << l->link_id)))
		return 0;
	if (known && !bt10_zero_ea(&known[l->wlc_unit]))
		return 0;
	s_star = g->peer[anchor].scb_link_id;
	if (s_star >= MAX_MLO_LINKS || !(assoc_mask & (1u << s_star)))
		return 0;
	/* P2: hard-locked local MLD identity (chspec drift allowed only here) */
	if (!bt10_mlo_local_ex(m, aux, l, 1))
		return 0;
	/* P3-common: legal unicast EA distinct from local self/link addresses */
	if (!bt10_mac(&q->ea) || bt10_mlo_self(m, &q->ea) || bt10_mlo_self(aux, &q->ea))
		return 0;
	/* Branch B (zero_init_scb / teardown_inactive): all 8 MLD metadata fields
	 * zero + legal IEEE 802.11 14-bit STA AID (0..2007, high 2 bits zero). */
	branch_b = bt10_zero_ea(&q->peer_mld_addr) &&
		q->scb_link_id == 0 && q->assoc_linkid_bmp == 0 &&
		q->active_link_map == 0 && q->mode == 0 &&
		q->eml_bitmap == 0 && q->tid_map == 0 &&
		q->ttlm[0] == 0 && q->ttlm[1] == 0 &&
		(q->aid & 0xc000u) == 0 && (q->aid & 0x3fffu) <= 2007u;
	/* Branch A (prealloc_mld_scb, 1A / 1E): retains strict EA non-collision */
	if (!branch_b) {
		member_ea_hit = bt10_eq(&q->ea, &g->mld);
		nl = m->num_links <= BT10_MLO_MAX ? m->num_links : BT10_MLO_MAX;
		for (k = 0; !member_ea_hit && k < (int)nl; k++) {
			unsigned ku = m->mli[k].wlc_unit;
			if ((g->present[k] || g->verified[k]) && bt10_mac(&g->peer[k].ea) &&
			    bt10_eq(&q->ea, &g->peer[k].ea))
				member_ea_hit = 1;
			else if (known && ku < BT10_MLO_MAX && bt10_mac(&known[ku]) &&
				 bt10_eq(&q->ea, &known[ku]))
				member_ea_hit = 1;
		}
		if (member_ea_hit)
			return 0;
		branch_a = bt10_eq(&q->peer_mld_addr, &g->mld) &&
			(q->assoc_linkid_bmp == 0 || q->assoc_linkid_bmp == assoc_mask) &&
			!(q->assoc_linkid_bmp & (1u << l->link_id)) &&
			(q->active_link_map == 0 || q->active_link_map == g->peer[anchor].active_link_map) &&
			!(q->active_link_map & (1u << l->link_id)) &&
			(q->scb_link_id == s_star || (q->assoc_linkid_bmp == 0 && q->scb_link_id == 0)) &&
			(((q->aid & 0x3fff) == 0) || (((q->aid ^ g->peer[anchor].aid) & 0x3fff) == 0));
	}
	if (!branch_a && !branch_b)
		return 0;
	/* P6: independent read-only sta_info check ONLY after P1..P5 pass */
	return bt10_mlo_sta_unassoc_ok_ex(dev[l->wlc_unit], &q->ea, branch_b ? 1 : 0);
}

/* Exactly one anchor is supplied: a reported MLD/EA or known EAs by unit.
 * Individual frames may be observed even when the group fails validation.
 * No caller may act on a partial result when the return value is zero.
 * min_links=1 allows single-link MLO topology discovery (bt10-bhd);
 * min_links=2 is retained by bt10_mlo_collect() for multi-link steering. */
static inline int bt10_mlo_collect_ex(struct bt10_mlo_group *g, wl_mlo_info_v1_t *m,
				     char *primary, char **dev, const struct ether_addr *reported,
				     const struct ether_addr *known, unsigned min_links)
{
	static union bt10_mlo_buf buf;
	int i, j, mandatory, verified = 1;
	unsigned local_a = 0, local_b = 0;
	unsigned active = 0, members, member_units = 0, nmember = 0;
	unsigned primary_reported_map = 0, ready_units = 0;
	int anchor = -1, missing = 0, replies = 0;
	static struct bt10_mlo_rows tables[BT10_MLO_MAX];
	memset(g,0,sizeof(*g));
	g->reason = "topology";
	g->scb = "no_scb";
	if (!m || !primary || !*primary || !dev || !m->num_links || m->num_links > 3 ||
	    min_links < 1 || min_links > BT10_MLO_MAX || (!!reported == !!known))
		return 0;
	for (i = 0; i < m->num_links; i++) {
		wl_mlo_link_info_v1_t *l = &m->mli[i];
		if (l->wlc_unit >= 3 || (!dev[l->wlc_unit] || !*dev[l->wlc_unit]) || l->link_id >= 8 ||
		    (g->units & (1u<<l->wlc_unit)) || (g->ids & (1u<<l->link_id)) ||
		    !bt10_mac(&l->link_addr)) return 0;
		for (j=0; j<i; j++)
			if (bt10_eq(&m->mli[j].link_addr,&l->link_addr)) return 0;
		g->units |= 1u << l->wlc_unit;
		g->ids |= 1u << l->link_id;
		if (bt10_mlo_iface_ready(l->wlc_unit, dev[l->wlc_unit]))
			ready_units |= 1u << l->wlc_unit;
	}
	int primary_idx = -1, primary_ready = 0, order[BT10_MLO_MAX];
	unsigned norder = 0;
	const struct ether_addr *primary_shared_ea = NULL;
	for (i=0; i<m->num_links; i++)
		if (!strcmp(primary, dev[m->mli[i].wlc_unit])) primary_idx = i;
	if (primary_idx >= 0) {
		primary_ready = (ready_units & (1u << m->mli[primary_idx].wlc_unit)) != 0;
	} else if (!strncmp(primary, "wl", 2) && primary[2] >= '0' && primary[2] <= '2') {
		primary_ready = bt10_mlo_iface_ready(primary[2] - '0', primary);
	} else {
		primary_ready = 1;
	}
	if (!bt10_mlo_root(g,m,primary,reported,known,dev,ready_units,primary_ready)) { g->reason = "msi_conflict"; return 0; }
	if (bt10_mlo_self(m,&g->mld)) { g->reason = "msi_conflict"; return 0; }
	g->reason = NULL;
	if (primary_idx >= 0) {
		order[norder++] = primary_idx;
	} else {
		unsigned nl = m->num_links <= BT10_MLO_MAX ? m->num_links : BT10_MLO_MAX;
		for (i = 0; i < (int)nl; i++)
			if (norder < BT10_MLO_MAX)
				order[norder++] = i;
	}
	for (unsigned step=0; step<norder; step++) {
		i = order[step];
		wl_mlo_link_info_v1_t *l = &m->mli[i];
		int u = l->wlc_unit, id = l->link_id, rc;
		int is_primary = !strcmp(primary,dev[u]);
		int u_ready = (ready_units & (1u << u)) != 0;
		wl_mlo_info_v1_t *aux = NULL;
		const struct ether_addr *ea = known ? &known[u] : NULL;
		wl_mlo_scb_info_v1_t *p = &g->peer[i];
		sta_info_t *v = &g->sta[i];
		bt10_mlo_peer(g,i,id,dev[u],m,ea,is_primary,primary_shared_ea,u_ready);
		if (is_primary && g->present[i]) {
			if (p->scb_link_id != id) primary_shared_ea = &p->ea;
			if (!g->secondary[i]) {
				unsigned rm = p->assoc_linkid_bmp;
				if ((unsigned)__builtin_popcount(rm) >= min_links &&
				    !(rm & ~g->ids) && (rm & (1u << id)))
					primary_reported_map = rm;
			}
		}
		if (step == 0 && primary_idx >= 0) {
			/* Two-pass ordering: resolve all associated member links from
			 * primary_reported_map before inspecting any non-member radio,
			 * so every member's peer[k].ea is populated before aux->msi[]
			 * conflict checks run (even when known == NULL). */
			for (int k=0; k<m->num_links; k++)
				if (k != primary_idx && (primary_reported_map & (1u << m->mli[k].link_id)) &&
				    (unsigned)norder < BT10_MLO_MAX)
					order[norder++] = k;
			for (int k=0; k<m->num_links; k++)
				if (k != primary_idx && !(primary_reported_map & (1u << m->mli[k].link_id)) &&
				    (unsigned)norder < BT10_MLO_MAX)
					order[norder++] = k;
		}
		if (!g->present[i] && !g->issue[i] && !is_primary) {
			int non_member = primary_reported_map &&
				!(primary_reported_map & (1u << id)) &&
				(!ea || bt10_zero_ea(ea));
			if (!u_ready) {
				/* Disabled/DOWN interface: strict 0 SIOCDEVPRIVATE.
				 * Non-member safely skips as msi_missing; declared member fails closed. */
				g->issue[i] = "msi_missing";
			} else if (non_member && l->mode == WL_MLO_LINK_MODE_STA) {
				aux = bt10_mlo_info_raw(dev[u],&buf);
				if (aux) {
					if (aux->mlo_active == 0) {
						/* Form 1F-inactive-empty ONLY allows num_links==0 && no_of_mlo_scb==0 */
						if (aux->num_links == 0 && aux->no_of_mlo_scb == 0)
							g->issue[i] = "bss_mismatch";
						else
							g->issue[i] = "msi_conflict";
					} else if (aux->num_links == 0) {
						g->issue[i] = "msi_conflict";
					} else {
						unsigned nonzero = 0;
						const wl_mlo_scb_info_v1_t *sole = NULL;
						for (j=0; j<aux->no_of_mlo_scb; j++) {
							wl_mlo_scb_info_v1_t *q = &aux->msi[j];
							if (bt10_msi_row_zero(q))
								continue;
							nonzero++;
							sole = q;
						}
						if (!nonzero) {
							if (!bt10_mlo_local_ex(m,aux,l,1))
								g->issue[i] = "bss_mismatch";
						} else {
							int global_echo = 0;
							unsigned nexp = (unsigned)__builtin_popcount(primary_reported_map);
							if (aux->num_links > 0 && bt10_mlo_local(m,aux,l) &&
							    nexp >= 2 && nonzero == nexp) {
								global_echo = 1;
								for (int k=0; k<m->num_links; k++) {
									if (!(primary_reported_map & (1u << m->mli[k].link_id)))
										continue;
									if (!g->present[k] || g->secondary[k] ||
									    g->issue[k] || !g->verified[k] ||
									    !bt10_mac(&g->peer[k].ea)) {
										global_echo = 0;
										break;
									}
								}
								if (global_echo) {
									unsigned matched_mask = 0;
									for (j=0; j<aux->no_of_mlo_scb; j++) {
										const wl_mlo_scb_info_v1_t *q = &aux->msi[j];
										if (bt10_msi_row_zero(q))
											continue;
										if (!bt10_eq(&q->peer_mld_addr, &g->mld)) {
											global_echo = 0;
											break;
										}
										int mk = -1;
										for (int k=0; k<m->num_links; k++) {
											unsigned bit = 1u << m->mli[k].link_id;
											if (!(primary_reported_map & bit))
												continue;
											if (bt10_eq(&q->ea, &g->peer[k].ea)) {
												mk = k;
												break;
											}
										}
										if (mk < 0) {
											global_echo = 0;
											break;
										}
										unsigned mbit = 1u << m->mli[mk].link_id;
										if (matched_mask & mbit) {
											global_echo = 0;
											break;
										}
										matched_mask |= mbit;
									}
									if (matched_mask != primary_reported_map)
										global_echo = 0;
								}
							}
							if (global_echo) {
								struct bt10_mlo_rows *t = &tables[replies++];
								t->count = aux->no_of_mlo_scb;
								memcpy(t->rows,aux->msi,t->count * sizeof(*t->rows));
								bt10_mlo_peer(g,i,id,dev[u],aux,ea,1,NULL,u_ready);
								g->secondary[i] = g->present[i];
							} else if (nonzero == 1 && aux->num_links > 0 &&
								   bt10_mlo_nonmember_sta_row_benign(
									g,m,aux,l,anchor,primary_reported_map,
									known,dev,sole)) {
								/* Benign pre-allocated standby STA SCB (1A/1E/1B):
								 * verified unassociated via sta_info; keep excluded. */
							} else {
								g->issue[i] = "msi_conflict";
							}
						}
					}
				}
			} else {
				aux = bt10_mlo_info(dev[u],&buf);
				if (aux && !bt10_mlo_local(m,aux,l)) {
					/* For a non-member auxiliary AP radio where bss_mismatch would
					 * otherwise be non-fatal, reject any row referencing g->mld,
					 * primary_shared_ea, or any resolved/known member EA, or any
					 * malformed dirty zero-MAC row. */
					int stray = 0;
					if (non_member) {
						for (j=0; j<aux->no_of_mlo_scb; j++) {
							wl_mlo_scb_info_v1_t *q = &aux->msi[j];
							if (bt10_msi_row_zero(q))
								continue;
							if ((bt10_zero_ea(&q->ea) && bt10_zero_ea(&q->peer_mld_addr)) ||
							    (l->mode == WL_MLO_LINK_MODE_STA &&
							     (!bt10_zero(&q->peer_mld_addr) || !bt10_zero(&q->ea))) ||
							    bt10_eq(&q->peer_mld_addr,&g->mld) ||
							    bt10_eq(&q->ea,&g->mld) ||
							    (primary_shared_ea && bt10_mac(primary_shared_ea) &&
							     (bt10_eq(&q->ea,primary_shared_ea) ||
							      bt10_eq(&q->peer_mld_addr,primary_shared_ea)))) {
								stray = 1;
								break;
							}
							for (int k=0; k<m->num_links; k++) {
								if (((g->present[k] || g->verified[k]) &&
								     bt10_mac(&g->peer[k].ea) &&
								     (bt10_eq(&q->ea,&g->peer[k].ea) ||
								      bt10_eq(&q->peer_mld_addr,&g->peer[k].ea))) ||
								    (known && bt10_mac(&known[m->mli[k].wlc_unit]) &&
								     (bt10_eq(&q->ea,&known[m->mli[k].wlc_unit]) ||
								      bt10_eq(&q->peer_mld_addr,&known[m->mli[k].wlc_unit])))) {
									stray = 1;
									break;
								}
							}
							if (stray) break;
						}
					}
					g->issue[i] = stray ? "msi_conflict" : "bss_mismatch";
				} else if (aux) {
					struct bt10_mlo_rows *t = &tables[replies++];
					t->count = aux->no_of_mlo_scb; /* bounded by bt10_mlo_info */
					memcpy(t->rows,aux->msi,t->count * sizeof(*t->rows));
					bt10_mlo_peer(g,i,id,dev[u],aux,ea,1,NULL,u_ready);
					g->secondary[i] = g->present[i];
				}
			}
		}
		if (!g->present[i]) {
			int non_member_bss_mismatch = g->issue[i] &&
				!strcmp(g->issue[i],"bss_mismatch") &&
				primary_reported_map && !(primary_reported_map & (1u << id)) &&
				(!ea || !bt10_mac(ea));
			rc = u_ready && (!g->issue[i] || non_member_bss_mismatch) &&
			     l->mode == WL_MLO_LINK_MODE_AP &&
			     !l->bsscfg_unit && !is_primary ?
			     bt10_mlo_unique_sta(dev[u],g,ea,v,&g->lookup[i]) : 0;
			if (rc > 0) {
				/* Never substitute a peer row or TID. Only EA and AID
				 * are supplied by STA, with group validation below. */
				if (non_member_bss_mismatch) {
					g->issue[i] = "bitmap";
					continue;
				}
				for (j=0; j<m->no_of_mlo_scb; j++)
					if (bt10_eq(&m->msi[j].ea,&v->ea)) g->issue[i]="msi_conflict";
				for (j=0; aux && j<aux->no_of_mlo_scb; j++)
					if (bt10_eq(&aux->msi[j].ea,&v->ea)) g->issue[i]="msi_conflict";
				if (bt10_mlo_self(m,&v->ea)) g->issue[i]="sta_conflict";
				if (!g->issue[i]) {
					p->ea = v->ea;
					p->aid = v->aid & 0x3fff;
					g->verified[i] = 1;
					continue;
				}
			}
			if (non_member_bss_mismatch &&
			    (rc < 0 || (l->mode == WL_MLO_LINK_MODE_AP &&
			                (!g->lookup[i] || !strcmp(g->lookup[i],"no_list")))))
				g->issue[i] = "sta_ambiguous";
			if (!g->issue[i]) g->issue[i] = rc < 0 ? "sta_ambiguous" : "msi_missing";
			continue;
		}
		if (is_primary && !g->secondary[i]) anchor = i;
		/* A different group advertising this exact station on the
		 * primary is a conflict, not a reason to trust the auxiliary. */
		for (j=0; j<m->no_of_mlo_scb; j++) {
			wl_mlo_scb_info_v1_t *q=&m->msi[j];
			if (bt10_eq(&q->ea,&p->ea) &&
			    (q->scb_link_id != p->scb_link_id || q->aid != p->aid ||
			     !bt10_eq(&q->peer_mld_addr,&p->peer_mld_addr)))
				g->issue[i]="msi_conflict";
		}
		for (j=0; j<m->num_links; j++)
			if (j != i && g->present[j] && bt10_eq(&p->ea,&g->peer[j].ea))
				g->issue[i]="duplicate";
		if (!u_ready) {
			g->issue[i] = "sta_conflict";
			memset(v, 0, sizeof(*v));
			g->verified[i] = 0;
			continue;
		}
		rc = bt10_mlo_sta(dev[u],&p->ea,v);
		if (bt10_mlo_self(m,&p->ea) || !(p->aid & 0x3fff) || rc < 0 ||
		    (v->aid && ((v->aid ^ p->aid) & 0x3fff)) ||
		    (bt10_sta_mld(v) && !bt10_eq(&v->peer_mld,&g->mld))) {
			g->issue[i] = "sta_conflict";
			memset(v,0,sizeof(*v));
		}
		g->verified[i] = bt10_sta_mld(v) && (v->aid & 0x3fff);
	}
	/* A peer may negotiate two of the three radios. Use an explicit
	 * multi-link association on the primary, never the active map, a
	 * station count or an intersection of incomplete snapshots. Keep
	 * per-link MSI conventions on their original validation path. */
	members = g->ids;
	if (anchor >= 0) {
		unsigned reported_map = g->peer[anchor].assoc_linkid_bmp;
		unsigned rbits = (unsigned)__builtin_popcount(reported_map);
		int other_present = 0;
		for (i=0; i<m->num_links; i++)
			if (i != anchor && (g->present[i] || g->verified[i]))
				other_present = 1;
		g->reported_assoc = reported_map;
		if (rbits >= min_links &&
		    (rbits >= 2 || !other_present) &&
		    !(reported_map & ~g->ids) &&
		    (reported_map & (1u << m->mli[anchor].link_id)))
			members = reported_map;
	}
	g->scb = bt10_mlo_scb(g,m,primary,dev,ready_units,primary_ready);
	if (g->scb && strcmp(g->scb,"no_scb") && strcmp(g->scb,"scb_zero")) g->reason = g->scb;
	for (i=0; i<m->num_links; i++) {
		if (!g->verified[i]) continue;
		for (j=0; j<m->num_links; j++)
			if (i != j && bt10_eq(&g->peer[i].ea,&g->peer[j].ea))
				g->reason = g->issue[i] = "duplicate";
	}
	if (!g->reason)
		for (i=0; i<m->num_links; i++)
			if (g->issue[i] && !strcmp(g->issue[i],"duplicate")) g->reason="duplicate";
	if (g->reason) return 0;
	for (i=0; i<replies; i++)
		if (!bt10_mlo_consistent(g,m,&tables[i])) {
			g->reason = "msi_conflict";
			return 0;
		}
	for (i=0; i<m->num_links; i++) {
		if (!(members & (1u << m->mli[i].link_id))) {
			/* Absent membership is different from a missing member.
			 * A positive row outside the advertised set is a conflict.
			 * An unassociated non-member interface (e.g. standby wl2 in
			 * 2-link MLO) with no stray peer_mld rows may report a
			 * non-matching local INFO without blocking the group. */
			if (g->present[i] || g->verified[i]) { g->reason = "bitmap"; return 0; }
			if (g->issue[i] && strcmp(g->issue[i],"msi_missing") &&
			    !(!strcmp(g->issue[i],"bss_mismatch") &&
			      primary_reported_map && primary_reported_map == members &&
			      !(primary_reported_map & (1u << m->mli[i].link_id)) &&
			      (!known || !bt10_mac(&known[m->mli[i].wlc_unit])))) {
				g->reason = g->issue[i]; return 0;
			}
			continue;
		}
		if (g->issue[i]) { g->reason = g->issue[i]; return 0; }
		nmember++;
		member_units |= 1u << m->mli[i].wlc_unit;
		if (!g->verified[i]) verified = 0;
		if (!g->present[i]) missing++;
	}
	if (!m->enab || !m->mlo_active || !bt10_mac(&m->self_mld_addr) ||
	    m->num_links < (min_links < 2 ? 2 : min_links) || nmember < min_links) {
		g->reason = "topology";
		return 0;
	}
	/* Require either per-link scb_link_id or one group-consistent primary
	 * association scb_link_id across all present members (impl103). */
	{
		int per_link = 1, shared = -1, shared_ok = 1, first_aid = -1;
		for (i=0; i<m->num_links; i++) {
			if (!(members & (1u << m->mli[i].link_id)) || !g->present[i]) continue;
			unsigned sid = g->peer[i].scb_link_id;
			if (sid != m->mli[i].link_id) per_link = 0;
			if (shared < 0) shared = (int)sid;
			else if ((int)sid != shared) shared_ok = 0;
			if (first_aid < 0) first_aid = g->peer[i].aid & 0x3fff;
			else if ((g->peer[i].aid & 0x3fff) != first_aid) shared_ok = 0;
		}
		if (!per_link) {
			if (!shared_ok || shared < 0 || shared >= MAX_MLO_LINKS ||
			    !(members & (1u << shared))) {
				g->reason = "msi_conflict";
				return 0;
			}
		}
	}
	active = g->scb ? members : (unsigned)g->stats.active_link_bmp;
	if (!active || (active & ~members)) { g->reason="bitmap"; return 0; }
	mandatory = members != g->ids || g->alias || g->scb != NULL || missing;
	for (i=0; i<m->num_links; i++)
		if ((members & (1u << m->mli[i].link_id)) && g->present[i] &&
		    g->peer[i].scb_link_id != m->mli[i].link_id) mandatory = 1;
	if (missing) {
		/* Only direct, complete evidence from the primary MSI can
		 * supply group activity. Per-link raw maps remain absent. */
		if (anchor < 0 || !verified || active != members ||
		    g->peer[anchor].assoc_linkid_bmp != members ||
		    g->peer[anchor].active_link_map != members) {
			g->reason = "msi_missing";
			return 0;
		}
	}
	if (missing || members != g->ids) {
		if (!verified) { g->reason = "sta_unverified"; return 0; }
		for (i=0; i<m->num_links; i++) {
			if (!(members & (1u << m->mli[i].link_id))) continue;
			if ((missing || m->mli[i].mode == WL_MLO_LINK_MODE_AP) &&
			    !(g->sta[i].flags & WL_STA_AUTHO)) {
				g->reason = "sta_unauthorized";
				return 0;
			}
			if ((g->sta[i].aid ^ g->sta[anchor].aid) & 0x3fff) {
				g->reason = "sta_conflict";
				return 0;
			}
		}
	}
	for (i=0; i<m->num_links; i++) {
		unsigned own = 1u << m->mli[i].link_id;
		wl_mlo_scb_info_v1_t *p = &g->peer[i];
		if (!(members & own)) continue;
		if (!g->present[i]) {
			g->active_units |= 1u << m->mli[i].wlc_unit;
			continue;
		}
		if (g->secondary[i]) mandatory = 1;
		/* Allow a local-only field only when every radio independently
		 * proves association, and no group SCB contradicts it. */
		if (p->assoc_linkid_bmp != members || p->active_link_map != active) {
			if (active != members ||
			    (p->assoc_linkid_bmp != own && p->assoc_linkid_bmp != members) ||
			    (p->active_link_map != own && p->active_link_map != members)) {
				g->reason = "bitmap";
				return 0;
			}
			local_a += p->assoc_linkid_bmp == own;
			local_b += p->active_link_map == own;
			g->local = mandatory = 1;
		}
		if (active & own) g->active_units |= 1u << m->mli[i].wlc_unit;
	}
	/* Without group corroboration do not combine two conflicting
	 * reporting conventions for the same field. */
	if (g->scb && ((local_a && local_a != nmember) ||
		       (local_b && local_b != nmember))) {
		g->reason = "bitmap";
		return 0;
	}
	if (mandatory && !verified) { g->reason = "sta_unverified"; return 0; }
	for (i=0; i<m->num_links; i++)
		g->inferred[i] = (members & (1u << m->mli[i].link_id)) && !g->present[i];
	g->assoc_units = member_units;
	g->assoc = members;
	g->active = active;
	return 1;
}

static inline int bt10_mlo_collect(struct bt10_mlo_group *g, wl_mlo_info_v1_t *m,
				  char *primary, char **dev, const struct ether_addr *reported,
				  const struct ether_addr *known)
{
	return bt10_mlo_collect_ex(g, m, primary, dev, reported, known, 2);
}
#endif
