#ifndef BT10_DIAG_RADIO_H
#define BT10_DIAG_RADIO_H
/* BT10 impl103, one observation at a time in the diagnostic worker.
 * No control path. Only the selected node and its conflicting MSI rows
 * leave the worker. List membership alone never identifies a station. */
#include <errno.h>
#include <stdint.h>
#include <stddef.h>
#include <stdio.h>
#include <stdlib.h>
#include <stdarg.h>
#include <string.h>
#ifndef DIAG_SYS_NET
#define DIAG_SYS_NET "/sys/class/net"
#endif
#ifndef OFFSETOF
#define OFFSETOF(t,f) offsetof(t,f)
#endif
#include <wlioctl.h>
#include <bcmwifi_rspec.h>
extern char *nvram_get(const char *);
#ifndef BT10_WL_LOCAL_WRAPPERS
extern int wl_ioctl(char *, int, void *, int);
extern int wl_iovar_getbuf(char *, char *, void *, int, void *, int);
#if !defined(BT10_DIAG_TEST) && !defined(BT10_WL_TEST_STUBS) && !defined(bt10_wl_drvinfo_ok)
extern int bt10_wl_drvinfo_ok(const char *);
#endif
#endif

typedef struct ether_addr bdr_mac;
typedef wl_mlo_info_v1_t bdr_info;
typedef wl_mlo_scb_info_v1_t bdr_row;
typedef wl_scb_mlo_stats_v2_t bdr_scb;
_Static_assert(sizeof(bdr_mac)==6 && sizeof(bdr_row)==24 && sizeof(bdr_scb)==184 &&
	offsetof(bdr_scb,active_link_bmp)==92 && offsetof(bdr_scb,rssi_perlink)==96 &&
	WL_MLO_CMD_INFO==7 && WL_MLO_CMD_SCB_STATS==8 && WL_MLO_CMD_TID_MAP==1 &&
	WL_MLO_MAX_TID_MAP_SIZE==38 && sizeof(wl_mlo_t2l_map_t)==3 &&
	offsetof(maclist_t,ea)==4 && MACLIST_T_SHIFT_BIT==16, "BT10 impl103 ABI");

#define BDR_SCAN 16
#define BDR_HAS(p,field) ((p)->len >= offsetof(sta_info_t,field) + sizeof((p)->field))
#define BDR_STR(p) bdr_string((p),(char[18]){0})

struct bdr_station {
	bdr_mac ea;
	sta_info_t v;
	int rc, err;
	uint16_t version, length;
	const char *source, *status;
};
struct bdr_table {
	union { uint64_t align; unsigned char bytes[16384]; } raw;
	bdr_info *m;
	struct bdr_station sta;
	bdr_mac matches[BDR_SCAN];
	unsigned nmatch;
	int id;
	char dev[16];
};
struct bdr_list {
	const char *name, *status;
	unsigned count, flags, cap;
	int rc, err, valid;
	bdr_mac ea[BDR_SCAN];
};
struct bdr_cand {
	const char *source;
	bdr_mac ea, peer;
	uint16_t aid;
	unsigned char autho;
};
struct bdr_disc {
	int valid, scan_lists, uncertain;
	unsigned count, hits, errors, short_peer, wrong_ea, other;
	struct bdr_cand cands[BDR_SCAN];
	struct bdr_list lists[5];
};
static struct {
	FILE *out;
	int primary, partial, clipped, sta_mode, has_pap;
	unsigned written, requests, peer_assoc_mask;
	bdr_mac mld, cfg[3], pap[3], reported;
	unsigned char defer_partial[3], not_in_mlo[3];
	struct bdr_table tab[3];
	struct bdr_disc disc[3];
	union { uint64_t align; struct { uint32_t count; bdr_mac ea[2730]; } data; } scratch;
} bdr;

static void bdr_put(const char *fmt, ...) __attribute__((format(printf,1,2)));
static void bdr_put(const char *fmt, ...)
{
	char line[768];
	va_list ap;
	int n;
	if (bdr.clipped) return;
	va_start(ap,fmt);
	n=vsnprintf(line,sizeof(line),fmt,ap);
	va_end(ap);
	if (n<0 || (size_t)n>=sizeof(line) || bdr.written+n > 40000) {
		bdr.clipped=bdr.partial=1;
		fputs("\nRADIO truncated=1 partial=1\n",bdr.out);
		return;
	}
	bdr.written+=n;
	if (fwrite(line,1,n,bdr.out)!=(size_t)n) bdr.partial=bdr.clipped=1;
}

static const char *bdr_string(const bdr_mac *a, char out[18])
{
	const uint8_t *o=a->octet;
	snprintf(out,18,"%02X:%02X:%02X:%02X:%02X:%02X",o[0],o[1],o[2],o[3],o[4],o[5]);
	return out;
}
static int bdr_eq(const bdr_mac *a,const bdr_mac *b) { return !memcmp(a,b,6); }
static int bdr_zero(const bdr_mac *a) { static const bdr_mac z; return bdr_eq(a,&z); }
static int bdr_valid(const bdr_mac *a) { return !(a->octet[0]&1) && !bdr_zero(a); }
static int bdr_row_zero(const bdr_row *q) { static const bdr_row z; return !memcmp(q,&z,sizeof(*q)); }

static int bdr_local(const bdr_mac *a)
{
	for (int u=0;u<3;u++) {
		bdr_info *m=bdr.tab[u].m;
		if (!m) continue;
		if (bdr_eq(a,&m->self_mld_addr)) return 1;
		for (int j=0;j<m->num_links;j++)
			if (bdr_eq(a,&m->mli[j].link_addr)) return 1;
	}
	return 0;
}

static const char *bdr_kind(const bdr_mac *a)
{
	static const char *const names[]={"EA6","EA5","EA24"};
	if (bdr_zero(a)) return "zero";
	if (!bdr_valid(a)) return "non-unicast";
	if (bdr_local(a)) return "local";
	if (bdr_eq(&bdr.mld,a)) return "MLD";
	for (int i=0;i<3;i++)
		if (bdr_eq(&bdr.tab[i].sta.ea,a)) return names[i];
	return "other";
}
static int bdr_target(const bdr_mac *a)
{
	if (!bdr_valid(a)) return 0;
	if (bdr_eq(a,&bdr.mld)) return 1;
	for (int i=0;i<3;i++) {
		struct bdr_table *t=&bdr.tab[i];
		if (bdr_eq(a,&t->sta.ea) || bdr_eq(a,&bdr.cfg[i])) return 1;
		for (unsigned j=0;j<t->nmatch;j++)
			if (bdr_eq(a,&t->matches[j])) return 1;
	}
	return 0;
}

/* A same-EA MSI row is useful even in a conflict. Counters, in contrast,
 * must be attributable to the selected peer or an independently checked EA. */
static int bdr_confirmed(const bdr_mac *a)
{
	if (!bdr_valid(a) || bdr_local(a) || !bdr_valid(&bdr.mld)) return 0;
	if (bdr_eq(a,&bdr.mld)) return 1;
	for (int i=0;i<3;i++) {
		sta_info_t *v=&bdr.tab[i].sta.v;
		if (BDR_HAS(v,peer_mld) && bdr_eq(a,&v->ea) &&
		    (v->flags&WL_STA_ASSOC) && bdr_eq(&v->peer_mld,&bdr.mld)) return 1;
	}
	return 0;
}

/* Only fixed base BSS names or an unambiguous numeric eth alias. */
static int bdr_config(void)
{
	const char *s=nvram_get("re_mode");
	char map[16];
	if (s && *s && strcmp(s,"0")) return 0;
	s=nvram_get("mlo_map");
	if (!s || !*s || strlen(s)>=sizeof(map)) return 0;
	strcpy(map,s);
	for (int i=0;i<3;i++) {
		snprintf(bdr.tab[i].dev,16,"wl%d",i);
		if (!strcmp(map,bdr.tab[i].dev)) bdr.primary=i;
	}
	if (bdr.primary>=0) return 1;
	if (strncmp(map,"eth",3) || !map[3] || strspn(map+3,"0123456789")!=strlen(map+3)) return 0;
	for (int i=0;i<3;i++) {
		char k[24];
		snprintf(k,sizeof(k),"wl%d_ifname",i);
		s=nvram_get(k);
		if (s && !strcmp(map,s)) {
			if (bdr.primary>=0) return 0;
			bdr.primary=i;
			strcpy(bdr.tab[i].dev,map);
		}
	}
	return bdr.primary>=0;
}

static int bdr_radio_iface_check(int u, const char *dev, const char **reason_out) __attribute__((noinline));
static int bdr_radio_iface_check(int u, const char *dev, const char **reason_out)
{
	char key[24], path[160], line[64];
	if (reason_out) *reason_out = "iface_down";
	if (u < 0 || u >= 3 || !dev || !*dev || strlen(dev) >= 16)
		return 0;
	snprintf(key, sizeof(key), "wl%d_radio", u);
	const char *radio = nvram_get(key);
	if (radio && !strcmp(radio, "0")) {
		if (reason_out) *reason_out = "radio_disabled";
		return 0;
	}
	snprintf(key, sizeof(key), "wl%d_bss_enabled", u);
	const char *bss = nvram_get(key);
	if (bss && !strcmp(bss, "0")) {
		if (reason_out) *reason_out = "bss_disabled";
		return 0;
	}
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
	if (errno || !end || end == line || (flags & 0x1UL) == 0)
		return 0;
	if (!bt10_wl_drvinfo_ok(dev))
		return 0;
	if (reason_out) *reason_out = NULL;
	return 1;
}

static int bdr_radio_iface_ready(int u, const char *dev) __attribute__((unused));
static int bdr_radio_iface_ready(int u, const char *dev)
{
	return bdr_radio_iface_check(u, dev, NULL);
}

static int bdr_unit_in_mli(int u)
{
	bdr_info *m = bdr.primary >= 0 ? bdr.tab[bdr.primary].m : NULL;
	if (!m) return 1;
	for (int i = 0; i < m->num_links; i++)
		if (m->mli[i].wlc_unit == u) return 1;
	return 0;
}

static int bdr_mlo(int u,const bdr_mac *addr,void *out,int len)
{
	struct { uint16_t cmd,len; uint8_t payload[8]; } q={0};
	q.cmd=addr ? WL_MLO_CMD_SCB_STATS : WL_MLO_CMD_INFO;
	q.len=addr ? 6 : 4;
	if (addr) memcpy(q.payload,addr,6);
	memset(out,0,len);
	bdr.requests++;
	errno=0;
	return wl_iovar_getbuf(bdr.tab[u].dev,"mlo",&q,addr?12:8,out,len);
}

static void bdr_table_read(int u)
{
	struct bdr_table *t=&bdr.tab[u];
	bdr_info *m=(void *)t->raw.bytes;
	int rc=bdr_mlo(u,NULL,m,sizeof(t->raw)), err=errno;
	bdr_put("INFO u=%d dev=%s band=%s rc=%d errno=%d ",u,t->dev,u==0?"6":u==1?"5":"2.4",rc,err);
	if (rc || m->ver!=WL_MLO_INFO_VER_1 || m->len>sizeof(t->raw) ||
	    m->len<offsetof(bdr_info,msi) || !m->num_links || m->num_links>3 ||
	    m->no_of_mlo_scb>WL_MAX_MLO_SCB ||
	    m->len<offsetof(bdr_info,msi)+m->no_of_mlo_scb*sizeof(bdr_row)) {
		if (rc) bdr_put("unavailable\n");
		else bdr_put("invalid-layout version=%u len=%u\n",m->ver,m->len);
		bdr.partial=1;
		return;
	}
	t->m=m;
	bdr_put("version=%u len=%u flags=0x%x self_mld=%s mld_unit=%u enabled=%u active=%u linkup=0x%x links=%u rows=%u\n",
		m->ver,m->len,m->flags,BDR_STR(&m->self_mld_addr),m->mld_unit,m->enab,
		m->mlo_active,m->linkup_mlc_wlc_up_bm,m->num_links,m->no_of_mlo_scb);
	for (int j=0;j<m->num_links;j++) {
		wl_mlo_link_info_v1_t *l=&m->mli[j];
		bdr_put(" MLI table=%d id=%u unit=%u bss=%u mode=%u BSSID=%s chanspec=0x%04x bss_chg=%u chan_count=%u\n",
			u,l->link_id,l->wlc_unit,l->bsscfg_unit,l->mode,BDR_STR(&l->link_addr),l->chspec,l->bss_chg,l->chan_count);
	}
}

/* These are candidate observations, not the scheduler's authorization.
 * Never use a unit number as an implicit link ID. */
static int bdr_link_id(int u)
{
	bdr_info *m=bdr.tab[bdr.primary].m;
	int id=-1;
	if (!m) return -1;
	for (int i=0;i<m->num_links;i++) if (m->mli[i].wlc_unit==u) {
		if (id>=0 || m->mli[i].link_id>=8) return -1;
		id=m->mli[i].link_id;
	}
	for (int i=0;i<m->num_links;i++)
		if (m->mli[i].wlc_unit!=u && m->mli[i].link_id==id) return -1;
	return id;
}

static int bdr_station_read(int u, const bdr_mac *ea, const char *source, struct bdr_station *s)
{
	union { sta_info_t v; unsigned char buf[2048]; } b={0};
	sta_info_t *v=&b.v;
	memset(s,0,sizeof(*s));
	s->source=source;
	s->ea=*ea;
	bdr.requests++;
	errno=0;
	s->rc=wl_iovar_getbuf(bdr.tab[u].dev,"sta_info",&s->ea,6,&b,sizeof(b));
	s->err=errno;
	if (!s->rc) { s->version=v->ver; s->length=v->len; }
	if (s->rc) s->status="unavailable";
	else if (v->ver!=WL_STA_VER_8 || !BDR_HAS(v,ea) || v->len>sizeof(b)) s->status="invalid-layout";
	else if (!bdr_eq(ea,&v->ea)) s->status="EA-mismatch";
	else {
		memcpy(&s->v,v,v->len<sizeof(*v)?v->len:sizeof(*v));
		if (!BDR_HAS(v,peer_mld)) s->status="short-peer";
		else if (!(v->flags&WL_STA_ASSOC)) s->status="not-associated";
		else if (!bdr_valid(&v->peer_mld) || bdr_local(&v->peer_mld)) s->status="invalid-peer";
		else { s->status="associated"; return 1; }
	}
	return 0;
}

static int bdr_not_found(int rc, int err)
{
	return rc == -EFAULT || rc == -ENOENT ||
		(rc == -1 && (err == EFAULT || err == ENOENT));
}

static unsigned bdr_peer_assoc_mask(void)
{
	bdr_info *root = bdr.primary >= 0 ? bdr.tab[bdr.primary].m : NULL;
	int pid = bdr.primary >= 0 ? bdr.tab[bdr.primary].id : -1;
	unsigned mask = 0;
	if (!root || pid < 0 || !bdr_valid(&bdr.mld)) return 0;
	for (int j = 0; j < root->no_of_mlo_scb; j++) {
		bdr_row *p = &root->msi[j];
		if (!bdr_eq(&p->peer_mld_addr, &bdr.mld) &&
		    (!bdr_valid(&bdr.tab[bdr.primary].sta.ea) ||
		     !bdr_eq(&p->ea, &bdr.tab[bdr.primary].sta.ea)))
			continue;
		if (!p->assoc_linkid_bmp || !(p->assoc_linkid_bmp & (1u << pid)))
			return 0;
		if (mask && mask != p->assoc_linkid_bmp)
			return 0;
		mask = p->assoc_linkid_bmp;
	}
	return mask;
}

static int bdr_has_msi_for_mld(int u)
{
	if (u < 0 || u >= 3) return 1;
	int prim = (bdr.primary >= 0 && bdr.primary < 3) ? bdr.primary : -1;
	bdr_info *m = bdr.tab[u].m;
	bdr_info *root = prim >= 0 ? bdr.tab[prim].m : NULL;
	if (!m || !root || !bdr_valid(&bdr.mld)) return 1;
	for (int j = 0; j < m->no_of_mlo_scb; j++) {
		bdr_row *p = &m->msi[j];
		if (bdr_row_zero(p)) continue;
		if (!bdr_valid(&p->ea) ||
		    bdr_eq(&p->peer_mld_addr, &bdr.mld) ||
		    bdr_eq(&p->ea, &bdr.mld) ||
		    bdr_target(&p->ea) ||
		    (bdr_valid(&bdr.cfg[u]) && bdr_eq(&p->ea, &bdr.cfg[u])))
			return 1;
	}
	if (root != m) {
		int uid = bdr.tab[u].id;
		int pid = bdr.tab[prim].id;
		for (int j = 0; j < root->no_of_mlo_scb; j++) {
			bdr_row *p = &root->msi[j];
			if (bdr_row_zero(p)) continue;
			if (!bdr_valid(&p->ea) &&
			    (bdr_eq(&p->peer_mld_addr, &bdr.mld) || bdr_zero(&p->peer_mld_addr)))
				return 1;
			if (bdr_valid(&bdr.cfg[u]) && bdr_eq(&p->ea, &bdr.cfg[u]))
				return 1;
			if (uid >= 0 && uid != pid &&
			    bdr_eq(&p->peer_mld_addr, &bdr.mld) &&
			    p->scb_link_id == (unsigned)uid)
				return 1;
		}
	}
	return 0;
}

static int bdr_table_has_peer(int u)
{
	bdr_info *m = (u >= 0 && u < 3) ? bdr.tab[u].m : NULL;
	if (!m) return 0;
	for (int j = 0; j < m->no_of_mlo_scb; j++) {
		const bdr_row *p = &m->msi[j];
		if (bdr_row_zero(p)) continue;
		if (bdr_valid(&bdr.reported) &&
		    (bdr_eq(&p->peer_mld_addr, &bdr.reported) || bdr_eq(&p->ea, &bdr.reported)))
			return 1;
		if (bdr_valid(&bdr.cfg[u]) && bdr_eq(&p->ea, &bdr.cfg[u]))
			return 1;
	}
	return 0;
}

static int bdr_table_peer_scb_unit(int u)
{
	bdr_info *m = (u >= 0 && u < 3) ? bdr.tab[u].m : NULL;
	int found_sid = -1;
	if (!m) return -1;
	for (int j = 0; j < m->no_of_mlo_scb; j++) {
		const bdr_row *p = &m->msi[j];
		if (bdr_row_zero(p)) continue;
		int hit = (bdr_valid(&bdr.reported) &&
			   (bdr_eq(&p->peer_mld_addr, &bdr.reported) || bdr_eq(&p->ea, &bdr.reported))) ||
			  (bdr_valid(&bdr.cfg[u]) && bdr_eq(&p->ea, &bdr.cfg[u]));
		if (!hit) continue;
		if (p->scb_link_id >= MAX_MLO_LINKS ||
		    !(p->assoc_linkid_bmp & (1u << p->scb_link_id)))
			return -1;
		if (found_sid >= 0 && found_sid != (int)p->scb_link_id)
			return -1;
		found_sid = (int)p->scb_link_id;
	}
	if (found_sid < 0) return -1;
	for (int i = 0; i < m->num_links; i++) {
		if (m->mli[i].link_id == (unsigned)found_sid && m->mli[i].wlc_unit < 3)
			return (int)m->mli[i].wlc_unit;
	}
	return -1;
}

static void bdr_anchor(const int ready[3], const char *const skip_reason[3])
{
	bdr_mac derived={{0}};
	int conflict=0, alias=0;
	for (int i=0;i<3;i++) {
		struct bdr_station *s=&bdr.tab[i].sta;
		bdr.tab[i].id=bdr_link_id(i);
		if (!ready[i]) {
			s->status=skip_reason[i];
			continue;
		}
		if (bdr_zero(&bdr.cfg[i])) continue;
		if (!bdr_valid(&bdr.cfg[i]) || bdr_local(&bdr.cfg[i])) {
			s->status="invalid-cfg"; bdr.partial=1; continue;
		}
		if (!bdr_station_read(i,&bdr.cfg[i],"cfg",s)) {
			if (i!=bdr.primary && bdr.has_pap && bdr_zero(&bdr.pap[i]) &&
			    bdr_not_found(s->rc,s->err))
				bdr.defer_partial[i]=1;
			else
				bdr.partial=1;
			continue;
		}
		if (bdr_eq(&s->ea,&bdr.reported)) alias=1;
		if (!bdr_zero(&derived) && !bdr_eq(&derived,&s->v.peer_mld)) conflict=1;
		derived=s->v.peer_mld;
	}
	if (bdr_valid(&bdr.reported) && !bdr_local(&bdr.reported)) {
		if (!bdr_zero(&derived) && !bdr_eq(&derived,&bdr.reported) && !alias) conflict=1;
	} else if (!bdr_zero(&bdr.reported)) conflict=1;
	if (!conflict) bdr.mld=bdr_zero(&derived)?bdr.reported:derived;
	if (!bdr_valid(&bdr.mld)) bdr.partial=1;
	bdr.peer_assoc_mask=bdr_peer_assoc_mask();
	bdr_put("ANCHOR reported=%s MLD=%s source=%s assoc_mask=0x%x\n",BDR_STR(&bdr.reported),BDR_STR(&bdr.mld),
		conflict?"conflicting-cfg":!bdr_valid(&bdr.mld)?"unknown":bdr_zero(&derived)?"reported":"sta_info",
		bdr.peer_assoc_mask);
}

static void bdr_read_lists(int u, struct bdr_list lists[5])
{
	static const char *const names[]={"assoc16","assoc","mlo","authe","autho"};
	/* impl103 WLC_GET_ASSOCLIST requires >= 3076 bytes (512 MACs). */
	static const unsigned caps[]={512,2730,2730,128,2730};
	memset(lists,0,5*sizeof(*lists));
	for (int j=0;j<5;j++) {
		struct bdr_list *p=&lists[j];
		unsigned flag=j==2 ? ASSOCLIST_SCB_LIST_MLO_ONLY:0;
		void *raw=&bdr.scratch;
		int size=4+6*caps[j];
		p->name=names[j];
		p->cap=caps[j];
		memset(raw,0,sizeof(bdr.scratch));
		bdr.scratch.data.count=p->cap | (flag << MACLIST_T_SHIFT_BIT);
		if (j>=3) strcpy(raw,j==3 ? "authe_sta_list":"autho_sta_list");
		bdr.requests++;
		errno=0;
		p->rc=wl_ioctl(bdr.tab[u].dev,j>=3?WLC_GET_VAR:WLC_GET_ASSOCLIST,raw,size);
		p->err=errno;
		if (p->rc) { p->status="unavailable"; bdr.partial=1; continue; }
		p->count=bdr.scratch.data.count & MACLIST_T_COUNT_MASK;
		p->flags=bdr.scratch.data.count >> MACLIST_T_SHIFT_BIT;
		if (p->count>p->cap || (p->flags && p->flags!=flag)) {
			p->status="invalid-layout"; bdr.partial=1; continue;
		}
		p->valid=1;
		for (unsigned k=0;k<p->count;k++) {
			bdr_mac *ea=&bdr.scratch.data.ea[k];
			if (!bdr_valid(ea)) { p->valid=0; break; }
			if (k<BDR_SCAN) p->ea[k]=*ea;
		}
		p->status=!p->valid ? "invalid-address" : p->count==p->cap ? "at-limit" :
			p->count>BDR_SCAN || (!j && p->count>=BDR_SCAN) ? "scan-limit":"ok";
		if (!p->valid || p->count>=p->cap || p->count>BDR_SCAN || (!j && p->count>=BDR_SCAN))
			bdr.partial=1;
	}
}

static void bdr_scan_unit(int u, struct bdr_disc *d) __attribute__((noinline));
static void bdr_scan_unit(int u, struct bdr_disc *d)
{
	struct bdr_station *s=&bdr.tab[u].sta, picked={0};
	bdr_mac seen[BDR_SCAN];
	memset(d,0,sizeof(*d));
	bdr_read_lists(u,d->lists);
	d->valid=1;
	d->scan_lists=bdr_valid(&bdr.mld) && (bdr_zero(&bdr.cfg[u]) || bdr.defer_partial[u]);
	/* Compare the union, querying a distinct EA at most once on this
	 * radio. Keep the first match only when all candidates agree. */
	if (d->scan_lists) {
		if (!d->lists[1].valid || !d->lists[3].valid) d->uncertain=1;
		for (int j=0;j<4;j++) {
			struct bdr_list *p=&d->lists[j];
			if (j==2 || !p->valid) continue;
			if (p->count>BDR_SCAN || (j==3 && p->count==p->cap)) d->uncertain=1;
			for (unsigned k=0;k<p->count && k<BDR_SCAN;k++) {
				const bdr_mac *a=&p->ea[k];
				struct bdr_station v;
				unsigned i;
				for (i=0;i<d->count;i++) if (bdr_eq(a,&seen[i])) break;
				if (i<d->count) {
					for (i=0;i<k;i++) if (bdr_eq(a,&p->ea[i])) d->uncertain=1;
					continue;
				}
				unsigned nseen=d->count;
				if (nseen>=BDR_SCAN || bdr_local(a)) { d->uncertain=1; continue; }
				seen[nseen]=*a;
				d->count=nseen+1;
				if (!bdr_station_read(u,a,j==3?"auth":"assoc",&v)) {
					if (v.rc) d->errors++;
					else if (!strcmp(v.status,"EA-mismatch")) d->wrong_ea++;
					else if (!BDR_HAS(&v.v,peer_mld)) d->short_peer++;
					else d->other++;
					if (v.rc || !BDR_HAS(&v.v,peer_mld)) d->uncertain=1;
					continue;
				}
				if (!bdr_eq(&v.v.peer_mld,&bdr.mld)) { d->other++; continue; }
				if (d->hits<BDR_SCAN) {
					bdr.tab[u].matches[d->hits]=*a;
					d->cands[d->hits].source=v.source;
					d->cands[d->hits].ea=*a;
					d->cands[d->hits].peer=v.v.peer_mld;
					d->cands[d->hits].aid=v.v.aid;
					d->cands[d->hits].autho=!!(v.v.flags&WL_STA_AUTHO);
				}
				d->hits++;
				picked=v;
			}
		}
		bdr.tab[u].nmatch=d->hits<BDR_SCAN ? d->hits : BDR_SCAN;
		if (bdr_zero(&bdr.cfg[u])) {
			if (d->hits==1 && !d->uncertain) *s=picked;
			else s->status=d->hits>1?"ambiguous":d->uncertain?"incomplete":d->count?"no-match":"no-candidates";
		} else if (d->hits>0) {
			s->status="stray-sta";
		}
	}
}

static void bdr_emit_discover(int u, const struct bdr_disc *d) __attribute__((noinline));
static void bdr_emit_discover(int u, const struct bdr_disc *d)
{
	struct bdr_station *s=&bdr.tab[u].sta;
	if (d->scan_lists) {
		unsigned nh=d->hits<BDR_SCAN ? d->hits : BDR_SCAN;
		for (unsigned i=0;i<nh;i++) {
			const struct bdr_cand *c=&d->cands[i];
			bdr_put("CANDIDATE u=%d via=%s EA=%s peer=%s aid=0x%04x authorized=%d\n",u,
				c->source,BDR_STR(&c->ea),BDR_STR(&c->peer),c->aid,c->autho);
		}
		bdr_put("SEARCH u=%d io_errors=%u invalid_or_short=%u wrong_EA=%u other=%u uncertain=%d\n",
			u,d->errors,d->short_peer,d->wrong_ea,d->other,d->uncertain);
	}
	/* Two-phase adjudication for an unassociated non-member aux link or an
	 * excluded non-MLO radio on its own separate inactive MLD (e.g., 2.4 GHz
	 * on a healthy 2-link 6+5 GHz MLO node). Never exempt if in assoc_mask,
	 * pap[u] is set, I/O error occurred, any non-MLO STA is present on an
	 * excluded radio (d->count > 0), or any stray MSI/associated STA exists. */
	int sta_assoc = !s->rc && bdr_valid(&s->ea) && BDR_HAS(&s->v, peer_mld) &&
		(s->v.aid & 0x3fff) && bdr_eq(&s->v.peer_mld, &bdr.mld) &&
		(s->v.flags & WL_STA_ASSOC);
	int unassoc_mli_link = bdr.tab[u].id>=0 && bdr.peer_assoc_mask &&
		!(bdr.peer_assoc_mask & (1u << bdr.tab[u].id));
	int excluded_radio = bdr.primary>=0 && bdr.tab[bdr.primary].m &&
		!bdr_unit_in_mli(u) && bdr.tab[u].m &&
		bdr.tab[u].m->mld_unit != bdr.tab[bdr.primary].m->mld_unit &&
		!bdr.tab[u].m->mlo_active && d->count==0;
	if (!sta_assoc && u!=bdr.primary &&
	    (unassoc_mli_link || excluded_radio) &&
	    bdr.has_pap && bdr_zero(&bdr.pap[u]) &&
	    (bdr_zero(&bdr.cfg[u]) || bdr.defer_partial[u]) &&
	    d->scan_lists && d->hits==0 && !d->uncertain &&
	    d->lists[1].valid && d->lists[3].valid &&
	    !bdr_has_msi_for_mld(u)) {
		bdr.not_in_mlo[u]=1;
		s->status="not-in-mlo";
	}
	if (!s->status) s->status="no-anchor";
	if (!bdr.not_in_mlo[u] &&
	    (!bdr_valid(&s->ea) || !BDR_HAS(&s->v,peer_mld) || !(s->v.aid&0x3fff) ||
	     !bdr_eq(&s->v.peer_mld,&bdr.mld) || !(s->v.flags&WL_STA_ASSOC))) bdr.partial=1;
	bdr_put("SELECT u=%d expected_id=%d cfg=%s EA=%s via=%s status=%s list_scanned=%u list_same_group=%u\n",u,
		bdr.tab[u].id,BDR_STR(&bdr.cfg[u]),BDR_STR(&s->ea),s->source?:"none",s->status,d->count,d->hits);
	for (int j=0;j<5;j++) {
		const struct bdr_list *p=&d->lists[j];
		int ea=0,mld=0;
		for (unsigned k=0;p->valid && k<p->count && k<BDR_SCAN;k++) {
			ea+=bdr_eq(&p->ea[k],&s->ea);
			mld+=bdr_eq(&p->ea[k],&bdr.mld);
		}
		int complete=p->valid && p->count<=BDR_SCAN && p->count<p->cap;
		bdr_put("LIST u=%d source=%s status=%s rc=%d errno=%d count=%u flags=0x%x candidate=%s MLD=%s count_check=%s\n",
			u,p->name,p->status,p->rc,p->err,p->count,p->flags,
			ea>1?"duplicate":ea?"yes":complete && bdr_valid(&s->ea)?"no":"unknown",
			mld>1?"duplicate":mld?"yes":complete && bdr_valid(&bdr.mld)?"no":"unknown",
			j!=0 && j!=3 ? "na":!p->valid?"unknown":p->count>=16?"reject":"ok");
	}
}

static void bdr_phy(const char *name,uint32_t r)
{
	static const int he[]={800,800,1600,3200}, eht[]={800,1600,800,3200};
	int mcs,nss,gi;
	bdr_put(" PHY %s rspec=0x%08x",name,r);
	if (RSPEC_ISHT(r) && RSPEC_HT_MCS(r)<=31) {
		mcs=RSPEC_HT_MCS(r); nss=RSPEC_HT_NSS(r)+1; gi=RSPEC_ISSGI(r)?400:800;
	} else if (RSPEC_GE_VHT(r)) {
		mcs=RSPEC_GE_VHT_MCS(r); nss=RSPEC_GE_VHT_NSS(r);
		gi=RSPEC_ISEHT(r)?eht[RSPEC_EHT_LTF_GI(r)]:RSPEC_ISHE(r)?he[RSPEC_HE_LTF_GI(r)]:
			RSPEC_ISSGI(r)?400:800;
		if (mcs>(RSPEC_ISEHT(r)?13:11) || !nss || nss>4) { bdr_put(" invalid\n");return; }
	} else { bdr_put(" legacy-or-unknown\n");return; }
	bdr_put(" mcs=%d nss=%d gi_ns=%d\n",mcs,nss,gi);
}

static void bdr_signal(const char *label,const int8 *v,unsigned n)
{
	bdr_put(" %s=",label);
	for (unsigned i=0;i<n;i++) bdr_put("%s%d",i?",":"",v[i]);
}

static void bdr_sta_report(int u,struct bdr_station *s)
{
	sta_info_t *v=&s->v;
	bdr_put("STA u=%d EA=%s status=%s rc=%d errno=%d",u,BDR_STR(&s->ea),s->status,s->rc,s->err);
	if (!v->len) {
		if (s->source && !s->rc) bdr_put(" reported_version=%u reported_len=%u",s->version,s->length);
		bdr_put("\n");
		return;
	}
	bdr_put(" version=%u len=%u flags=0x%08x assoc=%d authorized=%d ps=%d mlo=%d counters=%d"
		" wme=%d apsd_be_bk_vi_vo=%d%d%d%d idle_s=%u\n",v->ver,v->len,v->flags,
		!!(v->flags&WL_STA_ASSOC),!!(v->flags&WL_STA_AUTHO),!!(v->flags&WL_STA_PS),
		!!(v->flags&WL_STA_MLO_CAP),!!(v->flags&WL_STA_SCBSTATS),!!(v->flags&WL_STA_WME),
		!!(v->flags&WL_STA_APSD_BE),!!(v->flags&WL_STA_APSD_BK),!!(v->flags&WL_STA_APSD_VI),
		!!(v->flags&WL_STA_APSD_VO),v->idle);
	if (BDR_HAS(v,peer_mld))
		bdr_put(" GROUP peer=%s class=%s client_mode=%u default_tid_dir=0x%x default_tid_ul/dl/both=%02x/%02x/%02x\n",
			BDR_STR(&v->peer_mld),bdr_kind(&v->peer_mld),v->client_mode,v->tid_map_dir_bmp,
			v->tid_map[EHT_TID_MAP_DIR_UPLINK],v->tid_map[EHT_TID_MAP_DIR_DNLINK],v->tid_map[EHT_TID_MAP_DIR_BOTH]);
	if (BDR_HAS(v,mlo_unit)) bdr_put(" MLO unit=%u eml_cap=0x%x\n",v->mlo_unit,v->eml_cap);
	if (BDR_HAS(v,flags2)) bdr_put(" flags2=0x%08x\n",v->flags2);
	if (BDR_HAS(v,aid)) {
		bdr_put(" SIGNAL aid=0x%04x aid14=%u associated_s=%u listen_ms=%u",v->aid,v->aid&0x3fff,v->in,v->listen_interval_inms);
		bdr_signal("rssi",v->rssi,WL_STA_ANT_MAX);
		bdr_signal("noise",v->nf,WL_STA_ANT_MAX);
		if (BDR_HAS(v,rx_lastpkt_rssi)) bdr_signal("last_rssi",v->rx_lastpkt_rssi,WL_STA_ANT_MAX);
		if (BDR_HAS(v,srssi)) bdr_put(" srssi=%d link_bw=%u",v->srssi,v->link_bw);
		if (BDR_HAS(v,chanspec)) bdr_put(" chanspec=0x%04x",v->chanspec);
		bdr_put("\n");
	}
	if (BDR_HAS(v,rx_rate)) bdr_put(" RATE tx_kbps=%u rx_kbps=%u\n",v->tx_rate,v->rx_rate);
	if (BDR_HAS(v,rx_rspec)) { bdr_phy("tx",v->tx_rspec);bdr_phy("rx",v->rx_rspec); }
	if (BDR_HAS(v,tx_pkts_retries))
		bdr_put(" COUNT raw=1 tx_pkts=%u rx_ucast_pkts=%u tx_failures=%u tx_pkts_total=%u tx_pkts_retried=%u"
			" tx_pkts_retries=%u tx_pkts_retry_exhausted=%u tx_tot_pkts=%u rx_tot_pkts=%u"
			" tx_ucast_bytes=%llu rx_ucast_bytes=%llu tx_tot_bytes=%llu rx_tot_bytes=%llu\n",
			v->tx_pkts,v->rx_ucast_pkts,v->tx_failures,v->tx_pkts_total,v->tx_pkts_retried,
			v->tx_pkts_retries,v->tx_pkts_retry_exhausted,v->tx_tot_pkts,v->rx_tot_pkts,
			(unsigned long long)v->tx_ucast_bytes,(unsigned long long)v->rx_ucast_bytes,
			(unsigned long long)v->tx_tot_bytes,(unsigned long long)v->rx_tot_bytes);
	if (BDR_HAS(v,rx_dur_total))
		bdr_put(" FW tx_total=%u tx_retries=%u tx_exhausted=%u rx_retried=%u rx_dur_total=%u tx_rate_fallback=%u\n",
			v->tx_pkts_fw_total,v->tx_pkts_fw_retries,v->tx_pkts_fw_retry_exhausted,
			v->rx_pkts_retried,v->rx_dur_total,v->tx_rate_fallback);
	if (BDR_HAS(v,rx_ctl_pkts))
		bdr_put(" MGMT tx=%u rx=%u ctl_tx=%u ctl_rx=%u he=0x%x twt=0x%x omi=0x%x\n",
			v->tx_mgmt_pkts,v->rx_mgmt_pkts,v->tx_ctl_pkts,v->rx_ctl_pkts,v->he_flags,v->twt_info,v->omi);
	if (BDR_HAS(v,rx_mcast_bytes))
		bdr_put(" MCAST tx_pkts=%u rx_pkts=%u tx_bytes=%llu rx_bytes=%llu\n",
			v->tx_mcast_pkts,v->rx_mcast_pkts,(unsigned long long)v->tx_mcast_bytes,
			(unsigned long long)v->rx_mcast_bytes);
	if (BDR_HAS(v,eht_flags)) bdr_put(" CAPS ht=0x%x vht=0x%x eht=0x%x map=0x%x\n",
		v->ht_capabilities,v->vht_flags,v->eht_flags,v->map_flags);
	if (BDR_HAS(v,rx_rate_log)) {
		bdr_put(" RATE_LOG tx/rx_raw=");
		for (int i=0;i<WL_MAX_RATE_LOG;i++)
			bdr_put("%s%u/%u",i?",":"",v->tx_rate_log[i],v->rx_rate_log[i]);
		bdr_put("\n");
	}
	if (BDR_HAS(v,queue_size)) {
		bdr_put(" QOS_RAW current_time=%u tid0_to_15_qsize/update=",v->queue_size.current_time);
		for (int i=0;i<WL_STA_MAX_NUM_TID;i++)
			bdr_put("%s%u/%u",i?",":"",v->queue_size.qsize[i],v->queue_size.update_time[i]);
		bdr_put("\n");
	}
	if (BDR_HAS(v,rx_rspec_map_aap)) {
		int any=0;
		bdr_put(" MAP_AAP tx/rx_rspec=");
		for (int i=0;i<MAX_MLO_LINKS;i++) {
			bdr_put("%s0x%x/0x%x",i?",":"",v->rspec_map_aap[i],v->rx_rspec_map_aap[i]);
			if (v->rspec_map_aap[i] || v->rx_rspec_map_aap[i]) any=1;
		}
		bdr_put("\n");
		if (any) {
			static const int he[]={800,800,1600,3200}, eht[]={800,1600,800,3200};
			bdr_put(" MAP_AAP_PHY");
			for (int i=0;i<MAX_MLO_LINKS;i++) {
				uint32_t pair[2]={v->rspec_map_aap[i],v->rx_rspec_map_aap[i]};
				if (!pair[0] && !pair[1]) continue;
				bdr_put(" slot%d=",i);
				for (int d=0;d<2;d++) {
					uint32_t r=pair[d];
					if (d) bdr_put("/");
					if (!r) { bdr_put("-"); continue; }
					if (RSPEC_ISHT(r) && RSPEC_HT_MCS(r)<=31)
						bdr_put("%d:%d:%d",RSPEC_HT_MCS(r),RSPEC_HT_NSS(r)+1,RSPEC_ISSGI(r)?400:800);
					else if (RSPEC_GE_VHT(r)) {
						int mcs=RSPEC_GE_VHT_MCS(r),nss=RSPEC_GE_VHT_NSS(r);
						int gi=RSPEC_ISEHT(r)?eht[RSPEC_EHT_LTF_GI(r)]:
							RSPEC_ISHE(r)?he[RSPEC_HE_LTF_GI(r)]:RSPEC_ISSGI(r)?400:800;
						if (mcs<=(RSPEC_ISEHT(r)?13:11) && nss>=1 && nss<=4)
							bdr_put("%d:%d:%d",mcs,nss,gi);
						else bdr_put("inv");
					} else bdr_put("leg");
				}
			}
			bdr_put("\n");
		}
	}
}

/* Read-only Broadcom bs_data v2 snapshot for one confirmed peer link.
 * Never clears shared counters and never marks the report partial on
 * unsupported radios or absent idle entries. */
static void bdr_bs_data(int u,const bdr_mac *ea)
{
	uint32_t flags=SCB_BS_DATA_FLAG_NO_RESET;
	size_t off=offsetof(iov_bs_data_struct_t,structure_record);
	size_t rec_sz=sizeof(iov_bs_data_record_t);
	unsigned char *raw=(unsigned char *)&bdr.scratch;
	iov_bs_data_struct_t *h=(void *)raw;
	if (!ea || !bdr_valid(ea) || u<0 || u>=3 || !bdr.tab[u].dev[0]) return;
	memset(raw,0,8192);
	bdr.requests++;
	errno=0;
	int rc=wl_iovar_getbuf(bdr.tab[u].dev,"bs_data",&flags,sizeof(flags),raw,8192), err=errno;
	if (rc || h->structure_version!=SCB_BS_DATA_STRUCT_VERSION ||
	    h->structure_count>(8192-off)/rec_sz) {
		bdr_put("BS_DATA u=%d EA=%s unavailable rc=%d errno=%d\n",u,BDR_STR(ea),rc,err);
		return;
	}
	int found=0;
	iov_bs_data_counters_t c={0};
	for (unsigned i=0;i<h->structure_count;i++) {
		unsigned char *r=raw+off+rec_sz*i;
		if (memcmp(r+offsetof(iov_bs_data_record_t,station_address),ea,6)) continue;
		memcpy(&c,r+offsetof(iov_bs_data_record_t,station_counters),sizeof(c));
		found++;
	}
	if (found!=1) {
		bdr_put("BS_DATA u=%d EA=%s status=%s\n",u,BDR_STR(ea),found?"duplicate":"not_found");
		return;
	}
	bdr_put("BS_DATA u=%d EA=%s throughput=%llu acked=%u retry=%u retry_drop=%u rtsfail=%u"
		" ru_acked=%u mu_acked=%u time_delta=%u airtime=%u txbw=%u txmcs=%u txnss=%u\n",
		u,BDR_STR(ea),(unsigned long long)c.throughput,c.acked,c.retry,c.retry_drop,
		c.rtsfail,c.ru_acked,c.mu_acked,c.time_delta,c.airtime,c.txbw,c.txmcs,c.txnss);
}

static int bdr_primary_scb_id(void)
{
	bdr_info *root = bdr.primary >= 0 ? bdr.tab[bdr.primary].m : NULL;
	int found = -1;
	if (!root || !bdr_valid(&bdr.mld)) return -1;
	for (int j=0; j<root->no_of_mlo_scb; j++) {
		bdr_row *p = &root->msi[j];
		if (!bdr_eq(&p->peer_mld_addr, &bdr.mld) &&
		    (!bdr_valid(&bdr.tab[bdr.primary].sta.ea) ||
		     !bdr_eq(&p->ea, &bdr.tab[bdr.primary].sta.ea)))
			continue;
		if (p->scb_link_id >= MAX_MLO_LINKS ||
		    !(p->assoc_linkid_bmp & (1u << p->scb_link_id)))
			return -1;
		if (found >= 0 && found != (int)p->scb_link_id) return -1;
		found = p->scb_link_id;
	}
	return found;
}

static void bdr_rows(int table)
{
	if (table < 0 || table >= 3) return;
	int prim = (bdr.primary >= 0 && bdr.primary < 3) ? bdr.primary : -1;
	bdr_info *m=bdr.tab[table].m,*root=prim>=0?bdr.tab[prim].m:NULL;
	int hits[3]={0},rows=0,primary_id=bdr_primary_scb_id();
	int standby_unassoc=bdr.sta_mode && bdr.not_in_mlo[table]!=0;
	if (!m) return;
	bdr_put("TABLE u=%d primary_self=%s\n",table,!root ||
		!bdr_valid(&root->self_mld_addr) || !bdr_valid(&m->self_mld_addr)?"unknown":
		bdr_eq(&root->self_mld_addr,&m->self_mld_addr)?"same":"different");
	for (int j=0;j<m->no_of_mlo_scb;j++) {
		bdr_row *p=&m->msi[j];
		if (bdr_row_zero(p)) continue;
		if (!bdr_target(&p->ea) && (!bdr_valid(&bdr.mld) || !bdr_eq(&p->peer_mld_addr,&bdr.mld))) continue;
		rows++;
		bdr_put(" MSI table=%d row=%d id=%u EA=%s peer=%s peer_class=%s aid=0x%04x amt=%u mode=%u"
			" assoc=0x%02x active=0x%02x eml=0x%x tid_map=0x%02x tid_ul=0x%02x tid_dl=0x%02x\n",
			table,j,p->scb_link_id,BDR_STR(&p->ea),BDR_STR(&p->peer_mld_addr),
			bdr_kind(&p->peer_mld_addr),p->aid,p->amt_idx,p->mode,p->assoc_linkid_bmp,p->active_link_map,
			p->eml_bitmap,p->tid_map,p->ttlm[EHT_TID_MAP_DIR_UPLINK],p->ttlm[EHT_TID_MAP_DIR_DNLINK]);
		if (standby_unassoc) {
			bdr_put(" STANDBY table=%d row=%d status=not_in_mlo\n",table,j);
			continue;
		}
		for (int u=0;u<3;u++) {
			struct bdr_table *t=&bdr.tab[u];
			if (!bdr_valid(&t->sta.ea) || !bdr_eq(&t->sta.ea,&p->ea)) continue;
			unsigned a=t->sta.v.aid, b=p->aid;
			int known=(a&0x3fff) && (b&0x3fff);
			int pid_ok = primary_id >= 0 && p->scb_link_id == (unsigned)primary_id &&
				(p->assoc_linkid_bmp & (1u << p->scb_link_id));
			bdr_put(" MATCH target=u%d table=%d row=%d source=%s expected=%d id=%u id_match=%s"
				" primary_id_match=%s peer=%s aid14=%s aid_high=%s hit=%d\n",u,table,j,
				table==bdr.primary?"primary":u==table?"own":"other",t->id,p->scb_link_id,
				t->id<0?"unknown":t->id==p->scb_link_id?"yes":"no",
				primary_id<0?"unknown":pid_ok?"yes":"no",bdr_kind(&p->peer_mld_addr),
				!known?"unknown":((a^b)&0x3fff)?"different":"same",
				!known?"unknown":((a^b)&0xc000)?"different":"same",++hits[u]);
		}
	}
	bdr_put(" MSI table=%d target_rows=%d hits_u0_u1_u2=%d/%d/%d\n",table,rows,hits[0],hits[1],hits[2]);
}

static void bdr_stats(int u,const bdr_mac *addr)
{
	union { bdr_scb v; unsigned char data[1536]; } buf;
	bdr_scb *s=&buf.v;
	int rc=bdr_mlo(u,addr,&buf,sizeof(buf)),err=errno;
	bdr_put("SCB u=%d query=%s rc=%d errno=%d ",u,BDR_STR(addr),rc,err);
	if (rc || s->ver!=WL_SCB_MLO_STATS_VER_2 || s->len<sizeof(*s) || s->len>sizeof(buf)) {
		if (rc) {
			/* impl103 rejects SCB_STATS on aux radios (-EOPNOTSUPP) and
			 * non-primary link EAs queried on the primary radio (-EFAULT). */
			int aux_unsup = u != bdr.primary && (rc == -EOPNOTSUPP || err == EOPNOTSUPP);
			int sta_unsup = bdr.sta_mode && u == bdr.primary && (rc == -EOPNOTSUPP || err == EOPNOTSUPP);
			int aux_ea_fault = u == bdr.primary &&
				bdr_valid(&bdr.tab[bdr.primary].sta.ea) &&
				!bdr_eq(addr, &bdr.tab[bdr.primary].sta.ea) &&
				!bdr_eq(addr, &bdr.mld) &&
				(rc == -EFAULT || err == EFAULT);
			if (aux_unsup) bdr_put("unavailable expected=aux-unsupported\n");
			else if (sta_unsup) bdr_put("unavailable expected=sta-unsupported\n");
			else if (aux_ea_fault) bdr_put("unavailable expected=aux-ea-on-primary\n");
			else if (bdr.not_in_mlo[u] && bdr_not_found(rc, err))
				bdr_put("unavailable expected=not-in-mlo\n");
			else { bdr_put("unavailable\n"); bdr.partial=1; }
		} else {
			bdr_put("invalid-layout version=%u len=%u\n",s->ver,s->len);
			bdr.partial=1;
		}
		return;
	}
	int mld_absent = u == bdr.primary && bdr_zero(&s->mld_addr) &&
		bdr_confirmed(addr) &&
		(bdr_eq(addr, &bdr.mld) || bdr_eq(addr, &bdr.tab[bdr.primary].sta.ea));
	bdr_put("version=%u len=%u address=%s query_match=%d mld_match=%d active=0x%x%s\n",
		s->ver,s->len,bdr_kind(&s->mld_addr),bdr_eq(&s->mld_addr,addr),
		bdr_eq(&s->mld_addr,&bdr.mld),s->active_link_bmp,
		mld_absent?" mld_echo=absent":"");
	if (!bdr_confirmed(&s->mld_addr) && !mld_absent) {
		bdr_put(" SCB_COUNTERS omitted=unverified-peer\n");
		bdr.partial=1;
		return;
	}
	for (int i=0;i<MAX_MLO_LINKS;i++) {
		bdr_put(" SCB_LINK slot=%d tx=%u failed=%u total=%u ncons=%u rx=%u rx_rspec=0x%08x",
			i,s->tx_pkts[i],s->tx_failures[i],s->tx_pkts_total[i],s->tx_pkts_ncons[i],
			s->rx_pkts[i],s->rx_rspec[i]);
		if (i<MAX_MLO_LINKS-1) {
			wl_scb_mlo_rssi_sample_t *r=&s->rssi_perlink[i];
			int n=r->rssi_window_sz;
			bdr_put(" window=%d",n);
			if (n>0 && n<=MLO_MA_WINDOW_SZ) {
				bdr_signal("rssi",r->rssi_window,n);
				for (unsigned k=0;k<WL_RSSI_ANT_MAX;k++) {
					char tag[24];
					snprintf(tag,sizeof(tag),"chain%u",k);
					bdr_signal(tag,r->rssi_chain_window[k],n);
				}
			} else if (n) { bdr.partial=1; bdr_put(" invalid-window"); }
		}
		bdr_put("\n");
	}
}

/* Read the bare v1 response. The request contains the peer bit and
 * address only. A default map in sta_info is not a TID readback. */
static void bdr_tid(void)
{
	struct { uint16_t cmd,len; uint8_t data[(WL_MLO_MAX_TID_MAP_SIZE+3)&~3u]; }
		req={.cmd=WL_MLO_CMD_TID_MAP,.len=WL_MLO_MAX_TID_MAP_SIZE};
	union { wl_mlo_t2l_map_iov_t v; unsigned char buf[256]; } response={0};
	wl_mlo_t2l_map_iov_t *q=(void *)req.data,*v=&response.v;
	q->version=WL_MLO_TID_MAP_VER_1;
	q->control=WL_MLO_TID_MAP_PEER_MASK;
	q->length=WL_MLO_TID_MAP_SIZE(q);
	memcpy(req.data+WL_MLO_TID_MAP_PEER_OFFSET(q),&bdr.mld,6);
	bdr.requests++;
	errno=0;
	int rc=wl_iovar_getbuf(bdr.tab[bdr.primary].dev,"mlo",&req,sizeof(req),&response,sizeof(response)),err=errno;
	bdr_put("TID_GET u=%d rc=%d errno=%d ",bdr.primary,rc,err);
	unsigned n=WL_MLO_TID_MAP_NUM_LINKS_GET(v);
	if (rc || v->version!=1 || v->length!=WL_MLO_TID_MAP_SIZE(v) ||
	    v->length>sizeof(response) || n>MAX_MLO_LINKS) {
		if (rc) bdr_put("unavailable\n");
		else bdr_put("invalid-layout version=%u len=%u control=0x%04x\n",v->version,v->length,v->control);
		bdr.partial=1;
		return;
	}
	int has_peer=WL_MLO_TID_MAP_PEER_GET(v);
	int echo=has_peer &&
		!memcmp(response.buf+WL_MLO_TID_MAP_PEER_OFFSET(v),&bdr.mld,6);
	bdr_put("version=%u len=%u control=0x%04x peer_echo=%s links=%u direction=%u default=%u"
		" neg=%u adv=%u pref=%u cfg=%u force=%u\n",v->version,v->length,v->control,
		!has_peer?"absent":echo?"yes":"no",n,WL_MLO_TID_MAP_DIR_GET(v),
		WL_MLO_TID_MAP_DEF_GET(v),WL_MLO_TID_MAP_NEG_GET(v),WL_MLO_TID_MAP_ADV_GET(v),
		WL_MLO_TID_MAP_PREF_GET(v),WL_MLO_TID_MAP_CFG_GET(v),WL_MLO_TID_MAP_FORCE_GET(v));
	/* Reject a peer echo that names a different peer. When impl103 omits
	 * PEER_MASK and returns BSS-level entries, record them as scope=bss. */
	if (has_peer && !echo) { bdr.partial=1; return; }
	if (WL_MLO_TID_MAP_ADV_GET(v)) {
		wl_mlo_tid_map_adv_t a;
		memcpy(&a,response.buf+WL_MLO_TID_MAP_ADV_OFFSET(v),sizeof(a));
		bdr_put(" TID_ADV bcn_cnt=%u duration_ms=%u\n",a.bcn_cnt,a.duration);
	}
	if (WL_MLO_TID_MAP_CFG_GET(v)) {
		wl_mlo_tid_map_cfg_t cfg;
		memcpy(&cfg,response.buf+WL_MLO_TID_MAP_CFG_OFFSET(v),sizeof(cfg));
		bdr_put(" TID_CFG flags=0x%x\n",cfg.flags);
	}
	unsigned ids=0,invalid=0,conflicts=0;
	for (unsigned i=0;i<n;i++) {
		wl_mlo_t2l_map_t row;
		memcpy(&row,response.buf+WL_MLO_LINK_TID_MAP_OFFSET(v)+i*sizeof(row),sizeof(row));
		unsigned id=row.link_id, matches=0, different=0;
		if (id>=3 || (ids&(1u<<id))) invalid++;
		else ids|=1u<<id;
		for (int tab=0;tab<3;tab++) {
			bdr_info *m=bdr.tab[tab].m;
			if (!m || bdr.not_in_mlo[tab]) continue;
			if (bdr.sta_mode && !bdr_valid(&bdr.tab[tab].sta.ea)) continue;
			for (int j=0;j<m->no_of_mlo_scb;j++) {
				bdr_row *p=&m->msi[j];
				if (bdr_row_zero(p)) continue;
				if (!bdr_target(&p->ea) && !bdr_eq(&p->peer_mld_addr,&bdr.mld)) continue;
				int own = bdr.tab[tab].id >= 0 && bdr_valid(&bdr.tab[tab].sta.ea) &&
					bdr_eq(&p->ea, &bdr.tab[tab].sta.ea);
				if (own ? (unsigned)bdr.tab[tab].id != id : p->scb_link_id != id) continue;
				matches++;
				different+=!!memcmp(p->ttlm,row.tid_map,2);
			}
		}
		conflicts+=different;
		bdr_put(" TID id=%u tid_ul=0x%02x tid_dl=0x%02x MSI_rows=%u differing_masks=%u%s\n",id,
			row.tid_map[EHT_TID_MAP_DIR_UPLINK],row.tid_map[EHT_TID_MAP_DIR_DNLINK],matches,different,
			has_peer?"":" scope=bss");
	}
	int def_map=WL_MLO_TID_MAP_DEF_GET(v);
	if (def_map && !n)
		bdr_put(" TID_DEFAULT all_tids=0xff scope=%s\n",has_peer?"read-only":"bss");
	unsigned exact=WL_MLO_TID_MAP_PEER_MASK |
		(EHT_TID_MAP_DIR_BOTH<<WL_MLO_TID_MAP_DIR_SHIFT) | (n<<WL_MLO_TID_MAP_NUM_LINKS_SHIFT);
	bdr_put("TID_CHECK link_ids=0x%x invalid_ids=%u conflicting_masks=%u peer_both_only=%d scope=%s\n",
		ids,invalid,conflicts,v->control==exact,has_peer?"read-only":"bss");
	if (invalid || (!n && !def_map)) bdr.partial=1;
}

/* Maximum per round: 3 INFO + 15 lists + 3*16 STA + 8 SCB + 1 TID GET.
 * Scratch state is process-private and is cleared between all rounds. */
static int bt10_diag_radio_ex(FILE *out, const unsigned char mld[6],
                              const unsigned char sta[3][6], const unsigned char pap[3][6])
{
	memset(&bdr,0,sizeof(bdr));
	if (!out || !mld || !sta) return 1;
	bdr.out=out;
	bdr.primary=-1;
	memcpy(&bdr.reported,mld,6);
	memcpy(bdr.cfg,sta,sizeof(bdr.cfg));
	if (pap) {
		memcpy(bdr.pap,pap,sizeof(bdr.pap));
		bdr.has_pap=1;
	}
	if (!bdr_config()) { bdr_put("RADIO unavailable=role-or-primary partial=1\n"); return 1; }
	int ready[3]={0};
	const char *skip_reason[3]={NULL,NULL,NULL};
	int any_ready=0;
	for (int u=0;u<3;u++) {
		ready[u]=bdr_radio_iface_check(u,bdr.tab[u].dev,&skip_reason[u]);
		if (ready[u]) any_ready=1;
	}
	if (!any_ready) {
		bdr.partial=1;
		bdr_put("RADIO primary=%d GET-only\n",bdr.primary);
		for (int u=0;u<3;u++)
			bdr_put("INFO u=%d dev=%s band=%s skipped=%s\n",u,bdr.tab[u].dev,
				u==0?"6":u==1?"5":"2.4",skip_reason[u]);
		bdr_put("SCB TID_GET skipped=no-ready-radio\n");
		bdr_put("RADIO done GETs=%u partial=%d\n",bdr.requests,bdr.partial);
		return bdr.partial || ferror(out);
	}
	int cfg_primary=bdr.primary;
	int any_pap=0;
	if (bdr.has_pap) {
		for (int u=0;u<3;u++) if (!bdr_zero(&bdr.pap[u])) any_pap=1;
	}
	if (!ready[bdr.primary] || (any_pap && bdr_zero(&bdr.pap[bdr.primary]))) {
		int fb=-1;
		for (int u=0;u<3;u++) {
			if (ready[u] && bdr.has_pap && bdr_valid(&bdr.pap[u]) && bdr_valid(&bdr.cfg[u])) {
				fb=u; break;
			}
		}
		if (fb<0) {
			for (int u=0;u<3;u++) {
				if (ready[u] && bdr.has_pap && bdr_valid(&bdr.pap[u])) {
					fb=u; break;
				}
			}
		}
		if (fb<0 && !ready[bdr.primary]) {
			for (int u=0;u<3;u++) {
				if (ready[u]) { fb=u; break; }
			}
		}
		if (fb>=0) bdr.primary=fb;
	}
	if (bdr.primary!=cfg_primary) {
		bdr_put("RADIO primary=%d GET-only fallback_from=%d\n",bdr.primary,cfg_primary);
	} else {
		bdr_put("RADIO primary=%d GET-only\n",bdr.primary);
	}
	for (int u=0;u<3;u++) {
		if (ready[u]) bdr_table_read(u);
		else bdr_put("INFO u=%d dev=%s band=%s skipped=%s\n",u,bdr.tab[u].dev,
			u==0?"6":u==1?"5":"2.4",skip_reason[u]);
	}
	if (bdr.tab[bdr.primary].m && !bdr_table_has_peer(bdr.primary) &&
	    !(bdr.has_pap && !bdr_zero(&bdr.pap[bdr.primary]))) {
		int fb=-1;
		for (int u=0;u<3;u++) {
			if (ready[u] && bdr.tab[u].m && bdr_table_has_peer(u)) {
				fb=u; break;
			}
		}
		if (fb>=0 && fb!=bdr.primary) {
			int prev=bdr.primary;
			bdr.primary=fb;
			bdr_put("RADIO primary=%d GET-only fallback_from=%d\n",bdr.primary,prev);
		}
	}
	if (bdr.primary!=cfg_primary && bdr.tab[bdr.primary].m && bdr_table_has_peer(bdr.primary)) {
		int su=bdr_table_peer_scb_unit(bdr.primary);
		if (su>=0 && su!=bdr.primary && ready[su] && bdr.tab[su].m && bdr_table_has_peer(su)) {
			int prev=bdr.primary;
			bdr.primary=su;
			bdr_put("RADIO primary=%d GET-only fallback_from=%d\n",bdr.primary,prev);
		}
	}
	bdr_anchor(ready,skip_reason);
	int prim=(bdr.primary>=0 && bdr.primary<3) ? bdr.primary : -1;
	if (prim>=0 && ready[prim]) {
		bdr_scan_unit(prim,&bdr.disc[prim]);
		if (!bdr.peer_assoc_mask)
			bdr.peer_assoc_mask=bdr_peer_assoc_mask();
	}
	for (int u=0;u<3;u++) {
		if (u!=prim && ready[u])
			bdr_scan_unit(u,&bdr.disc[u]);
	}
	for (int u=0;u<3;u++) {
		if (!ready[u]) {
			bdr.tab[u].sta.status=skip_reason[u];
			bdr_put("SELECT u=%d expected_id=%d cfg=%s EA=%s via=none status=%s list_scanned=0 list_same_group=0\n",
				u,bdr.tab[u].id,BDR_STR(&bdr.cfg[u]),BDR_STR(&bdr.tab[u].sta.ea),skip_reason[u]);
			bdr_sta_report(u,&bdr.tab[u].sta);
			continue;
		}
		bdr_emit_discover(u,&bdr.disc[u]);
		if (u==prim && !bdr.peer_assoc_mask)
			bdr.peer_assoc_mask=bdr_peer_assoc_mask();
		bdr_sta_report(u,&bdr.tab[u].sta);
		if (!bdr.not_in_mlo[u] && !bdr.tab[u].sta.rc &&
		    (bdr.tab[u].sta.v.flags & WL_STA_ASSOC) &&
		    bdr_confirmed(&bdr.tab[u].sta.ea))
			bdr_bs_data(u,&bdr.tab[u].sta.ea);
	}
	if (!bdr.peer_assoc_mask)
		bdr.peer_assoc_mask=bdr_peer_assoc_mask();
	for (int u=0;u<3;u++) {
		if (ready[u]) continue;
		int in_assoc=bdr.tab[u].id>=0 && bdr.peer_assoc_mask &&
			(bdr.peer_assoc_mask & (1u << bdr.tab[u].id));
		int in_pap=bdr.has_pap && !bdr_zero(&bdr.pap[u]);
		int unassoc_ok=bdr.tab[bdr.primary].m!=NULL && bdr_valid(&bdr.mld) &&
			(!bdr_unit_in_mli(u) ||
			 (bdr.tab[u].id>=0 && bdr.peer_assoc_mask &&
			  !(bdr.peer_assoc_mask & (1u << bdr.tab[u].id))));
		if (in_assoc || in_pap || !unassoc_ok)
			bdr.partial=1;
		else
			bdr.not_in_mlo[u]=1;
	}
	for (int u=0;u<3;u++) bdr_rows(u);
	if (bdr_valid(&bdr.mld)) {
		for (int u=0;u<3;u++) if (ready[u]) bdr_stats(u,&bdr.mld);
		for (int u=0;u<3;u++) {
			struct bdr_station *s=&bdr.tab[u].sta;
			if (!ready[u]) continue;
			if (!bdr_valid(&s->ea) || bdr_eq(&s->ea,&bdr.mld) || !BDR_HAS(&s->v,peer_mld) ||
			    !bdr_eq(&s->v.peer_mld,&bdr.mld) || !(s->v.flags&WL_STA_ASSOC)) continue;
			bdr_stats(bdr.primary,&s->ea);
			if (u!=bdr.primary) bdr_stats(u,&s->ea);
		}
		bdr_tid();
	} else bdr_put("SCB TID_GET skipped=no-anchor\n");
	bdr_put("RADIO done GETs=%u partial=%d\n",bdr.requests,bdr.partial);
	return bdr.partial || ferror(out);
}

static inline int bt10_diag_radio(FILE *out, const unsigned char mld[6], const unsigned char sta[3][6])
{
	return bt10_diag_radio_ex(out, mld, sta, NULL);
}

#undef BDR_SCAN
#undef BDR_HAS
#undef BDR_STR
#endif
