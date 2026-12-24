#ifndef BT10_MLO_H
#define BT10_MLO_H
/* impl103 read-only MLO snapshots. MLI array positions, link IDs and radio
 * units are three separate namespaces. Index peer/sta by MLI position.
 * The two callers each run a single sampling loop in their own process. */
#include <stddef.h>
#include <string.h>
#include <wlioctl.h>
extern int wl_ioctl(char *, int, void *, int);
extern int wl_iovar_getbuf(char *, char *, void *, int, void *, int);

#define BT10_MLO_MAX 3
union bt10_mlo_buf { uint64 align; char bytes[16384]; };
struct bt10_mlo_group {
	struct ether_addr mld;
	wl_mlo_scb_info_v1_t peer[BT10_MLO_MAX];
	sta_info_t sta[BT10_MLO_MAX];
	wl_scb_mlo_stats_v2_t stats;
	unsigned ids, units, active, assoc, active_units, scb_source;
	int present[3], secondary[3], verified[3], inferred[3], alias, local;
	unsigned scb_tries, scb_zero, scb_exact, scb_foreign, scb_local, scb_alias, scb_bad, scb_io;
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

/* A list can only disambiguate an AP-side station when it is complete.
 * Do not assume that no other STA belongs to this MLD on lookup failure.
 * A station match does not imply a TID assignment or an active link. */
static inline int bt10_mlo_unique_sta(char *dev, struct bt10_mlo_group *g,
				      const struct ether_addr *known, sta_info_t *out)
{
	struct { uint32 count; struct ether_addr ea[16]; } list = {.count = 16};
	unsigned i;
	int found = 0;
	sta_info_t picked = {0};
	if (wl_ioctl(dev,WLC_GET_ASSOCLIST,&list,sizeof(list))) return 0;
	if (list.count >= 16) return -1;
	for (i=0; i<list.count; i++) {
		sta_info_t v = {0};
		if (bt10_mlo_sta(dev,&list.ea[i],&v) <= 0 ||
		    v.len < offsetof(sta_info_t,peer_mld) + sizeof(v.peer_mld))
			return -1;
		if (!bt10_eq(&v.peer_mld,&g->mld)) continue;
		if (found++ || !(v.aid & 0x3fff) || (known && !bt10_eq(&v.ea,known)))
			return -1;
		picked = v;
	}
	if (found) *out = picked;
	return found;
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
				      char *primary, char **dev)
{
	static const struct ether_addr zero;
	union { wl_scb_mlo_stats_v2_t v; char data[1536]; } b;
	const char *bad = NULL;
	int i, j, k = 0, accepted = 0, mismatch = 0;
	for (i=-1; i<m->num_links; i++) {
		char *own = i < 0 ? primary : dev[m->mli[i].wlc_unit];
		struct ether_addr *target = i < 0 ? &g->mld : &g->sta[i].ea;
		if (i >= 0 && (!g->verified[i] || g->issue[i] ||
		    bt10_eq(target,&g->mld) || bt10_mlo_self(m,target))) continue;
		/* MLD on every BSS, then each verified EA on its home BSS
		 * and on the primary interface that may own the aggregate. */
		for (j=-1; j<(i < 0 ? m->num_links : 1); j++) {
			char *iface = j < 0 ? primary : i < 0 ? dev[m->mli[j].wlc_unit] : own;
			int exact;
			if (j >= 0 && !strcmp(iface,primary)) continue;
			g->scb_tries++;
			if (!bt10_mlo_get(iface,target,&b,sizeof(b))) {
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
	int anchor = -1, missing = 0;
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
	if (bt10_mlo_self(m,&g->mld)) { g->reason = "msi_conflict"; return 0; }
	g->reason = NULL;
	for (i=0; i<m->num_links; i++) {
		wl_mlo_link_info_v1_t *l = &m->mli[i];
		int u = l->wlc_unit, id = l->link_id, rc;
		wl_mlo_info_v1_t *aux = NULL;
		const struct ether_addr *ea = known ? &known[u] : NULL;
		wl_mlo_scb_info_v1_t *p = &g->peer[i];
		sta_info_t *v = &g->sta[i];
		bt10_mlo_peer(g,i,id,dev[u],m,ea);
		if (!g->present[i] && !g->issue[i] && strcmp(primary,dev[u])) {
			aux = bt10_mlo_info(dev[u],&buf);
			if (aux && !bt10_mlo_local(m,aux,l)) g->issue[i] = "bss_mismatch";
			else if (aux) {
				bt10_mlo_peer(g,i,id,dev[u],aux,ea);
				g->secondary[i] = g->present[i];
			}
		}
		if (!g->present[i]) {
			rc = !g->issue[i] && l->mode == WL_MLO_LINK_MODE_AP &&
			     !l->bsscfg_unit && strcmp(primary,dev[u]) ?
			     bt10_mlo_unique_sta(dev[u],g,ea,v) : 0;
			if (rc > 0) {
				/* Never substitute a peer row or TID. Only EA and AID
				 * are supplied by STA, with group validation below. */
				for (j=0; j<m->no_of_mlo_scb; j++)
					if (bt10_eq(&m->msi[j].ea,&v->ea)) g->issue[i]="msi_conflict";
				for (j=0; aux && j<aux->no_of_mlo_scb; j++)
					if (bt10_eq(&aux->msi[j].ea,&v->ea)) g->issue[i]="msi_conflict";
				if (bt10_mlo_self(m,&v->ea)) g->issue[i]="sta_conflict";
				if (!g->issue[i]) {
					p->ea = v->ea;
					p->aid = v->aid & 0x3fff;
					g->verified[i] = 1;
					missing++;
					continue;
				}
			}
			if (!g->issue[i]) g->issue[i] = rc < 0 ? "sta_ambiguous" : "msi_missing";
			verified = 0;
			continue;
		}
		if (!strcmp(primary,dev[u]) && !g->secondary[i]) anchor = i;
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
		if (bt10_mlo_self(m,&p->ea) || !(p->aid & 0x3fff) || rc < 0 ||
		    (v->aid && ((v->aid ^ p->aid) & 0x3fff)) ||
		    (bt10_sta_mld(v) && !bt10_eq(&v->peer_mld,&g->mld))) {
			g->issue[i] = "sta_conflict";
			memset(v,0,sizeof(*v));
		}
		g->verified[i] = bt10_sta_mld(v) && (v->aid & 0x3fff);
		if (!g->verified[i]) verified = 0;
	}
	g->scb = bt10_mlo_scb(g,m,primary,dev);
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
	mandatory = g->alias || g->scb != NULL || missing;
	if (missing) {
		/* Only direct, complete evidence from the primary MSI can
		 * supply group activity. Per-link raw maps remain absent. */
		if (anchor < 0 || !verified || active != g->ids ||
		    g->peer[anchor].assoc_linkid_bmp != g->ids ||
		    g->peer[anchor].active_link_map != g->ids) {
			g->reason = "msi_missing";
			return 0;
		}
		for (i=0; i<m->num_links; i++) {
			if (!(g->sta[i].flags & WL_STA_AUTHO)) {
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
		if (!g->present[i]) {
			g->active_units |= 1u << m->mli[i].wlc_unit;
			continue;
		}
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
	for (i=0; i<m->num_links; i++) g->inferred[i] = !g->present[i];
	g->assoc = g->ids;
	g->active = active;
	return 1;
}
#endif
