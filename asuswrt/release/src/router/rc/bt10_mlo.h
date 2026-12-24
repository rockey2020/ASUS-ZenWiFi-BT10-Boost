#ifndef BT10_MLO_H
#define BT10_MLO_H
/* impl103 read-only MLO snapshots. MLI array positions, link IDs and radio
 * units are three separate namespaces. Index peer/sta by MLI position.
 * The two callers each run a single sampling loop in their own process. */
#include <stddef.h>
#include <string.h>
#include <wlioctl.h>
extern int wl_iovar_getbuf(char *, char *, void *, int, void *, int);

#define BT10_MLO_MAX 3
union bt10_mlo_buf { uint64 align; char bytes[16384]; };
struct bt10_mlo_group {
	struct ether_addr mld;
	wl_mlo_scb_info_v1_t peer[BT10_MLO_MAX];
	sta_info_t sta[BT10_MLO_MAX];
	wl_scb_mlo_stats_v2_t stats;
	unsigned ids, units, active, assoc, active_units;
	int present[3], secondary[3], verified[3], alias, local;
	const char *issue[3], *reason, *scb;
};

static inline int bt10_eq(const struct ether_addr *a, const struct ether_addr *b)
{
	return !memcmp(a, b, 6);
}

static inline int bt10_mac(const struct ether_addr *a)
{
	static const struct ether_addr zero;
	return !(a->octet[0] & 1) && !bt10_eq(a, &zero);
}

/* SCB_STATS carries only the address. No clear flag. */
static inline int bt10_mlo_get(char *dev, struct ether_addr *peer, void *out, int len)
{
	struct { uint16 cmd, len; uint8 bytes[8]; } req = {0};
	req.cmd = peer ? WL_MLO_CMD_SCB_STATS : WL_MLO_CMD_INFO;
	req.len = peer ? 6 : 4;
	if (peer) memcpy(req.bytes, peer, 6);
	memset(out, 0, len);
	return !wl_iovar_getbuf(dev, "mlo", &req, peer ? 12 : 8, out, len);
}

static inline wl_mlo_info_v1_t *bt10_mlo_info(char *dev, union bt10_mlo_buf *buf)
{
	wl_mlo_info_v1_t *m = (void *)buf->bytes;
	if (!dev || !*dev || !bt10_mlo_get(dev, NULL, m, sizeof(*buf)) ||
	    m->ver != WL_MLO_INFO_VER_1 || m->len > sizeof(*buf) ||
	    !m->num_links || m->num_links > BT10_MLO_MAX ||
	    m->no_of_mlo_scb > WL_MAX_MLO_SCB ||
	    m->len < offsetof(wl_mlo_info_v1_t, msi) + m->no_of_mlo_scb * sizeof(*m->msi))
		return NULL;
	return m;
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
	for (i=0; i<m->no_of_mlo_scb; i++)
		if (m->msi[i].scb_link_id != extra[0].link_id) return 0;
	for (i=0; i<3; i++) {
		wl_mlo_info_v1_t *b;
		wl_mlo_link_info_v1_t *l;
		if (!(units & (1u << i)) || i == extra[0].wlc_unit) continue;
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

static inline int bt10_mlo_local(wl_mlo_info_v1_t *m, wl_mlo_info_v1_t *aux,
				wl_mlo_link_info_v1_t *local)
{
	int i, n = 0;
	if (!aux || !aux->enab || !aux->mlo_active || aux->mld_unit != m->mld_unit ||
	    !bt10_eq(&aux->self_mld_addr, &m->self_mld_addr)) return 0;
	for (i = 0; i < aux->num_links; i++) {
		wl_mlo_link_info_v1_t *x = &aux->mli[i];
		if (x->link_id != local->link_id) {
			if (x->wlc_unit == local->wlc_unit || bt10_eq(&x->link_addr,&local->link_addr))
				return 0;
			continue;
		}
		if (x->wlc_unit != local->wlc_unit || x->bsscfg_unit != local->bsscfg_unit ||
		    x->mode != local->mode || x->chspec != local->chspec ||
		    !bt10_eq(&local->link_addr, &x->link_addr)) return 0;
		n++;
	}
	return n == 1;
}

/* An EA reported as the group address is only a candidate. Require live
 * STA confirmation on every link before using the canonical MLD. */
static inline int bt10_mlo_root(struct bt10_mlo_group *g, wl_mlo_info_v1_t *m,
			      const struct ether_addr *reported, const struct ether_addr *known,
			      char **dev)
{
	int i, j;
	for (i = 0; i < m->no_of_mlo_scb; i++) {
		wl_mlo_scb_info_v1_t *p = &m->msi[i];
		struct ether_addr candidate = p->peer_mld_addr;
		if (!bt10_mac(&p->ea) || !bt10_mac(&candidate)) continue;
		for (j=0; j<m->num_links; j++)
			if (m->mli[j].link_id == p->scb_link_id) break;
		if (j == m->num_links) continue;
		if (reported) {
			if (!bt10_eq(reported,&p->ea) && !bt10_eq(reported,&candidate))
				continue;
		} else if (!bt10_eq(&known[m->mli[j].wlc_unit],&p->ea)) continue;
		/* A driver may echo EA both as the link and group address. Only
		 * a matching, associated v8 STA can resolve that ambiguity. */
		if (bt10_eq(&p->ea,&candidate)) {
			sta_info_t v = {0};
			if (bt10_mlo_sta(dev[m->mli[j].wlc_unit],&p->ea,&v) > 0 &&
			    bt10_sta_mld(&v) && (v.aid & 0x3fff) && !((v.aid ^ p->aid) & 0x3fff))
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

/* Reject duplicate records, including duplicates with different AIDs.
 * Only consider an alias if the driver reports that link's own exact EA
 * and the independent STA record confirms the same canonical MLD. */
static inline void bt10_mlo_peer(struct bt10_mlo_group *g, int i, int id, char *dev,
				wl_mlo_info_v1_t *m, const struct ether_addr *known)
{
	int j, tries = 0;
	for (j = 0; j < m->no_of_mlo_scb; j++) {
		wl_mlo_scb_info_v1_t *p = &m->msi[j];
		int exact = bt10_eq(&p->peer_mld_addr, &g->mld);
		if (exact && (p->scb_link_id >= 8 || !(g->ids & (1u << p->scb_link_id)))) {
			g->reason = "msi_conflict";
			continue;
		}
		if (p->scb_link_id != id) continue;
		if (!exact) {
			sta_info_t alias = {0};
			if (!bt10_eq(&p->ea,&p->peer_mld_addr) ||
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
	/* A second row can claim the same station for a different group,
	 * even though it did not pass the MLD filter above. Check the
	 * entire source table, including a BSS-scoped auxiliary reply. */
	if (g->present[i]) {
		int seen = 0;
		for (j=0; j<m->no_of_mlo_scb; j++) {
			wl_mlo_scb_info_v1_t *q = &m->msi[j];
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

static inline const char *bt10_mlo_scb(struct bt10_mlo_group *g, wl_mlo_info_v1_t *m,
				      char *primary, char **dev)
{
	union { wl_scb_mlo_stats_v2_t v; char data[1536]; } b;
	int i, ok = bt10_mlo_get(primary,&g->mld,&b,sizeof(b));
	for (i=0; !ok && i<m->num_links; i++) {
		char *iface = dev[m->mli[i].wlc_unit];
		/* An INFO miss on this BSS does not preclude an MLD query. */
		if (strcmp(primary,iface))
			ok = bt10_mlo_get(iface,&g->mld,&b,sizeof(b));
		if (!ok && g->present[i] && !bt10_eq(&g->peer[i].ea,&g->mld))
			ok = bt10_mlo_get(iface,&g->peer[i].ea,&b,sizeof(b));
	}
	if (!ok) return "no_scb";
	if (b.v.ver != WL_SCB_MLO_STATS_VER_2) return "scb_version";
	if (b.v.len < sizeof(b.v) || b.v.len > sizeof(b)) return "scb_length";
	if (!bt10_eq(&g->mld,&b.v.mld_addr)) return "scb_peer";
	g->stats = b.v;
	return NULL;
}

/* Exactly one anchor is supplied: a reported MLD/EA or known EAs by unit.
 * Individual frames may be observed even when the group fails validation.
 * No caller may act on a partial result when the return value is zero. */
static inline int bt10_mlo_collect(struct bt10_mlo_group *g, wl_mlo_info_v1_t *m,
				  char *primary, char **dev, const struct ether_addr *reported,
				  const struct ether_addr *known)
{
	static union bt10_mlo_buf buf;
	int i, j, mandatory, verified = 1, local_a = 0, local_b = 0;
	unsigned active = 0;
	memset(g,0,sizeof(*g));
	g->reason = "topology";
	g->scb = "no_scb";
	if (!m || !primary || !*primary || !dev || !m->num_links || m->num_links > 3 || (!!reported == !!known))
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
	}
	if (!bt10_mlo_root(g,m,reported,known,dev)) { g->reason = "msi_conflict"; return 0; }
	g->reason = NULL;
	for (i=0; i<m->num_links; i++) {
		wl_mlo_link_info_v1_t *l = &m->mli[i];
		int u = l->wlc_unit, id = l->link_id, rc;
		const struct ether_addr *ea = known ? &known[u] : NULL;
		wl_mlo_scb_info_v1_t *p = &g->peer[i];
		sta_info_t *v = &g->sta[i];
		bt10_mlo_peer(g,i,id,dev[u],m,ea);
		if (!g->present[i] && !g->issue[i] && strcmp(primary,dev[u])) {
			wl_mlo_info_v1_t *aux = bt10_mlo_info(dev[u],&buf);
			if (aux && !bt10_mlo_local(m,aux,l)) g->issue[i] = "bss_mismatch";
			else if (aux) {
				bt10_mlo_peer(g,i,id,dev[u],aux,ea);
				g->secondary[i] = g->present[i];
			}
		}
		if (!g->present[i]) {
			if (!g->issue[i]) g->issue[i] = "msi_missing";
			verified = 0;
			continue;
		}
		/* A different group advertising this exact station on the
		 * primary is a conflict, not a reason to trust the auxiliary. */
		for (j=0; j<m->no_of_mlo_scb; j++) {
			wl_mlo_scb_info_v1_t *q=&m->msi[j];
			if (bt10_eq(&q->ea,&p->ea) &&
			    (q->scb_link_id != id || q->aid != p->aid ||
			     !bt10_eq(&q->peer_mld_addr,&p->peer_mld_addr)))
				g->issue[i]="msi_conflict";
		}
		for (j=0; j<i; j++)
			if (g->present[j] && bt10_eq(&p->ea,&g->peer[j].ea)) g->issue[i]="duplicate";
		rc = bt10_mlo_sta(dev[u],&p->ea,v);
		if (!(p->aid & 0x3fff) || rc < 0 ||
		    (v->aid && ((v->aid ^ p->aid) & 0x3fff)) ||
		    (bt10_sta_mld(v) && !bt10_eq(&v->peer_mld,&g->mld))) {
			g->issue[i] = "sta_conflict";
			memset(v,0,sizeof(*v));
		}
		g->verified[i] = bt10_sta_mld(v) && (v->aid & 0x3fff);
		if (!g->verified[i]) verified = 0;
	}
	g->scb = bt10_mlo_scb(g,m,primary,dev);
	if (g->scb && strcmp(g->scb,"no_scb")) g->reason = g->scb;
	if (!g->reason)
		for (i=0; i<m->num_links; i++)
			if (g->issue[i] && !strcmp(g->issue[i],"duplicate")) g->reason="duplicate";
	if (!g->reason)
		for (i=0; i<m->num_links; i++)
			if (g->issue[i]) { g->reason=g->issue[i]; break; }
	if (g->reason) return 0;
	if (!m->enab || !m->mlo_active || !bt10_mac(&m->self_mld_addr) || m->num_links < 2) {
		g->reason = "topology";
		return 0;
	}
	active = g->scb ? g->ids : (unsigned)g->stats.active_link_bmp;
	if (!active || (active & ~g->ids)) { g->reason="bitmap"; return 0; }
	mandatory = g->alias || g->scb != NULL;
	for (i=0; i<m->num_links; i++) {
		unsigned own = 1u << m->mli[i].link_id;
		wl_mlo_scb_info_v1_t *p = &g->peer[i];
		if (g->secondary[i]) mandatory = 1;
		/* Allow a local-only field only when every radio independently
		 * proves association, and no group SCB contradicts it. */
		if (p->assoc_linkid_bmp != g->ids || p->active_link_map != active) {
			if (active != g->ids ||
			    (p->assoc_linkid_bmp != own && p->assoc_linkid_bmp != g->ids) ||
			    (p->active_link_map != own && p->active_link_map != g->ids)) {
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
	if (g->scb && ((local_a && local_a != m->num_links) ||
		       (local_b && local_b != m->num_links))) {
		g->reason = "bitmap";
		return 0;
	}
	if (mandatory && !verified) { g->reason = "sta_unverified"; return 0; }
	g->assoc = g->ids;
	g->active = active;
	return 1;
}
#endif
