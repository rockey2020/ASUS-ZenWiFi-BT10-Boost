/* Only a synthetic, read-only impl103 boundary is provided. */
#include <assert.h>
#include <stdlib.h>
#include <sys/stat.h>
#ifndef DIAG_SYS_NET
#define RADIO_TEST_STANDALONE 1
#define DIAG_SYS_NET "radio_sysnet"
#endif
#ifdef RADIO_TEST_STANDALONE
#include <stdio.h>
#include <string.h>
static int radio_test_drvinfo_ok(const char *dev);
static FILE *radio_test_fopen(const char *path, const char *mode);
#define bt10_wl_drvinfo_ok radio_test_drvinfo_ok
#define fopen radio_test_fopen
#endif
#include "../asuswrt/release/src/router/rc/bt10_diag_radio.h"
#ifdef RADIO_TEST_STANDALONE
#undef fopen
#endif

enum scenario {
	GOOD,ZERO,FOREIGN,BAD_ID,AUX,ASSOC,AMBIG,SHORT,OTHER,STATS,WRONG_TID,SHORT_TID,
	DUP_TID,UNKNOWN,NO_PRIMARY,RE_MODE,LIMIT,MANY,TRUNCATED,DUP_LIST,CFG_CONFLICT,
	SCB_BAD,SCB_ZERO,GET_FAIL,STA_WRONG_EA,SHORT_INFO,TID_FLAGS,TID_BAD_MASK,
	OLD_STA,BAD_WINDOW,ETH_ALIAS,ETH_DUP,NO_PEER,STA_FAIL,MAX_CALLS,REAL_IMPL103,
	TID_DEFAULT,MLD_FAULT_DIFF_EA,
	TWO_LINK_MLO,TWO_LINK_PAP_NONZERO,TWO_LINK_EIO,TWO_LINK_IN_MASK,
	TWO_LINK_STRAY_MSI,TWO_LINK_BAD_EA_MSI,TWO_LINK_STRAY_STA,TWO_LINK_MLO_1C,TWO_LINK_DIRTY_1C,
	CAP_AP_ZOMBIE_ROW_FAIL_CLOSED,
	RADIO2_OFF_DOWN,RADIO2_OFF_UP_ADV,RADIO2_OFF_IN_ASSOC,RADIO2_OFF_PAP_NONZERO,
	IFACE0_DOWN_FALLBACK,IFACE0_DOWN_REQUIRED,IFACE2_DRVINFO_FAIL,ALL_RADIOS_OFF,
	P5B_NON_U0_PRIM_S1,P5B_NON_U0_PRIM_S2,P5B_NON_U0_NO_PAP,P5B_DISCONNECTED_ALL,
	P6B_BSS2_OFF_DOWN,P6B_BSS2_OFF_UP_ADV,P6B_BSS2_OFF_IN_ASSOC,
	D3_4_EMPTY_CFG_ALIAS_01,D3_4_EMPTY_CFG_ALIAS_12,D3_4_EMPTY_CFG_ALIAS_02,
	CAP_AP_NON_U0_ZOMBIE_U2_EA,CAP_AP_ZOMBIE_U2_HAS_U1_EA
};
static enum scenario which;
static int is_two_link(void) { return which >= TWO_LINK_MLO && which <= CAP_AP_ZOMBIE_ROW_FAIL_CLOSED; }
static int is_d3_4(void) {
	return which >= D3_4_EMPTY_CFG_ALIAS_01 && which <= CAP_AP_ZOMBIE_U2_HAS_U1_EA;
}
static int d3_4_unassoc_unit(void) {
	if (which == D3_4_EMPTY_CFG_ALIAS_01 || which == CAP_AP_ZOMBIE_U2_HAS_U1_EA) return 2;
	if (which == D3_4_EMPTY_CFG_ALIAS_12 || which == CAP_AP_NON_U0_ZOMBIE_U2_EA) return 0;
	if (which == D3_4_EMPTY_CFG_ALIAS_02) return 1;
	return -1;
}
static int is_radio2_off(void) {
	return which == RADIO2_OFF_DOWN || which == RADIO2_OFF_UP_ADV ||
	       which == RADIO2_OFF_IN_ASSOC || which == RADIO2_OFF_PAP_NONZERO ||
	       which == ALL_RADIOS_OFF;
}
static int is_bss2_off(void) {
	return which == P6B_BSS2_OFF_DOWN || which == P6B_BSS2_OFF_UP_ADV ||
	       which == P6B_BSS2_OFF_IN_ASSOC;
}
static int is_p5b(void) {
	return which == P5B_NON_U0_PRIM_S1 || which == P5B_NON_U0_PRIM_S2 ||
	       which == P5B_NON_U0_NO_PAP;
}
static int is_iface0_down(void) {
	return which == IFACE0_DOWN_FALLBACK || which == IFACE0_DOWN_REQUIRED;
}
static int active_prim_unit(void) {
	if (which == P5B_NON_U0_PRIM_S2) return 2;
	if (is_iface0_down() || which == P5B_NON_U0_PRIM_S1 || which == P5B_NON_U0_NO_PAP ||
	    which == D3_4_EMPTY_CFG_ALIAS_12 || which == CAP_AP_NON_U0_ZOMBIE_U2_EA) return 1;
	return 0;
}
static unsigned calls,queries[3],sta_reads[3],map_gets;
#ifdef RADIO_TEST_STANDALONE
static unsigned radio_drvinfo_hits[3], radio_flag_fopen_hits[3], radio_ioctl_hits[3];
static int radio_test_dev_unit(const char *dev)
{
	if (which == ETH_ALIAS && !strcmp(dev, "eth5")) return 0;
	if (!strncmp(dev, "wl", 2) && dev[2] >= '0' && dev[2] <= '2' && !dev[3]) return dev[2] - '0';
	return -1;
}
static FILE *radio_test_fopen(const char *path, const char *mode)
{
	if (!strncmp(path, "radio_sysnet/", 13)) {
		const char *p = path + 13;
		const char *sl = strchr(p, '/');
		if (sl && !strcmp(sl, "/flags") && (size_t)(sl - p) < 16) {
			char dev[16];
			memcpy(dev, p, (size_t)(sl - p));
			dev[sl - p] = 0;
			int u = radio_test_dev_unit(dev);
			if (u >= 0) {
				radio_flag_fopen_hits[u]++;
				assert(!(u == 2 && (is_radio2_off() || is_bss2_off())));
				assert(which != ALL_RADIOS_OFF);
			}
		}
	}
	return fopen(path, mode);
}
static int radio_test_drvinfo_ok(const char *dev)
{
	int u = radio_test_dev_unit(dev);
	assert(u >= 0);
	radio_drvinfo_hits[u]++;
	assert(!(u == 2 && (is_radio2_off() || is_bss2_off())));
	assert(!(u == 0 && is_iface0_down()));
	assert(which != ALL_RADIOS_OFF);
	if (which == IFACE2_DRVINFO_FAIL && u == 2) return 0;
	return 1;
}
static void radio_write_flag(const char *dev, const char *val)
{
	char d[64], p[80];
	mkdir("radio_sysnet", 0700);
	snprintf(d, sizeof(d), "radio_sysnet/%s", dev);
	mkdir(d, 0700);
	snprintf(p, sizeof(p), "radio_sysnet/%s/flags", dev);
	FILE *f = fopen(p, "w");
	assert(f);
	fputs(val, f);
	assert(!fclose(f));
}
#endif
static bdr_mac key(int id)
{
	bdr_mac addr={{2,0xaa,0xbb,0xcc,0xdd,(uint8_t)id}};
	return addr;
}
static bdr_mac candidate(int u) { return key(u==0?9:u==1?4:0); }

char *nvram_get(const char *name)
{
	if (!strcmp(name,"re_mode")) return which==RE_MODE ? "1":"0";
	if (!strcmp(name,"wl0_radio")) return which==ALL_RADIOS_OFF ? "0":"1";
	if (!strcmp(name,"wl1_radio")) return which==ALL_RADIOS_OFF ? "0":"1";
	if (!strcmp(name,"wl2_radio")) return is_radio2_off() ? "0":"1";
	if (!strcmp(name,"wl0_bss_enabled")) return "1";
	if (!strcmp(name,"wl1_bss_enabled")) return "1";
	if (!strcmp(name,"wl2_bss_enabled")) return is_bss2_off() ? "0":"1";
	if (which==ETH_ALIAS || which==ETH_DUP) {
		if (!strcmp(name,"mlo_map") || !strcmp(name,"wl0_ifname")) return "eth5";
		if (!strcmp(name,"wl1_ifname")) return which==ETH_DUP ? "eth5":"eth6";
		if (!strcmp(name,"wl2_ifname")) return "eth7";
	}
	if (!strcmp(name,"mlo_map")) return which==NO_PRIMARY ? "wl9":"wl0";
	assert(0);
	return NULL;
}
static int radio_id(char *dev)
{
	if (which==ETH_ALIAS && !strcmp(dev,"eth5")) dev="wl0";
	assert(!strcmp(dev,"wl0") || !strcmp(dev,"wl1") || !strcmp(dev,"wl2"));
	int u=dev[2]-'0';
#ifdef RADIO_TEST_STANDALONE
	assert(!(u==2 && (is_radio2_off() || is_bss2_off() || which==IFACE2_DRVINFO_FAIL)));
	assert(!(u==0 && is_iface0_down()));
	assert(which!=ALL_RADIOS_OFF);
	radio_ioctl_hits[u]++;
#endif
	assert(++calls<=80);
	return u;
}

int wl_ioctl(char *dev,int cmd,void *buf,int size)
{
	int u=radio_id(dev);
	maclist_t *p=buf;
	int cap=(size-4)/6;
	if (is_two_link() || is_radio2_off() || is_bss2_off() || is_iface0_down() ||
	    is_p5b() || is_d3_4() || which==P5B_DISCONNECTED_ALL || which==IFACE2_DRVINFO_FAIL) {
		if (cmd==WLC_GET_ASSOCLIST) {
			if (size < 3076) { errno = E2BIG; return -E2BIG; }
			if (which==P5B_DISCONNECTED_ALL || (is_p5b() && u == 0) ||
			    (is_d3_4() && u == d3_4_unassoc_unit())) p->count = 0;
			else p->count = (is_two_link() && u == 2) ? (which == TWO_LINK_STRAY_STA ? 1 : 0) : 1;
		} else {
			assert(cmd==WLC_GET_VAR);
			if (which==P5B_DISCONNECTED_ALL || (is_p5b() && u == 0) ||
			    (is_d3_4() && u == d3_4_unassoc_unit())) p->count = 0;
			else p->count = (is_two_link() && u == 2) ? (which == TWO_LINK_STRAY_STA ? 1 : 0) : 1;
		}
		if (p->count) p->ea[0] = (u == 2 && which == TWO_LINK_STRAY_STA) ? key(77) : candidate(u);
		return 0;
	}
	if (cmd==WLC_GET_ASSOCLIST) {
		if (size < 3076) { errno = E2BIG; return -E2BIG; }
		assert((cap==512 || cap==2730) && (p->count==(unsigned)cap ||
			(cap==2730 && p->count==0x10000u+2730)));
		p->count=!u || which==ASSOC || which==REAL_IMPL103;
		if (which==MAX_CALLS) p->count=16;
	} else {
		assert(cmd==WLC_GET_VAR);
		assert((cap==128 && !strcmp(buf,"authe_sta_list")) ||
		       (cap==2730 && !strcmp(buf,"autho_sta_list")));
		if (which==GET_FAIL) { errno=EIO;return -1; }
		p->count=1;
		if (cap==128 && u) {
			if (which==TRUNCATED) { p->count=129;return 0; }
			if (which==LIMIT) p->count=32;
			if (which==AMBIG || which==DUP_LIST || which==OTHER) p->count=2;
		}
	}
	for (unsigned i=0;i<p->count;i++)
		p->ea[i]=(i && which!=DUP_LIST) ? key(90+i) : candidate(u);
	return 0;
}

int wl_iovar_getbuf(char *dev,char *name,void *input,int size,void *out,int len)
{
	int u=radio_id(dev);
	uint16_t hdr[2];
	bdr_mac mld=(which==MLD_FAULT_DIFF_EA || is_d3_4()) ? key(8) : key(9);
	memset(out,0,len);
	if (!strcmp(name,"sta_info")) {
		sta_info_t *v=out;
		assert(size==6 && len==2048 && ++sta_reads[u]<=16);
		if (which==P5B_DISCONNECTED_ALL || (is_p5b() && u == 0) ||
		    (is_d3_4() && u == d3_4_unassoc_unit())) {
			errno = EFAULT; return -EFAULT;
		}
		if (is_two_link() && u == 2) {
			if (which == TWO_LINK_STRAY_STA && !memcmp(input, key(77).octet, 6)) {
				v->ver=8; v->len=sizeof(*v); memcpy(&v->ea,input,6);
				v->flags=WL_STA_ASSOC|WL_STA_AUTHO|WL_STA_MLO_CAP|WL_STA_SCBSTATS;
				v->aid=0xc02b; v->peer_mld=mld; v->srssi=-60;
				return 0;
			}
			if (which == TWO_LINK_EIO) { errno = EIO; return -EIO; }
			errno = EFAULT; return -EFAULT;
		}
		v->ver=8; v->len=sizeof(*v);
		memcpy(&v->ea,input,6);
		v->flags=WL_STA_ASSOC|WL_STA_AUTHO|WL_STA_PS|WL_STA_MLO_CAP|WL_STA_SCBSTATS;
		v->aid=0xc02b;
		v->peer_mld=v->ea.octet[5]>=90 && which!=AMBIG ? key(239):mld;
		if (u && which==CFG_CONFLICT) v->peer_mld=key(238);
		if (u && which==STA_WRONG_EA) v->ea=key(237);
		if (u && which==SHORT) v->len=offsetof(sta_info_t,peer_mld);
		v->tx_rate=6485290;
		v->tx_rspec=EHT_RSPEC(10,3)|WL_RSPEC_BW_320MHZ|EHT_GI_TO_RSPEC(WL_RSPEC_EHT_2x_LTF_GI_0_8us);
		v->tx_pkts_retries=1234;
		v->tx_ucast_bytes=0x100000005ULL;
		v->tx_rate_log[0]=5764700;
		v->queue_size.qsize[0]=64;
		v->queue_size.update_time[0]=127;
		v->rspec_map_aap[0]=0x0405003a;
		v->srssi=-52;
		v->nf[0]=-84;
		if (u && which==STA_FAIL) { errno=EIO;return -1; }
		if (which==OLD_STA) v->ver=7;
		return 0;
	}
	if (!strcmp(name,"bs_data")) {
		iov_bs_data_struct_t *h=out;
		iov_bs_data_counters_t c={0};
		assert(size==4 && len==8192 && *(uint32_t *)input==SCB_BS_DATA_FLAG_NO_RESET);
		h->structure_version=SCB_BS_DATA_STRUCT_VERSION;
		h->structure_count=1;
		h->structure_record[0].station_address=candidate(u);
		c.throughput=9876543;
		c.acked=420;
		c.retry=15;
		c.retry_drop=1;
		c.rtsfail=2;
		c.ru_acked=100;
		c.mu_acked=50;
		c.time_delta=1000000;
		c.airtime=120000;
		c.txbw=4;
		c.txmcs=10;
		c.txnss=3;
		memcpy(&h->structure_record[0].station_counters,&c,sizeof(c));
		return 0;
	}
	assert(!strcmp(name,"mlo") && size>=8);
	memcpy(hdr,input,4);
	if (hdr[0]==7) {
		bdr_info *m=out;
		assert(len==16384 && size==8 && hdr[1]==4 && !memcmp((char *)input+4,"\0\0\0\0",4));
		m->ver=1; m->num_links=3; m->enab=m->mlo_active=1;
		m->self_mld_addr=key(50);
		if (which==REAL_IMPL103 || is_two_link() || is_radio2_off() || is_bss2_off() ||
		    is_iface0_down() || is_p5b() || is_d3_4() || which==P5B_DISCONNECTED_ALL || which==IFACE2_DRVINFO_FAIL) {
			int has_row = (which == P5B_DISCONNECTED_ALL) ? 0 :
				is_p5b() ? (u != 0) :
				is_d3_4() ? (u != d3_4_unassoc_unit() ||
					     (which == CAP_AP_NON_U0_ZOMBIE_U2_EA && u == 0) ||
					     (which == CAP_AP_ZOMBIE_U2_HAS_U1_EA && u == 2)) :
				(!is_two_link() || u < 2 || which == TWO_LINK_STRAY_MSI ||
				 which == TWO_LINK_BAD_EA_MSI || which == TWO_LINK_DIRTY_1C ||
				 which == CAP_AP_ZOMBIE_ROW_FAIL_CLOSED);
			m->no_of_mlo_scb = (which == TWO_LINK_MLO_1C && u == 2) ? 2 : (has_row ? 1 : 0);
			m->len = offsetof(bdr_info,msi) + m->no_of_mlo_scb * sizeof(bdr_row);
			for (int i=0;i<3;i++) {
				m->mli[i].link_addr=key(60+i);
				m->mli[i].link_id=m->mli[i].wlc_unit=i;
				m->mli[i].chspec=i==0?0x7041:i==1?0xeb32:0x100b;
			}
			if (has_row) {
				bdr_row *p=&m->msi[0];
				if (which == CAP_AP_ZOMBIE_ROW_FAIL_CLOSED && u == 2) {
					memset(p,0,sizeof(*p));
					p->ea=mld; p->aid=0x022c; p->amt_idx=27;
					return 0;
				}
				if (which == CAP_AP_NON_U0_ZOMBIE_U2_EA && u == 0) {
					memset(p,0,sizeof(*p));
					p->ea=candidate(2); p->aid=0x022c; p->amt_idx=27;
					return 0;
				}
				if (which == CAP_AP_ZOMBIE_U2_HAS_U1_EA && u == 2) {
					memset(p,0,sizeof(*p));
					p->ea=candidate(1); p->aid=0x022c; p->amt_idx=27;
					return 0;
				}
				if (which == TWO_LINK_DIRTY_1C && u == 2) {
					memset(p,0,sizeof(*p));
					p->aid=42; p->assoc_linkid_bmp=3; p->scb_link_id=2;
					return 0;
				}
				if (which == TWO_LINK_BAD_EA_MSI && u == 2)
					memset(&p->ea,0,6); /* malformed !bdr_valid(&p->ea) row hitting bdr.mld */
				else
					p->ea=candidate(u);
				p->peer_mld_addr=is_d3_4() ? candidate(u) : mld;
				p->scb_link_id=active_prim_unit();
				p->aid=0x022b;
				p->ttlm[0]=p->ttlm[1]=255;
				p->assoc_linkid_bmp=p->active_link_map=
					(which == D3_4_EMPTY_CFG_ALIAS_01 || which == CAP_AP_ZOMBIE_U2_HAS_U1_EA) ? 3 :
					(which == D3_4_EMPTY_CFG_ALIAS_12 || which == CAP_AP_NON_U0_ZOMBIE_U2_EA) ? 6 :
					which == D3_4_EMPTY_CFG_ALIAS_02 ? 5 :
					(which == IFACE0_DOWN_FALLBACK || is_p5b()) ? 6 :
					((is_two_link() && which != TWO_LINK_IN_MASK) ||
					 which == RADIO2_OFF_DOWN || which == RADIO2_OFF_UP_ADV ||
					 which == RADIO2_OFF_PAP_NONZERO ||
					 which == P6B_BSS2_OFF_DOWN || which == P6B_BSS2_OFF_UP_ADV) ? 3 : 7;
			}
			return 0;
		}
		m->no_of_mlo_scb=which==MANY?WL_MAX_MLO_SCB:4;
		m->len=offsetof(bdr_info,msi)+sizeof(bdr_row)*m->no_of_mlo_scb;
		if (which==SHORT_INFO) m->len--;
		for (int i=0;i<3;i++) {
			m->mli[i].link_addr=key(60+i);
			m->mli[i].link_id=m->mli[i].wlc_unit=i;
			m->mli[i].chspec=i==0?0x7041:i==1?0xeb32:0x100b;
		}
		for (int j=0;j<m->no_of_mlo_scb;j++) {
			bdr_row *p=&m->msi[j];
			int i=j%3;
			p->ea=candidate(i);
			p->peer_mld_addr=mld;
			p->scb_link_id=i;p->aid=43;
			p->ttlm[0]=p->ttlm[1]=255;
			p->assoc_linkid_bmp=p->active_link_map=7;
			if (i && which==ZERO) memset(&p->peer_mld_addr,0,6);
			if (i && which==FOREIGN) p->peer_mld_addr=key(77);
			if (i && which==BAD_ID) p->scb_link_id=255;
			if (i && which==AUX) {
				if (u==i) p->scb_link_id=0;
				else memset(p,0,sizeof(*p));
			}
			if (j==3) { p->ea=key(234); p->peer_mld_addr=key(235); }
		}
		return 0;
	}
	if (hdr[0]==8) {
		bdr_scb *s=out;
		assert(size==12 && hdr[1]==6 && len==1536);
		unsigned char *q=input;
		assert(!q[10] && !q[11] && (q[9]==mld.octet[5] || (q[9]==9 && u==0) || (q[9]==4 && (u!=2 || is_p5b() || is_d3_4())) || (q[9]==0 && (u!=1 || is_iface0_down() || is_p5b() || is_d3_4()))));
		queries[u]++;
		if (which==MLD_FAULT_DIFF_EA) {
			if (u != 0) { errno=EOPNOTSUPP; return -EOPNOTSUPP; }
			if (q[9] != 9) { errno=EFAULT; return -EFAULT; }
			s->ver=2; s->len=sizeof(*s); s->active_link_bmp=7;
			s->mld_addr=mld;
			s->rssi_perlink[0].rssi_window_sz=1;
			s->rssi_perlink[0].rssi_window[0]=-55;
			return 0;
		}
		if (which==REAL_IMPL103 || is_two_link() || is_radio2_off() || is_bss2_off() ||
		    is_iface0_down() || is_p5b() || is_d3_4() || which==P5B_DISCONNECTED_ALL || which==IFACE2_DRVINFO_FAIL) {
			int prim = active_prim_unit();
			if (which==P5B_DISCONNECTED_ALL) { errno=EFAULT; return -EFAULT; }
			if (u != prim) { errno=EOPNOTSUPP; return -EOPNOTSUPP; }
			if (q[9] != mld.octet[5] && q[9] != candidate(prim).octet[5]) { errno=EFAULT; return -EFAULT; }
			s->ver=2; s->len=sizeof(*s); s->active_link_bmp=0;
			memset(&s->mld_addr,0,6);
			s->tx_pkts[0]=1234;
			s->rssi_perlink[0].rssi_window_sz=1;
			s->rssi_perlink[0].rssi_window[0]=-55;
			return 0;
		}
		s->ver=2;s->len=sizeof(*s);s->active_link_bmp=7;
		s->mld_addr=mld;
		s->rssi_perlink[0].rssi_window_sz=1;
		s->rssi_perlink[0].rssi_window[0]=-55;
		if (which==MANY) {
			memset(s->tx_pkts,0xff,sizeof(s->tx_pkts));
			for (int i=0;i<3;i++) {
				memset(&s->rssi_perlink[i],-110,sizeof(s->rssi_perlink[i]));
				s->rssi_perlink[i].rssi_window_sz=4;
			}
		}
		if (which==SCB_BAD) s->len--;
		if (which==BAD_WINDOW) s->rssi_perlink[0].rssi_window_sz=5;
		if (which==SCB_ZERO) memset(&s->mld_addr,0,6);
		if (which==STATS) s->mld_addr=key(236);
		return 0;
	}
	unsigned char expected[44]={1,0,38,0,1,0,14,0,0,8,0,0,2,0xaa,0xbb,0xcc,0xdd,9};
	expected[17]=mld.octet[5];
	assert(u==active_prim_unit() && size==44 && len==256 && !memcmp(input,expected,44) && !map_gets++);
	wl_mlo_t2l_map_iov_t *v=out;
	v->version=1;
	if (which==TID_DEFAULT) {
		v->control=WL_MLO_TID_MAP_DEF_MASK;
		v->length=WL_MLO_TID_MAP_SIZE(v);
		return 0;
	}
	int bss_tid = which==REAL_IMPL103 || is_two_link() || is_radio2_off() || is_bss2_off() ||
		is_iface0_down() || is_p5b() || is_d3_4() || which==IFACE2_DRVINFO_FAIL;
	v->control=bss_tid ? 0x0018 : 0x81c;
	if (which==TID_FLAGS) v->control|=0x380;
	if (which==NO_PEER) v->control&=~WL_MLO_TID_MAP_PEER_MASK;
	v->length=WL_MLO_TID_MAP_SIZE(v);
	if (which==SHORT_TID) v->length--;
	if (which==WRONG_TID) mld=key(240);
	if (which!=NO_PEER && !bss_tid) memcpy((char *)out+WL_MLO_TID_MAP_PEER_OFFSET(v),&mld,6);
	wl_mlo_t2l_map_t *row=(void *)((char *)out+WL_MLO_LINK_TID_MAP_OFFSET(v));
	for (int i=0;i<3;i++) {
		row[i].link_id=which==DUP_TID?0:2-i;
		row[i].tid_map[0]=row[i].tid_map[1]=255;
	}
	if (which==TID_BAD_MASK) row[0].tid_map[0]=0xf0;
	return 0;
}

static char *report_round(enum scenario test,int expected)
{
	size_t n=0;
	char *buf=NULL;
	FILE *fp=open_memstream(&buf,&n);
	unsigned char cfg[3][6]={{0}},pap[3][6]={{0}},m[6]={0};
	which=test; calls=map_gets=0;
	memset(queries,0,sizeof(queries));
	memset(sta_reads,0,sizeof(sta_reads));
#ifdef RADIO_TEST_STANDALONE
	memset(radio_drvinfo_hits,0,sizeof(radio_drvinfo_hits));
	memset(radio_flag_fopen_hits,0,sizeof(radio_flag_fopen_hits));
	memset(radio_ioctl_hits,0,sizeof(radio_ioctl_hits));
	radio_write_flag("wl0", is_iface0_down() ? "0x1002\n" : "0x1003\n");
	radio_write_flag("wl1", "0x1003\n");
	radio_write_flag("wl2", (test==RADIO2_OFF_DOWN || test==P6B_BSS2_OFF_DOWN) ? "0x1002\n" : "0x1003\n");
	radio_write_flag("eth5", "0x1003\n");
#endif
	if (test!=UNKNOWN && test!=ASSOC && test!=MAX_CALLS && !is_iface0_down() &&
	    !is_d3_4() && test!=P5B_NON_U0_NO_PAP && test!=P5B_DISCONNECTED_ALL)
		memcpy(cfg[0],candidate(0).octet,6);
	if (test==CFG_CONFLICT) memcpy(cfg[1],candidate(1).octet,6);
	if (test==ASSOC || test==MAX_CALLS) memcpy(m,candidate(0).octet,6);
	int use_ex = is_two_link() || is_radio2_off() || is_bss2_off() || is_iface0_down() ||
		is_d3_4() || test==P5B_NON_U0_PRIM_S1 || test==P5B_NON_U0_PRIM_S2 ||
		test==P5B_DISCONNECTED_ALL || test==IFACE2_DRVINFO_FAIL;
	if (is_d3_4()) {
		memcpy(m,key(8).octet,6);
		if (test!=D3_4_EMPTY_CFG_ALIAS_12 && test!=CAP_AP_NON_U0_ZOMBIE_U2_EA) memcpy(pap[0],key(60).octet,6);
		if (test!=D3_4_EMPTY_CFG_ALIAS_02) memcpy(pap[1],key(61).octet,6);
		if (test!=D3_4_EMPTY_CFG_ALIAS_01 && test!=CAP_AP_ZOMBIE_U2_HAS_U1_EA) memcpy(pap[2],key(62).octet,6);
	} else if (is_two_link() || is_radio2_off() || is_bss2_off() || test==IFACE2_DRVINFO_FAIL) {
		memcpy(cfg[1],candidate(1).octet,6);
		memcpy(cfg[2],candidate(2).octet,6);
		memcpy(pap[0],key(60).octet,6);
		memcpy(pap[1],key(61).octet,6);
		if (test==TWO_LINK_PAP_NONZERO || test==RADIO2_OFF_PAP_NONZERO || test==IFACE2_DRVINFO_FAIL)
			memcpy(pap[2],key(62).octet,6);
	} else if (is_iface0_down() || test==P5B_NON_U0_PRIM_S1 || test==P5B_NON_U0_PRIM_S2) {
		memcpy(m,candidate(0).octet,6);
		memcpy(cfg[1],candidate(1).octet,6);
		memcpy(cfg[2],candidate(2).octet,6);
		if (test==IFACE0_DOWN_REQUIRED) memcpy(pap[0],key(60).octet,6);
		memcpy(pap[1],key(61).octet,6);
		memcpy(pap[2],key(62).octet,6);
	} else if (test==P5B_NON_U0_NO_PAP) {
		memcpy(m,candidate(0).octet,6);
		memcpy(cfg[1],candidate(1).octet,6);
		memcpy(cfg[2],candidate(2).octet,6);
	}
	assert(fp);
	int actual=use_ex ? bt10_diag_radio_ex(fp,m,cfg,pap) : bt10_diag_radio(fp,m,cfg);
	if (actual!=expected) fprintf(stderr,"Scenario %d returned %d, expected %d\n",test,actual,expected);
	assert(actual==expected);
	assert(!fclose(fp) && n && n<40960 && calls<=80);
	assert(!strstr(buf,"02:AA:BB:CC:DD:EA") && !strstr(buf,"02:AA:BB:CC:DD:EB"));
	assert(!strstr(buf,"02:AA:BB:CC:DD:EC") && !strstr(buf,"02:AA:BB:CC:DD:ED"));
	assert(!strstr(buf,"02:AA:BB:CC:DD:EF") && !strstr(buf,"02:AA:BB:CC:DD:F0"));
	if (which!=AMBIG) assert(!strstr(buf,"02:AA:BB:CC:DD:5B"));
	if (getenv("BT10_SHOW_DIAG_RADIO") && test==ZERO) puts(buf);
	return buf;
}

int main(void)
{
	char *first=report_round(ZERO,0);
	assert(calls==32 && queries[0]==3 && queries[1]==2 && queries[2]==2 && map_gets==1);
	assert(strstr(first,"CANDIDATE u=1 via=auth EA=02:AA:BB:CC:DD:04"));
	assert(strstr(first,"CANDIDATE u=2 via=auth EA=02:AA:BB:CC:DD:00"));
	assert(strstr(first,"id=1 EA=02:AA:BB:CC:DD:04 peer=00:00:00:00:00:00 peer_class=zero"));
	assert(strstr(first,"peer=zero aid14=same aid_high=different"));
	assert(strstr(first,"aid=0xc02b aid14=43") && strstr(first,"ps=1"));
	assert(strstr(first,"mcs=10 nss=3 gi_ns=800") && strstr(first,"noise=-84"));
	assert(strstr(first,"tx_ucast_bytes=4294967301") && strstr(first,"tx_pkts_retries=1234"));
	assert(strstr(first,"window=1 rssi=-55") && strstr(first,"link_ids=0x7"));
	assert(strstr(first,"RATE_LOG tx/rx_raw=5764700/0") && strstr(first,"peer_both_only=1"));
	assert(strstr(first,"qsize/update=64/127") && strstr(first,"tx/rx_rspec=0x405003a/0x0"));
	assert(strstr(first,"MAP_AAP_PHY slot0=10:3:800/-"));
	assert(strstr(first,"BS_DATA u=0 EA=02:AA:BB:CC:DD:09 throughput=9876543 acked=420 retry=15 retry_drop=1 rtsfail=2 ru_acked=100 mu_acked=50 time_delta=1000000 airtime=120000 txbw=4 txmcs=10 txnss=3"));
	char *s=report_round(UNKNOWN,1);
	assert(!map_gets && calls==18 && !strstr(s,"CANDIDATE") && !strstr(s," MSI table=0 row="));
	free(s);
	s=report_round(ZERO,0);
	assert(!strcmp(first,s));
	free(s); free(first);
	puts("PASS BT10 radio diagnostics: single cfg anchor, 3 rounds, 32 GET-only calls, raw peer rows, bs_data and STA/SCB counters");
	static const struct { enum scenario id; int partial; const char *find; } cases[]={
		{GOOD,0,"peer_class=MLD"},{FOREIGN,0,"peer=02:AA:BB:CC:DD:4D peer_class=other"},
		{BAD_ID,0,"expected=1 id=255 id_match=no"},{AUX,0,"source=own expected=2 id=0 id_match=no"},
		{ASSOC,0,"via=assoc"},{AMBIG,1,"status=ambiguous"},{SHORT,1,"status=incomplete"},
		{OTHER,0,"same_group=1"},{STATS,1,"omitted=unverified-peer"},
		{WRONG_TID,1,"peer_echo=no"},{SHORT_TID,1,"TID_GET u=0 rc=0 errno=0 invalid-layout"},
		{DUP_TID,1,"invalid_ids=2"},{NO_PRIMARY,1,"unavailable=role"},{RE_MODE,1,"unavailable=role"},
		{LIMIT,1,"status=incomplete"},{MANY,1,"truncated=1"},{TRUNCATED,1,"source=authe status=invalid-layout"},
		{DUP_LIST,1,"status=incomplete"},{CFG_CONFLICT,1,"source=conflicting-cfg"},
		{SCB_BAD,1,"SCB u=0 query=02:AA:BB:CC:DD:09 rc=0 errno=0 invalid-layout"},
		{SCB_ZERO,1,"mld_echo=absent"},{GET_FAIL,1,"source=authe status=unavailable"},
		{STA_WRONG_EA,1,"status=incomplete"},{SHORT_INFO,1,"expected_id=-1"},
		{TID_FLAGS,0,"TID_ADV bcn_cnt=0"},{TID_BAD_MASK,0,"conflicting_masks=3"},
		{OLD_STA,1,"reported_version=7"},{BAD_WINDOW,1,"window=5 invalid-window"},
		{ETH_ALIAS,0,"dev=eth5"},{ETH_DUP,1,"unavailable=role"},{NO_PEER,0,"scope=bss"},
		{STA_FAIL,1,"io_errors=1"},{MAX_CALLS,1,"RADIO done GETs=77"},
		{REAL_IMPL103,0,"RADIO done GETs=32 partial=0"},
		{TID_DEFAULT,0,"TID_DEFAULT all_tids=0xff scope=bss"},
		{MLD_FAULT_DIFF_EA,1,"SCB u=0 query=02:AA:BB:CC:DD:08 rc=-"},
		{TWO_LINK_MLO,0,"status=not-in-mlo"},
		{TWO_LINK_MLO_1C,0,"status=not-in-mlo"},
		{TWO_LINK_DIRTY_1C,1,"RADIO done GETs="},
		{CAP_AP_ZOMBIE_ROW_FAIL_CLOSED,1,"RADIO done GETs="},
		{TWO_LINK_PAP_NONZERO,1,"RADIO done GETs="},
		{TWO_LINK_EIO,1,"RADIO done GETs="},
		{TWO_LINK_IN_MASK,1,"RADIO done GETs="},
		{TWO_LINK_STRAY_MSI,1,"RADIO done GETs="},
		{TWO_LINK_BAD_EA_MSI,1,"RADIO done GETs="},
		{TWO_LINK_STRAY_STA,1,"status=stray-sta"},
		{RADIO2_OFF_DOWN,0,"INFO u=2 dev=wl2 band=2.4 skipped=radio_disabled"},
		{RADIO2_OFF_UP_ADV,0,"INFO u=2 dev=wl2 band=2.4 skipped=radio_disabled"},
		{RADIO2_OFF_IN_ASSOC,1,"INFO u=2 dev=wl2 band=2.4 skipped=radio_disabled"},
		{RADIO2_OFF_PAP_NONZERO,1,"INFO u=2 dev=wl2 band=2.4 skipped=radio_disabled"},
		{IFACE0_DOWN_FALLBACK,0,"RADIO primary=1 GET-only fallback_from=0"},
		{IFACE0_DOWN_REQUIRED,1,"RADIO primary=1 GET-only fallback_from=0"},
		{IFACE2_DRVINFO_FAIL,1,"INFO u=2 dev=wl2 band=2.4 skipped=iface_down"},
		{ALL_RADIOS_OFF,1,"SCB TID_GET skipped=no-ready-radio"},
		{P5B_NON_U0_PRIM_S1,0,"RADIO primary=1 GET-only fallback_from=0"},
		{P5B_NON_U0_PRIM_S2,0,"RADIO primary=2 GET-only fallback_from=1"},
		{P5B_NON_U0_NO_PAP,1,"RADIO primary=1 GET-only fallback_from=0"},
		{P5B_DISCONNECTED_ALL,1,"RADIO primary=0 GET-only\n"},
		{P6B_BSS2_OFF_DOWN,0,"INFO u=2 dev=wl2 band=2.4 skipped=bss_disabled"},
		{P6B_BSS2_OFF_UP_ADV,0,"INFO u=2 dev=wl2 band=2.4 skipped=bss_disabled"},
		{P6B_BSS2_OFF_IN_ASSOC,1,"INFO u=2 dev=wl2 band=2.4 skipped=bss_disabled"},
		{D3_4_EMPTY_CFG_ALIAS_01,0,"status=not-in-mlo"},
		{D3_4_EMPTY_CFG_ALIAS_12,0,"status=not-in-mlo"},
		{D3_4_EMPTY_CFG_ALIAS_02,0,"status=not-in-mlo"},
		{CAP_AP_NON_U0_ZOMBIE_U2_EA,1,"RADIO done GETs="},
		{CAP_AP_ZOMBIE_U2_HAS_U1_EA,1,"RADIO done GETs="}
	};
	for (unsigned i=0;i<sizeof(cases)/sizeof(*cases);i++) {
		s=report_round(cases[i].id,cases[i].partial);
		assert(strstr(s,cases[i].find));
		if (cases[i].id==WRONG_TID) assert(!strstr(s," TID id="));
		if (cases[i].id==NO_PEER) assert(strstr(s,"peer_echo=absent") && strstr(s," TID id="));
		if (cases[i].id==TID_FLAGS) assert(strstr(s,"peer_both_only=0"));
		if (cases[i].id==STA_WRONG_EA) assert(strstr(s,"wrong_EA=1"));
		if (cases[i].id==STATS) assert(!strstr(s," SCB_LINK"));
		if (cases[i].id==SCB_ZERO) assert(strstr(s,"omitted=unverified-peer"));
		if (cases[i].id==MLD_FAULT_DIFF_EA) {
			const char *line = strstr(s, "SCB u=0 query=02:AA:BB:CC:DD:08 ");
			assert(line && strstr(line, "unavailable\n") &&
			       (!strstr(line, "expected=aux-ea-on-primary") ||
			        strstr(line, "unavailable\n") < strstr(line, "expected=aux-ea-on-primary")));
			assert(strstr(s, "SCB u=0 query=02:AA:BB:CC:DD:04 ") &&
			       strstr(s, "expected=aux-ea-on-primary"));
		}
		if (cases[i].id==REAL_IMPL103) {
			assert(strstr(s,"source=assoc16 status=ok rc=0"));
			assert(strstr(s,"expected=1 id=0 id_match=no primary_id_match=yes"));
			assert(strstr(s,"mld_echo=absent") && strstr(s,"SCB_LINK slot=0 tx=1234"));
			assert(strstr(s,"expected=aux-unsupported") && strstr(s,"expected=aux-ea-on-primary"));
			assert(strstr(s,"peer_echo=absent") && strstr(s,"TID id=1 tid_ul=0xff tid_dl=0xff MSI_rows=1 differing_masks=0 scope=bss"));
		}
		if (cases[i].id==TWO_LINK_MLO || cases[i].id==TWO_LINK_MLO_1C) {
			assert(strstr(s,"TID id=0 tid_ul=0xff tid_dl=0xff MSI_rows=1 differing_masks=0 scope=bss"));
			assert(strstr(s,"TID id=1 tid_ul=0xff tid_dl=0xff MSI_rows=1 differing_masks=0 scope=bss"));
			assert(strstr(s,"TID id=2 tid_ul=0xff tid_dl=0xff MSI_rows=0 differing_masks=0 scope=bss"));
			assert(strstr(s,"RADIO done GETs=") && strstr(s," partial=0\n"));
		}
		if (cases[i].id==TWO_LINK_BAD_EA_MSI || cases[i].id==TWO_LINK_DIRTY_1C ||
		    cases[i].id==CAP_AP_ZOMBIE_ROW_FAIL_CLOSED) {
			assert(!strstr(s,"status=not-in-mlo") && !strstr(s,"STANDBY table=2"));
			if (cases[i].id==CAP_AP_ZOMBIE_ROW_FAIL_CLOSED)
				assert(strstr(s,"MSI table=2 row=0 ") && strstr(s,"aid=0x022c amt=27 ") &&
				       strstr(s," partial=1\n"));
		}
		if (cases[i].id==P5B_NON_U0_PRIM_S1) {
			assert(strstr(s,"SELECT u=0 ") && strstr(s,"status=not-in-mlo") &&
			       strstr(s,"TID_GET u=1 ") && strstr(s," partial=0\n"));
		}
		if (cases[i].id==P5B_NON_U0_PRIM_S2) {
			assert(strstr(s,"SELECT u=0 ") && strstr(s,"status=not-in-mlo") &&
			       strstr(s,"TID_GET u=2 ") && strstr(s," partial=0\n"));
		}
		if (cases[i].id==P5B_NON_U0_NO_PAP) {
			assert(strstr(s,"TID_GET u=1 ") && strstr(s,"assoc_mask=0x6"));
		}
		if (cases[i].id>=D3_4_EMPTY_CFG_ALIAS_01 && cases[i].id<=D3_4_EMPTY_CFG_ALIAS_02) {
			const char *p0 = strstr(s, "SELECT u=0 ");
			const char *p1 = strstr(s, "SELECT u=1 ");
			const char *p2 = strstr(s, "SELECT u=2 ");
			const char *nm = strstr(s, "status=not-in-mlo");
			assert(p0 && p1 && p2 && nm && p0 < p1 && p1 < p2);
			assert(strstr(s, " partial=0\n"));
			if (cases[i].id==D3_4_EMPTY_CFG_ALIAS_01)
				assert(nm > p2 && strstr(p0, "status=associated") < p1 && strstr(p1, "status=associated") < p2 && strstr(s, "TID_GET u=0 "));
			if (cases[i].id==D3_4_EMPTY_CFG_ALIAS_12)
				assert(nm > p0 && nm < p1 && strstr(p1, "status=associated") < p2 && strstr(p2, "status=associated") && strstr(s, "RADIO primary=1 GET-only fallback_from=0") && strstr(s, "TID_GET u=1 "));
			if (cases[i].id==D3_4_EMPTY_CFG_ALIAS_02)
				assert(nm > p1 && nm < p2 && strstr(p0, "status=associated") < p1 && strstr(p2, "status=associated") && strstr(s, "TID_GET u=0 "));
		}
		if (cases[i].id==CAP_AP_NON_U0_ZOMBIE_U2_EA) {
			assert(!strstr(s,"status=not-in-mlo") && !strstr(s,"STANDBY table=0") &&
			       strstr(s,"MSI table=0 row=0 ") && strstr(s,"aid=0x022c amt=27 ") &&
			       strstr(s,"MATCH target=u2 table=0 row=0 ") &&
			       strstr(s," partial=1\n"));
		}
		if (cases[i].id==CAP_AP_ZOMBIE_U2_HAS_U1_EA) {
			assert(!strstr(s,"status=not-in-mlo") && !strstr(s,"STANDBY table=2") &&
			       strstr(s,"MSI table=2 row=0 ") && strstr(s,"aid=0x022c amt=27 ") &&
			       strstr(s,"MATCH target=u1 table=2 row=0 ") &&
			       strstr(s," partial=1\n"));
		}
#ifdef RADIO_TEST_STANDALONE
		if (cases[i].id==P6B_BSS2_OFF_DOWN || cases[i].id==P6B_BSS2_OFF_UP_ADV) {
			assert(radio_flag_fopen_hits[2]==0 && radio_drvinfo_hits[2]==0 && radio_ioctl_hits[2]==0);
			assert(strstr(s,"SELECT u=2 ") && strstr(s,"status=bss_disabled") && strstr(s,"partial=0"));
		}
		if (cases[i].id==P6B_BSS2_OFF_IN_ASSOC) {
			assert(radio_flag_fopen_hits[2]==0 && radio_drvinfo_hits[2]==0 && radio_ioctl_hits[2]==0);
			assert(strstr(s,"partial=1"));
		}
		if (cases[i].id==RADIO2_OFF_DOWN || cases[i].id==RADIO2_OFF_UP_ADV) {
			assert(radio_flag_fopen_hits[2]==0 && radio_drvinfo_hits[2]==0 && radio_ioctl_hits[2]==0);
			assert(strstr(s,"SELECT u=2 ") && strstr(s,"status=radio_disabled") && strstr(s,"partial=0"));
		}
		if (cases[i].id==RADIO2_OFF_IN_ASSOC || cases[i].id==RADIO2_OFF_PAP_NONZERO) {
			assert(radio_flag_fopen_hits[2]==0 && radio_drvinfo_hits[2]==0 && radio_ioctl_hits[2]==0);
			assert(strstr(s,"partial=1"));
		}
		if (cases[i].id==IFACE0_DOWN_FALLBACK || cases[i].id==IFACE0_DOWN_REQUIRED) {
			assert(radio_drvinfo_hits[0]==0 && radio_ioctl_hits[0]==0);
			assert(strstr(s,"INFO u=0 dev=wl0 band=6 skipped=iface_down\n") &&
			       strstr(s,"INFO u=1 dev=wl1 ") && strstr(s,"INFO u=2 dev=wl2 ") &&
			       strstr(s,"TID_GET u=1 "));
		}
		if (cases[i].id==IFACE2_DRVINFO_FAIL) {
			assert(radio_drvinfo_hits[2]==1 && radio_ioctl_hits[2]==0);
		}
		if (cases[i].id==ALL_RADIOS_OFF) {
			assert(calls==0 &&
			       radio_flag_fopen_hits[0]==0 && radio_flag_fopen_hits[1]==0 && radio_flag_fopen_hits[2]==0 &&
			       radio_drvinfo_hits[0]==0 && radio_drvinfo_hits[1]==0 && radio_drvinfo_hits[2]==0 &&
			       radio_ioctl_hits[0]==0 && radio_ioctl_hits[1]==0 && radio_ioctl_hits[2]==0);
			assert(strstr(s,"RADIO done GETs=0 partial=1"));
		}
#endif
		free(s);
	}
	puts("PASS BT10 radio diagnostics: ID/EA/MLD conflicts, ambiguity, ABI lengths, redaction, peer-only TID, radio pregate, primary fallback, list and output bounds");
	return 0;
}
