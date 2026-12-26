#ifndef BT10_DIAG_RE_H
#define BT10_DIAG_RE_H

/* Node-side observation only. wlN in STA mode is the uplink, wlN.X
 * can be a local AP. Never enumerate its clients. The AP BSSID, not
 * the default gateway's MAC, identifies the upstream association. */
struct dre_path {
    int primary, map;
    unsigned eligible, connected, forwarding, valid, msi_fallback, bssid_err;
    unsigned bssid_invalid, assoc_unsup, msi_checked_empty;
    bdr_mac bssid[3];
};

static int dre_unit(const char *key)
{
    const char *s=nvram_get(key);
    return s && !strncmp(s,"wl",2) && s[2]>='0' && s[2]<='2' && !s[3] ? s[2]-'0':-1;
}

static int dre_listed(const char *key,const char *dev)
{
    const char *s=nvram_get(key);
    while(s && *s){
        s+=strspn(s," ");
        size_t n=strcspn(s," ");
        if(n==strlen(dev) && !memcmp(s,dev,n)) return 1;
        s+=n;
    }
    return 0;
}

static void dre_radio(FILE *out,struct dre_path *p,int u) __attribute__((noinline));
static void dre_radio(FILE *out,struct dre_path *p,int u)
{
    struct bdr_table *t=&bdr.tab[u];
    char *dev=t->dev,leaf[64];
    int id=-1,ap=-1,bss_ap=-1,radio_ap=-1,apsta=-1,wet=-1;
    t->id=-1;
    snprintf(dev,sizeof(t->dev),"wl%d",u);
    int listed=dre_listed("sta_ifnames",dev),phy=dre_listed("sta_phy_ifnames",dev);
    snprintf(leaf,sizeof(leaf),"brif/%s/port_no",dev);
    long long port=counter("br0",leaf);
    snprintf(leaf,sizeof(leaf),"brif/%s/state",dev);
    long long state=counter("br0",leaf);
    int forward=port>0 && state==BR_STATE_FORWARDING && counter(dev,"ifindex")>0;
    const char *skip_reason=NULL;
    if(!bdr_radio_iface_check(u,dev,&skip_reason)){
        if(forward) p->forwarding|=1u<<u;
        fprintf(out,"RE_PORT unit=%d band=%s dev=%s skipped=%s sta_ifnames=%d sta_phy_ifnames=%d br0_port=%lld state=%lld forwarding=%d\n",
            u,u==0?"6":u==1?"5":"2.4",dev,skip_reason,listed,phy,port,state,forward);
        fprintf(out,"PARENT unit=%d dev=%s skipped=%s\n",u,dev,skip_reason);
        if(!strcmp(skip_reason,"radio_disabled")){
            if(forward || u==p->primary) bdr.partial=1;
        } else {
            if(forward || listed || u==p->primary) bdr.partial=1;
        }
        return;
    }
    int unit_rc=wl_ioctl(dev,WLC_GET_INSTANCE,&id,sizeof(id));
    /* Use per-BSS "ap" iovar; WLC_GET_AP returns radio-wide APSTA flag. */
    int bss_ap_rc=wl_iovar_getint(dev,"ap",&bss_ap);
    int radio_ap_rc=wl_ioctl(dev,WLC_GET_AP,&radio_ap,sizeof(radio_ap));
    int mode_rc=!bss_ap_rc ? 0 : radio_ap_rc;
    if(!bss_ap_rc) ap=bss_ap;
    else if(!radio_ap_rc) ap=radio_ap;
    if(wl_iovar_getint(dev,"apsta",&apsta)) apsta=-1;
    if(wl_iovar_getint(dev,"wet",&wet) && wl_iovar_getint(dev,"wet_enab",&wet)) wet=-1;
    fprintf(out,"RE_PORT unit=%d band=%s dev=%s instance=%d instance_rc=%d ap=%d mode_rc=%d "
        "bss_ap=%d radio_ap=%d apsta=%d wet=%d sta_ifnames=%d sta_phy_ifnames=%d br0_port=%lld state=%lld forwarding=%d\n",u,
        u==0?"6":u==1?"5":"2.4",dev,id,unit_rc,ap,mode_rc,bss_ap,radio_ap,apsta,wet,listed,phy,port,state,forward);
    netdev(out,dev);
    if(unit_rc || mode_rc || id!=u || (ap!=1 && ap!=0)){
        fprintf(out,"PARENT unit=%d unavailable=interface_or_mode\n",u);
        bdr.partial=1;
        return;
    }
    if(ap){
        fprintf(out,"PARENT unit=%d skipped=AP_mode\n",u);
        if(u==p->primary) bdr.partial=1;
        return;
    }
    if(!listed || !phy) bdr.partial=1;
    if(!listed && !phy && u!=p->primary){
        fprintf(out,"PARENT unit=%d skipped=unlisted_STA\n",u);
        return;
    }
    if(listed && phy) p->eligible|=1u<<u;
    if(forward) p->forwarding|=1u<<u;
    bdr_mac ea={{0}};
    int rc=wl_ioctl(dev,WLC_GET_BSSID,&ea,sizeof(ea));
    if(rc || !bdr_valid(&ea)){
        int empty=0;
        if(!rc){
            if(bdr_zero(&ea)) empty=1;
            else p->bssid_invalid|=1u<<u;
        } else {
            struct { uint32 count; bdr_mac ea[512]; } *list=calloc(1,sizeof(*list));
            if(list){
                list->count=512;
                errno=0;
                int arc=wl_ioctl(dev,WLC_GET_ASSOCLIST,list,(int)sizeof(*list));
                if(!arc && !list->count) empty=1;
                else if(arc && (arc==-EOPNOTSUPP || errno==EOPNOTSUPP)) p->assoc_unsup|=1u<<u;
                free(list);
            }
        }
        fprintf(out,"PARENT unit=%d bssid_rc=%d status=%s\n",u,rc,empty?"not_associated":"unknown");
        if(!empty || forward || u==p->primary) p->bssid_err|=1u<<u;
        return;
    }
    p->connected|=1u<<u;
    p->bssid[u]=bdr.cfg[u]=ea;
    struct bdr_station *s=&t->sta;
    bdr_station_read(u,&ea,"BSSID",s);
    sta_info_t *v=&s->v;
    scb_val_t rssi={0};
    rssi.ea=ea;
    int rrc=wl_ioctl(dev,WLC_GET_RSSI,&rssi,sizeof(rssi));
    int rate=0,rate_rc=wl_ioctl(dev,WLC_GET_RATE,&rate,sizeof(rate));
    fprintf(out,"PARENT unit=%d BSSID=" MAC_FMT " rssi_rc=%d",u,MAC_ARG(ea.octet),rrc);
    int signal=(int32_t)rssi.val;
    if(!rrc && signal<0 && signal>-127) fprintf(out," rssi_dbm=%d",signal);
    else fputs(" rssi_dbm=unavailable",out);
    if(!rate_rc && rate>0) fprintf(out," rate_500kbps=%d\n",rate);
    else fprintf(out," rate_500kbps=unavailable rate_rc=%d\n",rate_rc);
    if(v->len>=offsetof(sta_info_t,peer_mld)+sizeof(v->peer_mld) &&
       bdr_eq(&v->ea,&ea) && (v->flags&WL_STA_ASSOC) && (v->aid&0x3fff))
        p->valid|=1u<<u;
    else bdr.partial=1;
}

/* Fallback for MLO aux STA radios if WLC_GET_BSSID failed despite an active
 * driver MSI row for the verified parent MLD. Read-only and bounded.
 * Returns 0 on clean empty/recovered result, -1 on any malformed/stray row. */
static int dre_msi_fallback(FILE *out,struct dre_path *p,int u,const bdr_mac *parent_mld)
{
    struct bdr_table *t=&bdr.tab[u];
    bdr_info *m=(void *)t->raw.bytes;
    bdr_mac ea={{0}};
    int hits=0;
    if(bdr_mlo(u,NULL,m,sizeof(t->raw)) || m->ver!=WL_MLO_INFO_VER_1 ||
       m->len>sizeof(t->raw) || !m->num_links || m->num_links>3 ||
       m->no_of_mlo_scb>WL_MAX_MLO_SCB ||
       m->len<offsetof(bdr_info,msi)+m->no_of_mlo_scb*sizeof(bdr_row))
        return -1;
    for(int i=0;i<m->no_of_mlo_scb;i++){
        bdr_row *r=&m->msi[i];
        if(bdr_zero(&r->ea) && bdr_zero(&r->peer_mld_addr)) continue;
        if(!bdr_eq(&r->peer_mld_addr,parent_mld) || !bdr_valid(&r->ea)){
            if(!bdr_valid(&r->peer_mld_addr) || !bdr_valid(&r->ea))
                bdr.partial=1;
            return -1;
        }
        if(hits++ && !bdr_eq(&ea,&r->ea)) return -1;
        ea=r->ea;
    }
    if(hits==0){
        p->msi_checked_empty|=1u<<u;
        return 0;
    }
    if(hits!=1) return -1;
    struct bdr_station s={0};
    if(!bdr_station_read(u,&ea,"MSI", &s) || !bdr_eq(&s.v.peer_mld,parent_mld) ||
       !(s.v.aid&0x3fff))
        return -1;
    t->sta=s;
    p->connected|=1u<<u;
    p->valid|=1u<<u;
    p->msi_fallback|=1u<<u;
    p->bssid[u]=bdr.cfg[u]=ea;
    scb_val_t rssi={0};
    rssi.ea=ea;
    int rrc=wl_ioctl(t->dev,WLC_GET_RSSI,&rssi,sizeof(rssi));
    int rate=0,rate_rc=wl_ioctl(t->dev,WLC_GET_RATE,&rate,sizeof(rate));
    fprintf(out,"PARENT unit=%d source=MSI_fallback BSSID=" MAC_FMT " rssi_rc=%d",u,MAC_ARG(ea.octet),rrc);
    int signal=(int32_t)rssi.val;
    if(!rrc && signal<0 && signal>-127) fprintf(out," rssi_dbm=%d",signal);
    else fputs(" rssi_dbm=unavailable",out);
    if(!rate_rc && rate>0) fprintf(out," rate_500kbps=%d\n",rate);
    else fprintf(out," rate_500kbps=unavailable rate_rc=%d\n",rate_rc);
    return 0;
}

/* A BSS-scoped INFO reply may contain only that interface. Verify
 * same self-MLD, unit and STA mode. Do not substitute a unit for an ID. */
static int dre_mapping(int u,bdr_info *root)
{
    bdr_info *local=bdr.tab[u].m;
    int id=-1;
    bdr_mac link={{0}};
    if(!root || !bdr_valid(&root->self_mld_addr) || !root->enab || !root->mlo_active) return -1;
    for(int k=0;k<2;k++){
        bdr_info *m=k?local:root;
        if(!m || (k && m==root)) continue;
        if(!m->enab || !m->mlo_active || m->mld_unit!=root->mld_unit ||
           !bdr_eq(&root->self_mld_addr,&m->self_mld_addr)) return -1;
        int seen=0;
        for(int i=0;i<m->num_links;i++){
            wl_mlo_link_info_v1_t *l=&m->mli[i];
            if(l->wlc_unit!=u) continue;
            if(seen++ || l->bsscfg_unit || l->link_id>=8 ||
               l->mode!=WL_MLO_LINK_MODE_STA || !bdr_valid(&l->link_addr) ||
               (id>=0 && (id!=l->link_id || !bdr_eq(&link,&l->link_addr)))) return -1;
            id=l->link_id;
            link=l->link_addr;
        }
        if(!seen && (k || root->num_links!=1)) return -1;
    }
    return id;
}

/* Count disagreements without normalizing the driver rows. A good STA
 * counter sample cannot by itself establish a valid TID/link mapping. */
static void dre_evidence(FILE *out,int u)
{
    struct bdr_table *t=&bdr.tab[u];
    int hits=0,wrong_id=0,primary_hits=0,wrong_peer=0,wrong_aid=0,other_ea=0,duplicates=0;
    int primary_id=bdr_primary_scb_id();
    for(int k=0;k<3;k++){
        bdr_info *m=bdr.tab[k].m;
        int seen=0;
        if(!m) continue;
        for(int i=0;i<m->no_of_mlo_scb;i++){
            bdr_row *r=&m->msi[i];
            int same_group=bdr_valid(&bdr.mld) && bdr_eq(&r->peer_mld_addr,&bdr.mld);
            if(!bdr_eq(&r->ea,&t->sta.ea)){
                if(same_group && r->scb_link_id==t->id) other_ea++;
                continue;
            }
            hits++;
            if(seen++) duplicates++;
            if(t->id>=0 && r->scb_link_id!=t->id) wrong_id++;
            if(primary_id>=0 && r->scb_link_id==(unsigned)primary_id &&
               (r->assoc_linkid_bmp & (1u << primary_id))) primary_hits++;
            if(bdr_valid(&bdr.mld) && !same_group) wrong_peer++;
            if((t->sta.v.aid&0x3fff) && ((r->aid^t->sta.v.aid)&0x3fff)) wrong_aid++;
        }
    }
    fprintf(out,"RE_MSI unit=%d EA_rows=%d duplicate_in_table=%d other_id=%d primary_id_hits=%d "
        "peer_not_parent_MLD=%d aid14_mismatch=%d same_group_and_id_other_EA=%d\n",
        u,hits,duplicates,wrong_id,primary_hits,wrong_peer,wrong_aid,other_ea);
}

/* Select known counters from a private BHD snapshot. Never reproduce an
 * arbitrary suffix, a downstream observer or unrelated configuration. */
static int dre_fields(FILE *out,char *row,unsigned mask)
{
    static const char *const keys[]={
        "tx_kbit","rx_kbit","q_kbit","rtt_us","backlog","drops","dt_ms","retry",
        "prev_kbit","rate_kbit","air_busy","saved_kbit","coverage_pct","active_mask",
        "rtt_p95_us","rtt_n","local_busy","tx_bytes","q_bytes","air_us","qos","coexist",
        "cov30","cov_n","share_pct","filled","direct",NULL};
    char *save=NULL,*s;
    int state=0,reason=0,coverage=0,active=0;
    for(s=strtok_r(row," ",&save);s;s=strtok_r(NULL," ",&save)){
        char *v=strchr(s,'=');
        if(!v || !v[1]) continue;
        *v++=0;
        if(!strcmp(s,"state") || !strcmp(s,"reason")){
            if(strlen(v)>24 || v[strspn(v,"abcdefghijklmnopqrstuvwxyz-")]) continue;
            if(!strcmp(s,"state")) state++;
            else reason++;
            fprintf(out," %s=%s",s,v);
            continue;
        }
        const char *digits=v+(*v=='-');
        if(!*digits || strlen(digits)>20 || digits[strspn(digits,"0123456789")]) continue;
        for(int i=0;keys[i];i++) if(!strcmp(keys[i],s)){
            if(!strcmp(s,"coverage_pct")) coverage++;
            if(!strcmp(s,"active_mask") && strlen(v)==1 && *v>'0' && *v<='7' &&
               !((unsigned)(*v-'0') & ~mask)) active++;
            fprintf(out," %s=%s",s,v);
            break;
        }
    }
    fputc('\n',out);
    return state==1 && reason==1 && coverage==1 && active==1;
}

/* Check the complete upstream group key emitted by bt10_bh_topology.
 * Only the current primary's uplink may report the aggregate. A stale
 * snapshot is labelled and never treated as evidence of current coverage. */
static int dre_queue(FILE *out,const struct dre_path *p,int identity)
{
    int expected=bhd_expected_running();
    char *text=read_snapshot(QUEUE_FILE),*save=NULL,*line=text?strtok_r(text,"\n",&save):NULL;
    int ports=0,n=0,observations=0,uplink_exempt=0;
    long long stamp=0;
    char tail;
    if(!line || sscanf(line,"uptime_ms=%lld ports=%d%c",&stamp,&ports,&tail)!=2 ||
       stamp<=0 || ports<0 || ports>24){
        free(text);
        if(!expected){
            fputs("RE_BHD skipped=disabled\n",out);
            return 0;
        }
        fputs("RE_BHD unavailable=missing_or_invalid_snapshot\n",out);
        return 1;
    }
    long long age=mono_ms()-stamp;
    int fresh=age>=0 && age<=6000;
    unsigned found=0,rejected=0;
    fprintf(out,"RE_BHD age_ms=%lld fresh=%d total_ports=%d direction=up\n",age,fresh,ports);
    char group[32]="";
    if(identity && p->primary>=0){
        const char *fmt="u%02x%02x%02x%02x%02x%02x-%02x%02x%02x%02x%02x%02x-%x";
        snprintf(group,sizeof(group),fmt,MAC_ARG(p->bssid[p->primary].octet),MAC_ARG(bdr.mld.octet),p->connected&7u);
    }
    while((line=strtok_r(NULL,"\n",&save)) && n++<24){
        char dev[16],id[32];
        unsigned links;
        if(!strncmp(line,"node ",5)){ observations++; continue; }
        if(!strncmp(line,"uplink ",7)){
            char udev[16], ureason[32], udetail[64]="";
            observations++;
            if(strlen(line)<=1024 &&
               !line[strspn(line,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_ =.-")] &&
               sscanf(line,"uplink dev=%15s reason=%31s",udev,ureason)==2){
                const char *dp=strstr(line," detail=");
                if(dp) sscanf(dp," detail=%63s",udetail);
                fprintf(out,"RE_BHD fresh=%d uplink dev=%s reason=%s%s%s\n",
                        fresh,udev,ureason,udetail[0]?" detail=":"",udetail);
                if(!strcmp(ureason,"wired") || !strcmp(ureason,"onboarding"))
                    uplink_exempt=1;
            } else {
                rejected++;
            }
            continue;
        }
        if(strncmp(line,"up ",3)) continue;
        if(!identity || p->primary<0) continue;
        if(strlen(line)>1024 || line[strspn(line,"abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_ =.-")] ||
           sscanf(line,"up dev=%15s links=%u group=%31s",dev,&links,id)!=3 ||
           strcmp(id,group) || links!=(unsigned)__builtin_popcount(p->connected) ||
           strncmp(dev,"wl",2) || dev[2]<'0' || dev[2]>'2' || dev[3]){
            rejected++;
            continue;
        }
        unsigned bit=1u<<(dev[2]-'0');
        if(!(bit&p->connected&p->forwarding) || (found&bit)){
            rejected++;
            continue;
        }
        found|=bit;
        fprintf(out,"RE_BHD fresh=%d up dev=%s links=%u group=%s",fresh,dev,links,id);
        if(!dre_fields(out,line,p->connected)) rejected++;
    }
    if(!identity || p->primary<0){
        if(!uplink_exempt) fputs("RE_BHD omitted=unverified_parent\n",out);
        free(text);
        if(!expected) return 0;
        return !(fresh && !rejected && uplink_exempt && n<=24 && n==ports+observations);
    }
    fprintf(out,"RE_BHD selected_units=0x%x rejected_up=%u\n",found,rejected);
    if(!found && !uplink_exempt){
        if(!expected) fputs("RE_BHD skipped=disabled\n",out);
        else fputs("RE_BHD unavailable=no_matching_uplink\n",out);
    }
    free(text);
    if(!expected) return 0;
    if(!found && uplink_exempt)
        return !fresh || rejected || n>24 || n!=ports+observations;
    return !fresh || !found || rejected || n>24 || n!=ports+observations;
}

static int diag_re_snapshot(FILE *out,int round) __attribute__((noinline));
static int diag_re_snapshot(FILE *out,int round)
{
    static struct delta previous[3];
    static int last_round;
    struct dre_path p={0};
    memset(&bdr,0,sizeof(bdr));
    bdr.out=out;
    bdr.sta_mode=1;
    const char *role=nvram_get("re_mode");
    if(round<=1 || last_round!=round-1 || !role || strcmp(role,"1"))
        memset(previous,0,sizeof(previous));
    last_round=round;
    if(!role || strcmp(role,"1")){
        fputs("RE unavailable=not_a_node\n",out);
        return 1;
    }
    p.primary=dre_unit("amas_ifname");
    p.map=dre_unit("mlo_map");
    fprintf(out,"RE round=%d amas_unit=%d mlo_map_unit=%d source=STA tx_direction=up\n",round,p.primary,p.map);
    netdev(out,"br0");
    for(int u=0;u<3;u++) dre_radio(out,&p,u);
    if(p.primary>=0 && (p.valid&(1u<<p.primary)) && bdr_valid(&bdr.tab[p.primary].sta.v.peer_mld)){
        bdr_mac parent_mld=bdr.tab[p.primary].sta.v.peer_mld;
        for(int u=0;u<3;u++)
            if(u!=p.primary && (p.eligible&(1u<<u)) && !(p.connected&(1u<<u)))
                if(dre_msi_fallback(out,&p,u,&parent_mld)<0) bdr.partial=1;
    }
    int multi=__builtin_popcount(p.connected)>1;
    int anchor=p.primary>=0 && (p.connected&(1u<<p.primary));
    int mapped=p.map>=0 && (p.connected&(1u<<p.map));
    int conflict=0;
    bdr_mac mld={{0}};
    for(int u=0;u<3;u++) if(p.valid&(1u<<u)){
        bdr_mac *peer=&bdr.tab[u].sta.v.peer_mld;
        if(!bdr_valid(peer)){
            if(multi || !bdr_zero(peer)) conflict=1;
            continue;
        }
        if(bdr_valid(&mld) && !bdr_eq(&mld,peer)) conflict=1;
        mld=*peer;
    }
    int mlo=multi || bdr_valid(&mld);
    if(mlo){
        fputs("RE_INFO MLI.BSSID=local_STA_address PARENT.BSSID=upstream_AP\n",out);
        for(int u=0;u<3;u++) if(p.connected&(1u<<u)) bdr_table_read(u);
        for(int u=0;u<3;u++) if((p.connected&(1u<<u)) && bdr_local(&p.bssid[u])){
            fprintf(out,"RE_LINK unit=%d unavailable=BSSID_is_local\n",u);
            p.connected&=~(1u<<u);
            p.valid&=~(1u<<u);
            p.msi_fallback&=~(1u<<u);
            memset(&p.bssid[u],0,sizeof(p.bssid[u]));
            memset(&bdr.cfg[u],0,sizeof(bdr.cfg[u]));
            memset(&bdr.tab[u].sta,0,sizeof(bdr.tab[u].sta));
            bdr.partial=1;
            conflict=1;
        }
        anchor=p.primary>=0 && (p.connected&(1u<<p.primary));
        mapped=p.map>=0 && (p.connected&(1u<<p.map));
        if(!mapped || bdr_local(&mld)) conflict=1;
    }
    bdr.primary=mapped?p.map:anchor?p.primary:0;
    if(!conflict) bdr.mld=mld;
    if(mlo && mapped && !conflict && bdr_valid(&bdr.mld) && bdr.tab[p.map].m){
        bdr.tab[bdr.primary].id=dre_mapping(bdr.primary,bdr.tab[p.map].m);
        unsigned assoc_mask=bdr_peer_assoc_mask();
        for(int u=0;u<3;u++){
            if(u==p.primary || (p.connected&(1u<<u)) || !(p.bssid_err&(1u<<u))) continue;
            if(!(p.assoc_unsup&(1u<<u)) || (p.bssid_invalid&(1u<<u)) ||
               (p.forwarding&(1u<<u)) || !(p.msi_checked_empty&(1u<<u))) continue;
            int uid=bdr_link_id(u);
            if(uid>=0 && assoc_mask && !(assoc_mask & (1u << uid))){
                p.bssid_err&=~(1u<<u);
                bdr.not_in_mlo[u]=1;
                fprintf(out,"PARENT unit=%d status=not-in-mlo\n",u);
            }
        }
    }
    if(p.bssid_err & ~p.connected) bdr.partial=1;
    unsigned ids=0;
    for(int u=0;u<3;u++){
        struct bdr_table *t=&bdr.tab[u];
        if(!(p.connected&(1u<<u))) continue;
        t->id=mlo && mapped ? dre_mapping(u,bdr.tab[p.map].m):-1;
        if(mlo && t->id<0) conflict=1;
        if(t->id>=0){
            if(ids&(1u<<t->id)) conflict=1;
            ids|=1u<<t->id;
        }
        for(int v=0;v<u;v++)
            if(bdr_eq(&p.bssid[u],&p.bssid[v])) conflict=1;
        if(!mlo && (p.valid&(1u<<u))) t->sta.status="associated-single";
        fprintf(out,"RE_LINK unit=%d id=%d kind=%s\n",u,t->id,mlo?"MLI":"single_BSS0");
        bdr_sta_report(u,&t->sta);
        if(p.valid&(1u<<u)) bdr_bs_data(u,&t->sta.ea);
        if(mlo) dre_evidence(out,u);
    }
    if(mlo){
        for(int u=0;u<3;u++) if(bdr.tab[u].m) bdr_rows(u);
        if(mapped && bdr_valid(&bdr.mld)){
            for(int u=0;u<3;u++) if(p.connected&(1u<<u)){
                bdr_stats(u,&bdr.mld);
                bdr_mac *ea=&p.bssid[u];
                if(bdr_eq(&bdr.mld,ea) || !bdr_confirmed(ea)) continue;
                bdr_stats(p.map,ea);
                if(p.map!=u) bdr_stats(u,ea);
            }
            bdr_tid();
        } else fputs("RE SCB TID_GET skipped=no_unambiguous_parent_MLD\n",out);
    }
    for(int u=0;u<3;u++) if((p.connected&(1u<<u)) && !(p.msi_fallback&(1u<<u))){
        bdr_mac check={{0}};
        if(wl_ioctl(bdr.tab[u].dev,WLC_GET_BSSID,&check,sizeof(check)) ||
           !bdr_eq(&check,&p.bssid[u]) || bdr_local(&check)){
            fprintf(out,"RE_LINK unit=%d unavailable=BSSID_changed_or_unverified\n",u);
            conflict=1;
        }
    }
    int identity=anchor && !conflict && p.valid==p.connected && (!mlo || bdr_valid(&bdr.mld));
    fprintf(out,"RE_PATH connected_units=0x%x verified_STA_units=0x%x forwarding_units=0x%x "
        "link_ids=0x%x parent_MLD=" MAC_FMT " station_identity=%s\n",p.connected,p.valid,p.forwarding,
        ids,MAC_ARG(bdr.mld.octet),identity?"consistent":"unverified");
    if(!identity || !(p.forwarding&(1u<<p.primary))) bdr.partial=1;
    for(unsigned u=0;u<3;u++){
        if(!identity || !(p.valid&(1u<<u))){
            memset(&previous[u],0,sizeof(previous[u]));
            if(p.connected&(1u<<u)) fprintf(out,"DELTA path=parent unit=%u unavailable=parent_identity\n",u);
            continue;
        }
        struct bdr_table *t=&bdr.tab[u];
        if(!(t->sta.v.flags&WL_STA_SCBSTATS)) bdr.partial=1;
        delta(out,"parent",(int)u,mlo?t->id:0,&previous[u],&t->sta.v);
    }
    bdr.partial|=dre_queue(out,&p,identity);
    fprintf(out,"RE_END partial=%d\n",bdr.partial);
    return bdr.partial || ferror(out);
}

#endif
