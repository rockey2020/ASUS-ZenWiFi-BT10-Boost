/* Offline impl103, bridge and cfg_server fixtures. No network calls. */
#include <assert.h>
#include <sys/stat.h>
#include <net/if.h>
static unsigned fake_index(const char *name) { return 30u + (unsigned)(name[3]-'0'); }
#define if_nametoindex fake_index
#define BRIDGE "bridge/"
#define ROUTE_PATH "route"
#define BT10_BHD_TEST 1
#include "../asuswrt/release/src/router/rc/bt10_bh_topology.c"

static struct survey s;
static CM_CLIENT_TABLE table;
static struct bh_port ports[BH_PORTS];
static mac_t peers[3], mld;
static int omit,foreign_scb,zero_scb,alias_scb,sta_ambig,untrusted,scb_calls;
static int split_mli,alias_ea,split_bss,bad_aux,local_maps,active,changed_aid;
static int no_stats, no_sta, wrong_sta, duplicate_local;
static int assoc, absent, id_order, stray_wds;
static int skip_assoc, auth_count=-1, auth_reads, aux_aid, aux_denied;
static enum { AUX_NONE, AUX_EXTRA, AUX_SAME, AUX_EA, AUX_AID, AUX_ACTIVE, AUX_ASSOC,
	      AUX_TID, AUX_FOREIGN, AUX_OTHER, AUX_LIMIT } extra_aux;
static int count, clients_on_ap, bad_wds, bad_scb, bad_peer, bad_mask, bad_len, bad_info;
static int fail_bssid=-1, fail_bssid_mask, sta_list, frames, retry_count;
static int shared_scb_id=-1, scb_id_override[3]={-1,-1,-1}, aux_dup_ea;
static int ap_iovar_fail, ap_ioctl_val=1, real_scb_err;
static int wet_val[3], wet_fail;
static char *nv_cfg_group="testgroup", *nv_ob_auto="0", *nv_x_setting="1", *nv_masterip="192.168.1.1";
static char *nv_sta_phy="wl2 wl1 wl0";
static int aux_bss_mismatch_u=-1, aux_stray_mld_u=-1, aux_stray_mode;
static int assoc_fail_u=-1;
static mac_t mac(int n) { mac_t a={{2,1,2,3,4,(unsigned char)n}}; return a; }

int wl_iovar_getint(char *dev, char *key, int *value)
{
	int u = unit(dev);
	assert(u >= 0 && u < 3);
	if (!strcmp(key, "wet_enab") || !strcmp(key, "wet")) {
		if (wet_fail) return -1;
		*value = wet_val[u];
		return 0;
	}
	assert(!strcmp(key, "ap"));
	if (ap_iovar_fail) return -1;
	*value = s.ap[u];
	return 0;
}

char *nvram_get(const char *key)
{
	if (!strcmp(key,"sta_ifnames")) return "wl2 wl1 wl0";
	if (!strcmp(key,"sta_phy_ifnames")) return nv_sta_phy;
	if (!strcmp(key,"mlo_map")) return "wl0";
	if (!strcmp(key,"mld0_ifnames")) return count==3?"wl2 wl0 wl1":"wl1 wl0";
	if (!strcmp(key,"mld0_numlinks")) return count==3?"3":"2";
	if (!strcmp(key,"cfg_group")) return nv_cfg_group;
	if (!strcmp(key,"bt10_ob_auto")) return nv_ob_auto;
	if (!strcmp(key,"x_Setting")) return nv_x_setting;
	if (!strcmp(key,"cfg_masterip")) return nv_masterip;
	return NULL;
}

int wl_ioctl(char *dev, int op, void *out, int size)
{
	int u = is_wds(dev) ? dev[3]-'0' : unit(dev);
	assert(u >= 0 && u < 3);
	switch (op) {
	case WLC_GET_BSSID: if (u == fail_bssid || (fail_bssid_mask & (1 << u))) return -1; assert(size == 6); memcpy(out,&peers[u],6); break;
	case WLC_GET_INSTANCE: *(int *)out=u; break;
	case WLC_GET_AP: *(int *)out=ap_ioctl_val; break;
	case WLC_WDS_GET_REMOTE_HWADDR:
		assert(is_wds(dev));
		memcpy(out, &peers[u], 6);
		if (u==2 && stray_wds) memcpy(out,stray_wds==1 ? &mld : &peers[0],6);
		if (bad_wds) ((uint8 *)out)[5]++;
		break;
	case WLC_GET_ASSOCLIST:
		if (size < 3076) { errno = E2BIG; return -1; }
		assert(*(uint32 *)out >= 512);
		if (u == assoc_fail_u) return -1;
		if (absent & (1 << u)) { *(uint32 *)out=0; break; }
		if (u==1 && skip_assoc) { *(uint32 *)out=0; return skip_assoc<0 ? -1 : 0; }
		if (u == fail_bssid || (fail_bssid_mask & (1 << u))) {
			if (sta_list < 0) return -1;
			*(uint32 *)out=sta_list;
			break;
		}
		if (omit) {
			*(uint32 *)out=sta_ambig ? 2 : 1;
			memcpy((char *)out+4,&peers[u],6);
			memcpy((char *)out+10,&peers[u],6);
			break;
		}
		*(uint32 *)out=clients_on_ap;
		memcpy((char *)out+4,&peers[u],6);
		break;
	default: assert(0);
	}
	return 0;
}

int wl_iovar_getbuf(char *dev, char *name, void *in, int size, void *out, int len)
{
	uint16 hdr[2];
	int bits = (1<<count)-1;
	if (!strcmp(name,"authe_sta_list")) {
		assert(in==NULL && size==0 && len>=100);
		if (unit(dev)!=1) return -1;
		auth_reads++;
		if (auth_count<0) return -1;
		*(uint32 *)out=auth_count;
		memcpy((char *)out+4,&peers[1],6);
		memcpy((char *)out+10,&peers[1],6);
		return 0;
	}
	if (!strcmp(name,"bs_data")) return -1;
	if (!strcmp(name,"sta_info")) {
		sta_info_t *v=out;
		if ((no_sta && unit(dev)==1) || (absent & (1 << unit(dev)))) return -1;
		assert(size == 6 && len >= (int)sizeof(*v));
		v->ver=WL_STA_VER_8; v->len=sizeof(*v); v->ea=peers[unit(dev)];
		v->flags=WL_STA_ASSOC|(untrusted ? 0 : WL_STA_AUTHO)|(no_stats ? 0 : WL_STA_SCBSTATS);
		v->aid=43+changed_aid; v->in=(uint32)s.now;
		if (unit(dev)==1) {
			v->aid+=aux_aid;
			if (aux_denied) v->flags&=~WL_STA_AUTHO;
		}
		v->tx_pkts_total=frames; v->tx_pkts_retries=retry_count;
		if (count>1) v->peer_mld=wrong_sta && unit(dev)==1 ? mac(99) : mld;
		return 0;
	}
	assert(!strcmp(name,"mlo") && unit(dev)>=0);
	memcpy(hdr,in,4);
	if (hdr[0]==WL_MLO_CMD_INFO) {
		wl_mlo_info_v1_t *m=out;
		assert(size==8 && hdr[1]==4);
		m->ver=WL_MLO_INFO_VER_1;
		m->enab=m->mlo_active=1;
		m->num_links=m->no_of_mlo_scb=count;
		m->self_mld_addr=mac(44+(bad_aux && unit(dev)==1)+(aux_bss_mismatch_u==unit(dev)?7:0));
		m->len=offsetof(wl_mlo_info_v1_t,msi)+count*sizeof(*m->msi)-bad_len;
		assert(m->len < len);
		for (int i=0;i<count;i++) {
			wl_mlo_link_info_v1_t *l=&m->mli[i];
			wl_mlo_scb_info_v1_t *r=&m->msi[count-i-1];
			l->wlc_unit=i;
			l->link_id=bad_info ? 0 : id_order ? i : count-i-1;
			if (id_order==2 && i) l->link_id=3-i;
			l->link_addr=mac(duplicate_local ? 100 : 100+i);
			l->mode=s.re ? WL_MLO_LINK_MODE_STA : WL_MLO_LINK_MODE_AP;
			r->scb_link_id=scb_id_override[i]>=0 ? scb_id_override[i] :
				shared_scb_id>=0 ? shared_scb_id : l->link_id;
			r->ea=peers[i];
			r->peer_mld_addr=bad_peer && i==1 ? mac(99) : mld;
			r->aid=43;
			r->assoc_linkid_bmp=local_maps ? 1 << l->link_id : (assoc ?: bits);
			r->active_link_map=local_maps ? 1 << l->link_id : (active ?: bits)-bad_mask;
			if (alias_ea) r->peer_mld_addr=r->ea;
			if (extra_aux==AUX_EXTRA && unit(dev)==1 && i==2)
				r->assoc_linkid_bmp=r->active_link_map=7;
			else if (extra_aux>=AUX_SAME && unit(dev)==1 && i==0) {
				if (extra_aux==AUX_EA || extra_aux==AUX_OTHER) r->ea=mac(91);
				if (extra_aux==AUX_AID) r->aid++;
				if (extra_aux==AUX_ACTIVE) r->active_link_map=1;
				if (extra_aux==AUX_ASSOC) r->assoc_linkid_bmp=7;
				if (extra_aux==AUX_TID) r->ttlm[0]=0xf0;
				if (extra_aux==AUX_FOREIGN || extra_aux==AUX_OTHER) r->peer_mld_addr=mac(92);
			} else if ((omit & (1 << i)) || (split_bss && i!=unit(dev))) memset(r,0,sizeof(*r));
		}
		if (aux_stray_mld_u == unit(dev)) {
			wl_mlo_scb_info_v1_t stray = {0};
			stray.scb_link_id = unit(dev);
			if (aux_stray_mode == 1) {
				/* Foreign M_other peer_mld_addr on standby STA wl2 */
				stray.ea = mac(95);
				stray.peer_mld_addr = mac(96);
			} else if (aux_stray_mode == 2) {
				/* Primary link EA alias collision in aux->msi */
				stray.ea = peers[0];
				stray.peer_mld_addr = mac(97);
			} else if (aux_stray_mode == 3) {
				/* Later member link EA (wl2) collision on earlier non-member wl1 */
				stray.ea = peers[2];
				stray.peer_mld_addr = mac(97);
			} else if (aux_stray_mode == 4) {
				/* STA non-zero broadcast EA with zero peer_mld_addr */
				memset(&stray.ea, 0xff, 6);
			} else if (aux_stray_mode == 5) {
				/* STA zero EA with non-zero multicast peer_mld_addr */
				static const unsigned char mc[6] = {0x01, 0x00, 0x5e, 0x00, 0x00, 0x01};
				memcpy(&stray.peer_mld_addr, mc, 6);
			} else {
				stray.ea = peers[unit(dev)];
				stray.peer_mld_addr = mld;
			}
			stray.aid = 43;
			stray.assoc_linkid_bmp = 7;
			stray.active_link_map = 7;
			m->no_of_mlo_scb = 1;
			m->len = offsetof(wl_mlo_info_v1_t, msi) + sizeof(*m->msi);
			m->msi[0] = stray;
		}
		if (aux_dup_ea && unit(dev)==1) {
			wl_mlo_scb_info_v1_t dup = m->msi[count-1-1];
			dup.ea = mac(88);
			m->msi[m->no_of_mlo_scb++] = dup;
			m->len = offsetof(wl_mlo_info_v1_t,msi)+m->no_of_mlo_scb*sizeof(*m->msi);
		}
		if (split_mli) {
			m->mli[0]=m->mli[unit(dev)];
			m->msi[0]=m->msi[count-unit(dev)-1];
			m->num_links=m->no_of_mlo_scb=1;
			m->len=offsetof(wl_mlo_info_v1_t,msi)+sizeof(*m->msi);
		}
	} else {
		wl_scb_mlo_stats_v2_t *v=out;
		assert(hdr[0]==WL_MLO_CMD_SCB_STATS && size==12 && hdr[1]==6);
		if (real_scb_err) {
			if (unit(dev) != 0) { errno = EOPNOTSUPP; return -EOPNOTSUPP; }
			if (!same((char *)in+4, &mld)) { errno = EFAULT; return -EFAULT; }
		}
		if (no_stats) return -1;
		scb_calls++;
		assert(same((char *)in+4,&mld) || same((char *)in+4,&peers[0]) ||
		       same((char *)in+4,&peers[1]) || same((char *)in+4,&peers[2]));
		v->ver=WL_SCB_MLO_STATS_VER_2; v->len=sizeof(*v);
		v->mld_addr=foreign_scb && scb_calls==1 ? mac(77) : alias_scb ? peers[0] : mld;
		if (zero_scb) memset(&v->mld_addr,0,6);
		v->active_link_bmp=(active ?: bits)-bad_scb;
	}
	return 0;
}

static void init(int re, int links)
{
	memset(&s,0,sizeof(s));
	memset(&table,0,sizeof(table));
	s.re=re; s.now=1000; s.primary=0;
	s.lan=0xc0a80101+re; s.mask=0xffffff00; s.gateway=0xc0a80101;
	count=links; mld=mac(4); clients_on_ap=1;
	table.count=2;
	for (int i=0;i<3;i++) {
		mac_t id=mac(30+i);
		peers[i]=mac(i+10);
		s.ap[i]=!re || i>=links;
		snprintf(s.wl[i].dev,sizeof(s.wl[i].dev),"wl%d",i);
		s.wl[i].unit=i; s.wl[i].idx=20+i; s.wl[i].brport=10+i;
		table.ipAddr[i][0]=192;table.ipAddr[i][1]=168;
		table.ipAddr[i][2]=1;table.ipAddr[i][3]=1+i;
		table.level[i]=i; table.reportStartTime[i]=990;
		table.activePath[i]=links>1 ? 512 : 128;
		memcpy(table.realMacAddr[i],&id,6);
		memcpy(table.macAddr[i],&id,6);
	}
	memcpy(table.sta6g[1],&peers[0],6);
	memcpy(table.sta5g[1],&peers[1],6);
	memcpy(table.sta2g[1],&peers[2],6);
}

static void fdb(int i, int port)
{
	struct __fdb_entry row = {.port_no=port,.port_hi=port>>8};
	FILE *fp=fopen(BRIDGE "brforward","wb");
	memcpy(row.mac_addr,table.macAddr[i],6);
	assert(fp && fwrite(&row,sizeof(row),1,fp)==1);
	fclose(fp);
}
static void write_num(const char *name, int num)
{
	FILE *fp=fopen(name,"w");
	assert(fp && fprintf(fp,"0x%x\n",num)>0); fclose(fp);
}
static int discover(void) { return resolve(s,&table,ports,BH_PORTS); }

/* One exclusive, correctly learned WDS, even with other AP clients.
 * The .7 combination of a 3-link local MLI, one peer record and a
 * mismatched SCB must not be mistaken for evidence of all three links. */
static void recovery(void)
{
	init(0,3); fdb(1,261);
	memset(table.sta2g[1],0,6);
	assert(discover()==1 && ports[0].filled==4 && ports[0].age[2]==1000);
	memset(table.sta5g[1],0,6);
	assert(discover()==1 && ports[0].filled==6 && ports[0].active_mask==7);
	omit=6;
	scb_calls=0; foreign_scb=1;
	assert(!discover() && scb_calls>1 && observer_count==1 &&
	       !strcmp(observers[0].observe,"mlo") && !strcmp(observers[0].detail,"scb_peer"));
	foreign_scb=0;
	no_sta=1;
	assert(!discover() && observer_count==1);
	no_sta=0;
	zero_scb=1;
	assert(discover()==1 && ports[0].filled==6 && !strcmp(ports[0].dev,"wds0.1"));
	zero_scb=0; alias_scb=1;
	assert(discover()==1);
	alias_scb=0; untrusted=1;
	assert(!discover() && !strcmp(observers[0].detail,"sta_unverified"));
	untrusted=0; sta_ambig=1;
	assert(!discover() && !strcmp(observers[0].detail,"sta_ambiguous"));
	sta_ambig=0; active=4;
	assert(!discover());
	active=0; wrong_sta=1;
	assert(!discover());
	wrong_sta=0;
	memset(table.sta6g[1],0,6);
	assert(discover()==1 && ports[0].filled==7);
	fdb(1,11);
	assert(!discover() && !strcmp(observers[0].detail,"cfg_missing"));
	fdb(1,261);
	memcpy(table.sta5g[1],&peers[0],6);
	assert(!discover());
	memset(table.sta5g[1],0,6);
	table.count=3;
	memcpy(table.sta6g[2],&peers[1],6);
	assert(!discover() && !strcmp(observers[0].observe,"ambiguous"));
	table.count=2;
	init(0,3);
	assert(discover()==1 && ports[0].filled==6);
	omit=0;
	assert(discover()==1 && !ports[0].filled);
	untrusted=1;
	assert(!discover() && !strcmp(observers[0].detail,"sta_unauthorized"));
	untrusted=0;
	no_sta=1;
	assert(!discover() && !strcmp(observers[0].detail,"sta_unverified"));
	no_sta=0;
	memcpy(table.sta2g[1],table.sta5g[1],6);
	assert(!discover() && !strcmp(observers[0].detail,"cfg_conflict"));
	init(0,3);
	puts("PASS .7 SCB conflict and MSI replay, missing cfg, unique WDS anchor, ambiguity and full refusal");
}

/* A list entry is only a candidate, never a substitute for an authorized
 * station with matching MLD and AID. Missing MSI does not create a TID. */
static void supplemental(void)
{
	int n;
	init(0,3); fdb(1,261);
	memset(table.sta2g[1],0,6);
	memset(table.sta5g[1],0,6);
	id_order=1; assoc=active=3; omit=6; absent=4;
	zero_scb=1; skip_assoc=1;
	auth_count=0;
	assert(!discover() && !strcmp(observers[0].detail,"msi_missing"));
	skip_assoc=auth_count=-1;
	assert(!discover()); /* Neither list readable. */
	auth_reads=0; auth_count=1;
	n=discover();
	assert(n==1 && auth_reads==1 && ports[0].filled==2 && ports[0].active_mask==3 &&
	       ports[0].aid[1]==43 && !ports[0].aid[2] && !strcmp(ports[0].dev,"wds0.1"));
	skip_assoc=1;
	assert(discover()==1 && ports[0].filled==2);
	aux_aid=1; assert(!discover()); aux_aid=0;
	aux_denied=1; assert(!discover()); aux_denied=0;
	wrong_sta=1; assert(!discover()); wrong_sta=0;
	no_sta=1; assert(!discover()); no_sta=0;
	auth_count=16; assert(!discover());
	auth_count=2; assert(!discover());
	/* An ambiguous first list cannot be overridden by a clean second list. */
	auth_count=1; skip_assoc=0; sta_ambig=1; auth_reads=0;
	assert(!discover() && !auth_reads);
	sta_ambig=0; auth_count=-1;
	assert(discover()==1 && ports[0].filled==2);
	zero_scb=0; no_stats=1;
	assert(discover()==1 && ports[0].filled==2);
	no_stats=0;
	absent=0;
	assert(!discover() && !strcmp(observers[0].detail,"bitmap")); /* extra same-MLD STA */
	omit=0;
	assert(!discover() && !strcmp(observers[0].detail,"bitmap")); /* extra MSI */
	active=assoc=id_order=0;
	puts("PASS missing MSI, fallback list, independent STA checks and contradictory third member");
}

/* The AP advertises three MLI entries. Only IDs 0 and 1 belong to this
 * peer. The fixture supplies a forwarding WDS with an exact FDB hit. */
static void negotiated(void)
{
	int down, up, wrong;
	init(0,3); fdb(1,261);
	id_order=1;
	assoc=active=3;
	memset(table.sta2g[1],0,6);
	omit=absent=6; zero_scb=1;
	memset(table.sta5g[1],0,6);
	assert(!discover() && observer_count==1 && !strcmp(observers[0].observe,"mlo"));
	fprintf(stderr,"CAP missing 5G MSI+STA+cfg, SCB zero: no outlet (%s)\n",observers[0].detail);
	memcpy(table.sta5g[1],&peers[1],6);
	assert(!discover() && observer_count==1 && !strcmp(observers[0].observe,"mlo"));
	fprintf(stderr,"CAP missing 5G MSI+STA, stale cfg, SCB zero: no outlet (%s)\n",observers[0].detail);
	omit=absent=4; zero_scb=0;
	scb_calls=0; foreign_scb=1;
	assert(!discover() && observer_count==1 && !strcmp(observers[0].detail,"scb_peer"));
	foreign_scb=0;
	wrong_sta=1; assert(!discover()); wrong_sta=0;
	bad_scb=1; assert(!discover()); bad_scb=0;
	untrusted=1; assert(!discover()); untrusted=0;
	fprintf(stderr,"CAP foreign SCB, different STA MLD, conflicting active mask, unauthorized STA: refused\n");
	down=discover();
	fprintf(stderr,"CAP local=07 assoc=03 active=03 cfg=03 WDS/FDB=261: outlets=%d detail=%s\n",
	        down,observer_count && observers[0].detail ? observers[0].detail : "-");
	if (down)
		assert(down==1 && ports[0].down && !strcmp(ports[0].dev,"wds0.1") &&
		       ports[0].links==2 && ports[0].active_mask==3 && !ports[0].filled &&
		       !ports[0].aid[2] && !strcmp(ports[0].group,"d02010203041f-020102030404-3"));
	memcpy(table.sta2g[1],&peers[2],6);
	assert(!discover()); /* Nonempty cfg outside the negotiated set. */
	memset(table.sta2g[1],0,6);
	fdb(1,10); assert(!discover()); fdb(1,261);
	init(1,3); fail_bssid=2; s.wl[2].idx=0;
	up=discover();
	fprintf(stderr,"RE local=07 assoc=03 active=03 BSSIDs=03: outlets=%d\n",up);
	assert(down==1 && up==2);
	assert(!ports[0].down && ports[0].links==2 && ports[0].active_mask==3 &&
	       !strcmp(ports[0].group,"u02010203040a-020102030404-3") &&
	       ports[0].index==20 && ports[1].index==21);
	untrusted=1; assert(discover()==2); untrusted=0; /* STA-mode AUTHO */
	s.wl[2].idx=22; assert(!discover()); s.wl[2].idx=0;
	fail_bssid=-1; assert(!discover()); /* unexpected third BSSID */
	fail_bssid=2;
	s.wl[1].idx=0;
	assert(discover()==1 && ports[0].links==2 && ports[0].members[0]==20);
	fail_bssid=-1;
	/* wl1's reply must not add the excluded wl2 or contradict the
	 * primary. Repeating an identical MSI across replies is valid. */
	init(0,3); fdb(1,261);
	memset(table.sta2g[1],0,6);
	split_bss=1;
	int outlets[AUX_LIMIT];
	for (extra_aux=AUX_EXTRA; extra_aux<AUX_LIMIT; extra_aux++)
		outlets[extra_aux]=discover();
	fprintf(stderr,"CAP aux MSI extra/same/EA/AID/active/assoc/TID/foreign/other: %d/%d/%d/%d/%d/%d/%d/%d/%d\n",
	        outlets[AUX_EXTRA],outlets[AUX_SAME],outlets[AUX_EA],outlets[AUX_AID],
	        outlets[AUX_ACTIVE],outlets[AUX_ASSOC],outlets[AUX_TID],outlets[AUX_FOREIGN],outlets[AUX_OTHER]);
	for (int i=AUX_EXTRA; i<AUX_LIMIT; i++)
		assert(outlets[i]==(i==AUX_SAME || i==AUX_OTHER));
	split_bss=0; extra_aux=AUX_NONE;
	/* A second forwarding WDS claiming this MLD or one of its EAs
	 * on the excluded radio contradicts an exclusive aggregate. */
	assert(!mkdir("bridge/brif/wds2.1",0700));
	write_num("bridge/brif/wds2.1/state",3);
	write_num("bridge/brif/wds2.1/port_no",263);
	assert(discover()==1); /* Unrelated WDS. */
	stray_wds=1; down=discover();
	stray_wds=2; wrong=discover();
	fprintf(stderr,"CAP excluded WDS claims MLD / member EA: outlets=%d / %d\n",down,wrong);
	assert(!down && !wrong && !strcmp(observers[0].observe,"wds"));
	stray_wds=0;
	write_num("bridge/brif/wds2.1/state",2);
	/* A single WDS persists while the peer's negotiated set changes.
	 * IDs 0,1 now refer to units 0,2. Group keys must change as well. */
	init(0,3); fdb(1,261);
	id_order=2; absent=omit=2;
	memset(table.sta5g[1],0,6);
	assert(discover()==1 && ports[0].links==2 && ports[0].active_mask==5 &&
	       !strcmp(ports[0].group,"d02010203041f-020102030404-5") &&
	       !ports[0].aid[1] && ports[0].aid[2]==43 && !ports[0].filled);
	absent=omit=0;
	assoc=active=7;
	memcpy(table.sta5g[1],&peers[1],6);
	assert(discover()==1 && ports[0].links==3 && ports[0].active_mask==7 &&
	       !strcmp(ports[0].group,"d02010203041f-020102030404-7"));
	/* The peer rejoined all three radios. A secondary claiming that
	 * the primary belongs to another MLD must still block shaping. */
	split_bss=1;
	extra_aux=AUX_SAME;
	down=discover();
	extra_aux=AUX_FOREIGN;
	wrong=discover();
	fprintf(stderr,"CAP full group secondary same / foreign: outlets=%d / %d\n",down,wrong);
	assert(down==1 && !wrong);
	split_bss=0; extra_aux=AUX_NONE;
	/* A full group with non-contiguous IDs is not an association subset. */
	init(1,2);
	assoc=active=5;
	assert(discover()==2 && ports[0].links==2 && ports[0].active_mask==3);
	active=assoc=id_order=0;
	puts("PASS negotiated dual-link AP/STA, group transitions, sparse IDs, idle and conflicting members");
}

int main(void)
{
	assert(bt10_mlo_units("wl2 wl0",2)==5 && bt10_mlo_units(" wl1  wl2 ",2)==6);
	assert(!bt10_mlo_units("wl0 wl0 wl1",2) && !bt10_mlo_units("wl0 wl1.1",2));
	assert(!bt10_mlo_units(NULL,2) && !bt10_mlo_units("wl2 wl1 wl0",2));
	assert(!mkdir("bridge",0700) && !mkdir("bridge/brif",0700));
	assert(!is_wds("br0") && !is_wds("eth0") && !is_wds("wds0.") && !is_wds("wds1/2"));
	for(int i=1;i<=3;i++) {
		init(1,i);
		assert(discover()==i);
		assert(ports[0].aid[0]==43 && ports[0].age[0]==1000);
		untrusted=1; assert(discover()==i); untrusted=0; /* STA-mode AUTHO not required */
		for (int j=0;j<i;j++)
			assert(ports[j].index==20u+j && !ports[j].down &&
			    ports[j].links==(unsigned)i && !strcmp(ports[j].peer,"192.168.1.1") &&
			    !strcmp(ports[j].group,ports[0].group));
		if (i>1) assert(!resolve(s,NULL,ports,i-1));
		s.wl[1].idx=s.wl[2].idx=0;
		assert(discover()==1 && ports[0].links==(unsigned)i);
	}
	duplicate_local=1; assert(!discover()); duplicate_local=0;
	bad_peer=1; assert(!discover()); bad_peer=0;
	bad_mask=1; assert(!discover()); bad_mask=0;
	bad_scb=1; assert(!discover()); bad_scb=0;
	bad_info=1; assert(!discover()); bad_info=0;
	bad_len=1; assert(!discover()); bad_len=0;
	s.primary=-1; assert(!discover()); s.primary=0;
	s.gateway=0x08080808; assert(!discover());
	init(1,2);
	no_stats=1;
	assert(discover()==2 && ports[0].retry==-1 && ports[1].retry==-1);
	no_sta=1; assert(!discover()); no_sta=0;
	wrong_sta=1; assert(!discover()); wrong_sta=0;
	bad_mask=1; assert(!discover()); bad_mask=0;
	no_stats=0;
	split_bss=1; local_maps=1;
	assert(discover()==2 && ports[0].active_mask==3);
	alias_ea=split_mli=1;
	assert(discover()==2 && !strcmp(ports[0].group,"u02010203040a-020102030404-3"));
	bad_aux=1; assert(!discover()); bad_aux=0;
	alias_ea=split_mli=0;
	changed_aid=1; assert(!discover()); changed_aid=0;
	local_maps=0;
	active=1; assert(discover()==1 && ports[0].active_mask==2 && ports[0].index==21);
	no_stats=1; assert(!discover()); no_stats=0;
	split_bss=active=0;
	init(1,1); s.wl[0].idx=0; assert(!discover());
	assert(unit("br0")==-1 && unit("eth0")==-1 && unit("wl0.1")==-1);
	puts("PASS RE single, two/three-link MLO, one aggregate egress, mismatch and route rejection");

	init(1,1);
	s.ap[1]=0; s.wl[1].idx=0; fail_bssid=1; sta_list=0;
	assert(discover()==1 && ports[0].retry==-1);
	frames=80; retry_count=20; s.now+=2;
	assert(discover()==1 && ports[0].retry==20);
	frames=2; retry_count=0; s.now+=2;
	assert(discover()==1 && ports[0].retry==-1);
	sta_list=1; assert(!discover());
	sta_list=-1; assert(!discover());
	sta_list=0; s.wl[1].idx=21; assert(!discover());
	fail_bssid=0; assert(!discover()); fail_bssid=-1;
	init(1,2);
	s.wl[1].idx=0;
	assert(discover()==1);
	frames+=80; retry_count+=20; s.now+=2;
	assert(discover()==1 && ports[0].retry==-1);
	{
		struct candidate items[3]={0};
		items[0].port=ports[0];
		items[1].port=items[0].port;
		items[2].port=items[0].port;
		strcpy(items[1].port.group,"node2");
		strcpy(items[2].port.group,"node2");
		items[2].port.index++;
		strcpy(items[2].port.dev,"wl1");
		assert(!publish(&s,items,3,ports,1));
		assert(!publish(&s,items,3,ports,BH_PORTS));
	}
	puts("PASS idle STA requires proof, per-peer retry deltas, counter reset, aggregate unknown and ambiguous groups");

	init(0,1); fdb(1,10);
	untrusted=1; assert(!discover() && !strcmp(observers[0].detail,"sta_unauthorized")); untrusted=0;
	assert(discover()==1 && ports[0].down && !strcmp(ports[0].peer,"192.168.1.2"));
	clients_on_ap=2; assert(!discover());
	assert(observer_count==1 && !strcmp(observers[0].observe,"shared"));
	assert(append_observers(ports,0,BH_PORTS)==1 && !ports[0].index &&
	    !strcmp(ports[0].group,"02010203041f") && !strcmp(ports[0].peer,"192.168.1.2"));
	assert(!append_observers(ports,0,0));
	clients_on_ap=1;
	table.reportStartTime[1]=910; assert(!discover() && !observer_count); table.reportStartTime[1]=990;
	table.activePath[1]=1; assert(!discover()); table.activePath[1]=128;
	table.level[1]=2; assert(!discover()); table.level[1]=1;
	table.ipAddr[1][0]=8; assert(!discover()); table.ipAddr[1][0]=192;
	fdb(1,12); assert(!discover());
	init(0,3); fdb(1,10);
	assert(discover()==3 && ports[1].down && ports[1].links==3);
	assert(append_observers(ports,3,BH_PORTS)==3);
	active=4; assert(discover()==1 && ports[0].active_mask==1 && ports[0].index==20);
	no_sta=1; assert(!discover()); no_sta=0;
	active=0;
	no_stats=1;
	assert(discover()==3 && ports[1].down && ports[1].retry==-1);
	wrong_sta=1; assert(!discover()); wrong_sta=no_stats=0;
	assert(!resolve(s,&table,ports,2));
	clients_on_ap=2; assert(!discover());
	assert(!mkdir("bridge/brif/wds0.1",0700));
	write_num("bridge/brif/wds0.1/state",3);
	write_num("bridge/brif/wds0.1/port_no",261);
	fdb(1,261);
	assert(discover()==1 && !strcmp(ports[0].dev,"wds0.1") && ports[0].links==3);
	split_bss=local_maps=1;
	assert(discover()==1 && ports[0].active_mask==7);
	split_mli=1; assert(discover()==1 && ports[0].active_mask==7);
	split_mli=0;
	bad_aux=1; assert(!discover() && observer_count==1 && !strcmp(observers[0].observe,"mlo"));
	bad_aux=local_maps=0;
	active=1;
	assert(discover()==1 && ports[0].active_mask==4 && ports[0].links==3);
	no_stats=1; assert(!discover()); no_stats=0;
	split_bss=active=0;
	table.macAddr[1][5]++;
	assert(discover()==1); /* management FDB plus a unique WDS */
	{
		struct __fdb_entry other={.port_no=10};
		memcpy(other.mac_addr,table.macAddr[1],6);
		FILE *fp=fopen(BRIDGE "brforward","ab");
		assert(fp && fwrite(&other,sizeof(other),1,fp)==1 && !fclose(fp));
		assert(!discover() && !strcmp(observers[0].observe,"fdb"));
	}
	table.macAddr[1][5]--;
	fdb(1,261);
	recovery();
	negotiated();
	supplemental();
	init(0,3); fdb(1,261);
	puts("PASS topology cross-BSS, station-only witnesses, active subsets, WDS and observation-only fallback");
	bad_wds=1; assert(!discover()); bad_wds=0;
	write_num("bridge/brif/wds0.1/state",2); assert(!discover());
	write_num("bridge/brif/wds0.1/state",3);
	init(1,1); table.count=3; s.primary=-1;
	memcpy(table.sta6g[2],table.sta6g[1],6); memset(table.sta6g[1],0,6);
	fdb(2,261);
	assert(discover()==1 && ports[0].down && !strcmp(ports[0].peer,"192.168.1.3"));
	puts("PASS CAP/relay direct nodes, unique AP and WDS, offline, shared AP, FDB and capacity guards");

	/* Real impl103 BT10 CAP + RE APSTA scenarios: per-BSS MSI with
	 * scb_link_id=0 across all 3 radios, SCB_STATS mld_addr=0 on wl0 &
	 * -EOPNOTSUPP on wl1/wl2, -EFAULT on aux EAs, and RE "ap"=0 vs WLC_GET_AP=1. */
	init(0,3); fdb(1,261);
	id_order=1; split_bss=1; shared_scb_id=0; zero_scb=1; real_scb_err=1;
	mld=peers[0];
	assert(discover()==1 && ports[0].down && !strcmp(ports[0].dev,"wds0.1") &&
	       ports[0].links==3 && ports[0].active_mask==7 && !ports[0].filled);
	/* Mixed scb_link_id (0,0,1) and duplicate EA in aux must be rejected. */
	scb_id_override[2]=1;
	assert(!discover() && !strcmp(observers[0].detail,"msi_conflict"));
	scb_id_override[2]=-1;
	aux_dup_ea=1;
	assert(!discover() && !strcmp(observers[0].detail,"msi_conflict"));
	aux_dup_ea=0;
	aux_aid=1;
	assert(!discover());
	aux_aid=0;

	/* RE APSTA: WLC_GET_AP returns 1, per-BSS "ap" iovar returns 0. */
	init(1,3);
	id_order=1; split_bss=1; shared_scb_id=0; zero_scb=1; real_scb_err=1;
	mld=peers[0];
	s.wl[1].idx=s.wl[2].idx=0;
	for (int i=0;i<3;i++) {
		int ap=-1;
		assert(!wl_iovar_getint(s.wl[i].dev,"ap",&ap) && ap==0);
		int ioctl_ap=-1;
		assert(!wl_ioctl(s.wl[i].dev,WLC_GET_AP,&ioctl_ap,sizeof(ioctl_ap)) && ioctl_ap==1);
	}
	assert(discover()==1 && !ports[0].down && !strcmp(ports[0].dev,"wl0") &&
	       ports[0].links==3 && ports[0].active_mask==7);
	/* Fallback to WLC_GET_AP when "ap" iovar returns unsupported. */
	ap_iovar_fail=1; ap_ioctl_val=0;
	{
		int ap=-1;
		assert(wl_iovar_getint("wl0","ap",&ap)!=0);
		assert(!wl_ioctl("wl0",WLC_GET_AP,&ap,sizeof(ap)) && ap==0);
	}
	ap_iovar_fail=0; ap_ioctl_val=1;
	id_order=split_bss=zero_scb=real_scb_err=0; shared_scb_id=-1;
	puts("PASS impl103 CAP/RE tri-band scb_link_id=0, RE APSTA ap iovar, WLC_GET_ASSOCLIST>=3076 and guards");

	/* Stage 2B 12-case matrix: CAP/RE x (3-of-3, 2-of-3 with static sta2g +
	 * pap=0/rssi=0 + RE bss_mismatch, 1-of-3 MLO, wired activePath/FDB,
	 * onboarding backoff, multi-default-route VPN min-metric + 3-tier peer IP,
	 * real conflict interceptions). */
	{
		/* 1. CAP 2-of-3 MLO with static sta2g placeholder (pap2g=0, rssi2g=0) -> PASS! */
		init(0, 3); fdb(1, 261);
		id_order = 1; assoc = active = 3; omit = absent = 4; split_bss = 1;
		shared_scb_id = 0; zero_scb = 1; real_scb_err = 1; mld = peers[0];
		{
			mac_t ap0 = mac(100), ap1 = mac(101);
			memcpy(table.pap6g[1], &ap0, 6); table.rssi6g[1] = -53;
			memcpy(table.pap5g[1], &ap1, 6); table.rssi5g[1] = -38;
			memset(table.pap2g[1], 0, 6);    table.rssi2g[1] = 0;
			/* table.sta2g[1] stays non-zero static placeholder! */
		}
		assert(discover() == 1 && ports[0].down && !strcmp(ports[0].dev, "wds0.1") &&
		       ports[0].links == 2 && ports[0].active_mask == 3);

		/* 2. CAP real conflict: !unicast(pap2g) && rssi2g != 0 -> MUST reject cfg_conflict! */
		table.rssi2g[1] = -60;
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "cfg_conflict"));
		table.rssi2g[1] = 0;

		/* 3. CAP real conflict: pap6g != link_addr -> MUST reject cfg_conflict! */
		table.pap6g[1][5] ^= 0x01;
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "cfg_conflict"));
		table.pap6g[1][5] ^= 0x01;

		/* 4. CAP real conflict: claimed non-member pap2g != 0 while assoc=3 -> cfg_conflict! */
		{
			mac_t ap2 = mac(102);
			memcpy(table.pap2g[1], &ap2, 6);
			assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "cfg_conflict"));
			memset(table.pap2g[1], 0, 6);
		}

		/* 5. CAP 1-of-3 MLO (only 6G associated, pap5g/pap2g=0, rssi=0) -> PASS via min_links=1! */
		assoc = active = 1; omit = absent = 6;
		memset(table.pap5g[1], 0, 6); table.rssi5g[1] = 0;
		assert(discover() == 1 && ports[0].down && ports[0].links == 1 && ports[0].active_mask == 1);

		/* 6. CAP wired activePath==1 -> excluded cleanly. */
		table.activePath[1] = 1;
		assert(!discover());
		table.activePath[1] = 512;

		/* 7. RE 2-of-3 MLO with unassociated wl2 returning bss_mismatch -> PASS! */
		init(1, 3);
		id_order = 1; assoc = active = 3; omit = absent = 4; split_bss = 1;
		shared_scb_id = 0; zero_scb = 1; real_scb_err = 1; mld = peers[0];
		fail_bssid = 2; sta_list = 0; s.wl[1].idx = 0; s.wl[2].idx = 0;
		aux_bss_mismatch_u = 2;
		assert(discover() == 1 && !ports[0].down && !strcmp(ports[0].dev, "wl0") &&
		       ports[0].links == 2 && ports[0].active_mask == 3);

		/* 8. RE bss_mismatch aux with STRAY peer_mld row -> MUST reject msi_conflict! */
		aux_stray_mld_u = 2;
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "msi_conflict"));
		aux_stray_mld_u = -1;
		aux_bss_mismatch_u = -1;

		/* 9. RE 1-of-3 MLO (only wl0 associated, wl1/wl2 unassociated STAs) + dynamic primary selection! */
		assoc = active = 1; omit = absent = 6;
		s.primary = -1; s.auto_primary = 1;
		s.ap[0] = s.ap[1] = s.ap[2] = 0;
		fail_bssid = -1; fail_bssid_mask = 6; sta_list = 0;
		assert(discover() == 1 && !ports[0].down && !strcmp(ports[0].dev, "wl0") &&
		       ports[0].links == 1 && ports[0].active_mask == 1);
		fail_bssid_mask = 0;

		/* 10. RE wired exclusion (activePath==1 and FDB non-wireless port) -> uplink reason=wired! */
		init(1, 3);
		table.activePath[1] = 1;
		assert(!discover() && observer_count == 1 && !observers[0].down &&
		       !strcmp(observers[0].observe, "wired"));
		table.activePath[1] = 512;
		assert(!mkdir("bridge/brif/eth1", 0700));
		write_num("bridge/brif/eth1/state", 3);
		write_num("bridge/brif/eth1/port_no", 5);
		fdb(0, 5);
		assert(!discover() && observer_count == 1 && !observers[0].down &&
		       !strcmp(observers[0].observe, "wired") && !strcmp(observers[0].dev, "eth1"));
		write_num("bridge/brif/eth1/state", 2);

		/* 11. RE onboarding backoff (bt10_ob_auto=1, x_Setting=0, empty cfg_group) -> uplink reason=onboarding! */
		nv_ob_auto = "1";
		assert(!discover() && observer_count == 1 && !observers[0].down &&
		       !strcmp(observers[0].observe, "onboarding"));
		nv_ob_auto = "0"; nv_x_setting = "0";
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].observe, "onboarding"));
		nv_x_setting = "1"; nv_cfg_group = "";
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].observe, "onboarding"));
		nv_cfg_group = "testgroup";

		/* 12. RE 3-tier peer IP fallback: CM_CLIENT_TABLE -> /proc/net/route min-metric (ignoring VPN) -> cfg_masterip! */
		init(1, 3);
		s.gateway = 0;
		id_order = 1; assoc = active = 7; omit = absent = 0; split_bss = 0;
		shared_scb_id = -1; zero_scb = 0; real_scb_err = 0;
		/* Tier 1: CM_CLIENT_TABLE parent IP (192.168.1.1) */
		assert(discover() == 3 && !strcmp(ports[0].peer, "192.168.1.1"));
		/* Tier 2: /proc/net/route br0 min-metric (ignores tun0 metric=0 & higher-metric br0) */
		{
			FILE *rf = fopen(ROUTE_PATH, "w");
			assert(rf);
			fputs("Iface\tDestination\tGateway\tFlags\tRefCnt\tUse\tMetric\tMask\n"
			      "tun0\t00000000\t0100080A\t0003\t0\t0\t0\t00000000\n"
			      "br0\t00000000\tFE01A8C0\t0003\t0\t0\t100\t00000000\n"
			      "br0\t00000000\t0501A8C0\t0003\t0\t0\t10\t00000000\n", rf);
			fclose(rf);
		}
		s.gateway = 0;
		assert(resolve(s, NULL, ports, BH_PORTS) == 3 && !strcmp(ports[0].peer, "192.168.1.5"));
		/* Tier 3: cfg_masterip fallback when route has no br0 default */
		unlink(ROUTE_PATH);
		nv_masterip = "192.168.1.9";
		s.gateway = 0;
		assert(resolve(s, NULL, ports, BH_PORTS) == 3 && !strcmp(ports[0].peer, "192.168.1.9"));
		/* Non-LAN cfg_masterip rejected with uplink reason=no_peer_ip */
		nv_masterip = "8.8.8.8";
		s.gateway = 0;
		assert(!resolve(s, NULL, ports, BH_PORTS) && observer_count == 1 &&
		       !observers[0].down && !strcmp(observers[0].observe, "no_peer_ip"));
		nv_masterip = "192.168.1.1";
		id_order = assoc = active = omit = absent = split_bss = 0;
		puts("PASS Stage 2B 12-case matrix: CAP 2-of-3/1-of-3 static placeholder, conflicts, RE bss_mismatch, wired, onboarding, 3-tier peer IP + VPN route");

		/* R1-BE adversarial regressions ([P1-3], [P2-6], [P2-8]):
		 * 1) STA non-member bss_mismatch with foreign M_other peer_mld_addr -> msi_conflict
		 * 2) AP & STA non-member bss_mismatch with primary EA alias collision -> msi_conflict
		 * 3) AP non-member bss_mismatch with bt10_mlo_unique_sta no_list -> sta_ambiguous
		 * 4) CAP malformed multicast pap2g=ff:ff:ff:ff:ff:ff + empty sta2g + all rssi=0 -> cfg_conflict
		 * 5) RE activePath==1 macAddr[0] FDB miss falls back to realMacAddr[0], and dpsta precedes wired
		 * 6) RE onboarding early-return skips downstream child() scan; min_links=2 vs min_links=1 contract */
		/* Case A: STA foreign M_other peer_mld_addr on standby wl2 -> msi_conflict */
		init(1, 3);
		id_order = 1; assoc = active = 3; omit = absent = 4; split_bss = 1;
		shared_scb_id = 0; zero_scb = 1; real_scb_err = 1; mld = peers[0];
		fail_bssid = 2; sta_list = 0; s.wl[1].idx = 0; s.wl[2].idx = 0;
		aux_bss_mismatch_u = 2; aux_stray_mld_u = 2; aux_stray_mode = 1;
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "msi_conflict"));

		/* Case B: STA & AP primary EA alias collision on non-member wl2 -> msi_conflict */
		aux_stray_mode = 2;
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "msi_conflict"));
		aux_stray_mld_u = -1; aux_stray_mode = 0; aux_bss_mismatch_u = -1; fail_bssid = -1;

		init(0, 3); fdb(1, 261);
		id_order = 1; assoc = active = 3; omit = absent = 4; split_bss = 1;
		shared_scb_id = 0; zero_scb = 1; real_scb_err = 1; mld = mac(4);
		memset(table.sta2g[1], 0, 6);
		aux_bss_mismatch_u = 2; aux_stray_mld_u = 2; aux_stray_mode = 2;
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "msi_conflict"));
		aux_stray_mld_u = -1; aux_stray_mode = 0;

		/* Case C: AP non_member_bss_mismatch with no_list -> sta_ambiguous (and passes when list proves no_match) */
		assoc_fail_u = 2; auth_count = -1;
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "sta_ambiguous"));
		assoc_fail_u = -1;
		assert(discover() == 1 && ports[0].links == 2 && ports[0].active_mask == 3);
		aux_bss_mismatch_u = -1;

		/* Case D: CAP malformed broadcast/multicast pap2g + empty sta2g + all rssi==0 -> cfg_conflict */
		init(0, 3); fdb(1, 261);
		id_order = 1; assoc = active = 3; omit = absent = 4; split_bss = 1;
		shared_scb_id = 0; zero_scb = 1; real_scb_err = 1; mld = peers[0];
		memset(table.sta2g[1], 0, 6);
		memset(table.pap6g[1], 0, 6); memset(table.pap5g[1], 0, 6);
		memset(table.pap2g[1], 0xff, 6);
		table.rssi6g[1] = table.rssi5g[1] = table.rssi2g[1] = 0;
		assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "cfg_conflict"));

		/* Case E: RE activePath==1 macAddr[0] FDB miss falls back to realMacAddr[0] -> dev=eth1;
		 * and dpsta check takes precedence over re_is_wired() */
		init(1, 3);
		table.activePath[1] = 1;
		table.macAddr[0][5] ^= 0x11; /* macAddr[0] differs from realMacAddr[0] and is NOT in FDB */
		write_num("bridge/brif/eth1/state", 3);
		write_num("bridge/brif/eth1/port_no", 5);
		{
			struct __fdb_entry row = {.port_no = 5};
			FILE *fp = fopen(BRIDGE "brforward", "wb");
			memcpy(row.mac_addr, table.realMacAddr[0], 6);
			assert(fp && fwrite(&row, sizeof(row), 1, fp) == 1);
			fclose(fp);
		}
		assert(!discover() && observer_count == 1 && !observers[0].down &&
		       !strcmp(observers[0].observe, "wired") && !strcmp(observers[0].dev, "eth1"));
		nv_sta_phy = "dpsta";
		assert(!discover() && observer_count == 1 && !observers[0].down &&
		       !strcmp(observers[0].observe, "dpsta"));
		nv_sta_phy = "wl2 wl1 wl0";
		write_num("bridge/brif/eth1/state", 2);

		/* Case F: RE onboarding early-return skips downstream child() scan */
		init(1, 1);
		table.count = 3;
		memcpy(table.sta6g[2], table.sta6g[1], 6);
		memset(table.sta6g[1], 0, 6);
		fdb(2, 261);
		nv_ob_auto = "1";
		assert(!discover() && observer_count == 1 && !observers[0].down &&
		       !strcmp(observers[0].observe, "onboarding"));
		nv_ob_auto = "0";

		/* Case G: Lock bt10_mlo_collect() (min_links=2) vs bt10_mlo_collect_ex(..., 1) contract */
		{
			init(0, 3);
			id_order = 1; assoc = active = 1; omit = absent = 6; split_bss = 1;
			shared_scb_id = 0; zero_scb = 1; real_scb_err = 1; mld = peers[0];
			union bt10_mlo_buf mbuf;
			struct bt10_mlo_group grp;
			char *ifaces[3] = {"wl0", "wl1", "wl2"};
			wl_mlo_info_v1_t *minfo = bt10_mlo_info("wl0", &mbuf);
			assert(minfo != NULL);
			assert(!bt10_mlo_collect(&grp, minfo, "wl0", ifaces, &mld, NULL));
			assert(bt10_mlo_collect_ex(&grp, minfo, "wl0", ifaces, &mld, NULL, 1));
			assert(grp.assoc_units == 1 && grp.active_units == 1);
		}

		/* Case H ([R2-P1-3]): CAP 6G+2G (wl0+wl2) with known==NULL where intermediate
		 * non-member wl1 has bss_mismatch carrying wl2's EA -> MUST intercept as msi_conflict
		 * in BOTH bt10_mlo_collect and bt10_mlo_collect_ex! */
		{
			init(0, 3);
			id_order = 1; assoc = active = 5; omit = absent = 2; split_bss = 1;
			shared_scb_id = 0; zero_scb = 1; real_scb_err = 1; mld = mac(4);
			aux_bss_mismatch_u = 1; aux_stray_mld_u = 1; aux_stray_mode = 3;
			union bt10_mlo_buf mbuf;
			struct bt10_mlo_group grp;
			char *ifaces[3] = {"wl0", "wl1", "wl2"};
			wl_mlo_info_v1_t *minfo = bt10_mlo_info("wl0", &mbuf);
			assert(minfo != NULL);
			assert(!bt10_mlo_collect(&grp, minfo, "wl0", ifaces, &mld, NULL));
			assert(grp.reason && !strcmp(grp.reason, "msi_conflict"));
			assert(!bt10_mlo_collect_ex(&grp, minfo, "wl0", ifaces, &mld, NULL, 1));
			assert(grp.reason && !strcmp(grp.reason, "msi_conflict"));
			/* Clean wl1 bss_mismatch without stray row succeeds with assoc_units == 5 */
			aux_stray_mld_u = -1; aux_stray_mode = 0;
			assert(bt10_mlo_collect(&grp, minfo, "wl0", ifaces, &mld, NULL));
			assert(grp.assoc_units == 5 && grp.active_units == 5);
			assert(bt10_mlo_collect_ex(&grp, minfo, "wl0", ifaces, &mld, NULL, 1));
			assert(grp.assoc_units == 5 && grp.active_units == 5);
			aux_bss_mismatch_u = -1;
		}

		/* Case I ([R2-P2-5]): STA non-member bss_mismatch rejects non-zero broadcast/multicast
		 * dirty rows in aux->msi[] as msi_conflict. */
		{
			init(1, 3);
			id_order = 1; assoc = active = 3; omit = absent = 4; split_bss = 1;
			shared_scb_id = 0; zero_scb = 1; real_scb_err = 1; mld = peers[0];
			fail_bssid = 2; sta_list = 0; s.wl[1].idx = 0; s.wl[2].idx = 0;
			aux_bss_mismatch_u = 2; aux_stray_mld_u = 2;
			aux_stray_mode = 4;
			assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "msi_conflict"));
			aux_stray_mode = 5;
			assert(!discover() && observer_count == 1 && !strcmp(observers[0].detail, "msi_conflict"));
			aux_stray_mld_u = -1; aux_stray_mode = 0; aux_bss_mismatch_u = -1; fail_bssid = -1;
		}
		id_order = assoc = active = omit = absent = split_bss = zero_scb = real_scb_err = 0;
		shared_scb_id = -1;
		puts("PASS R1-BE + R2-BE adversarial topology: member-first 6G+2G order, STA multicast/bcast dirty row, EA alias, AP no_list, multicast pap, realMacAddr wired, dpsta precedence, RE onboarding early-return, min_links contract");
	}
	return 0;
}
