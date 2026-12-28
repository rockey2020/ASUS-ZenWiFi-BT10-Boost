/* One command, a fixed-size request and a bounded report. No remote command
 * arguments, files, credentials or tunnels. Both ends independently verify
 * the paired LAN peer. Only authenticated TLS 1.3 sessions can start work. */
#ifndef _GNU_SOURCE
#define _GNU_SOURCE
#endif
#include <arpa/inet.h>
#include <errno.h>
#include <fcntl.h>
#include <net/if.h>
#include <openssl/hmac.h>
#include <openssl/err.h>
#include <openssl/ssl.h>
#include <poll.h>
#include <signal.h>
#include <stdlib.h>
#include <stdio.h>
#include <string.h>
#include <sys/file.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>
#include "../shared/bt10_probe.h"
#include "bt10_diag_peer.h"

extern char *nvram_get(const char *);
extern int nvram_set(const char *,const char *);
extern int nvram_commit(void);
extern int notify_rc(const char *);
extern char *get_lan_hwaddr(void);
#define D_PORT 47963
#define D_ID "bt10-report-v1"
#define D_SIZE 32
#define D_REQ 18
#define D_REPLY_MS 9000
#define D_MU_MAX_PAYLOAD 256
#define D_MU_MAX_UNITS 16
#define D_MU_SYNC_MS 3500
#define D_MU_HDR_TAIL ":BT10SYNC"
struct diag_peer {
    int fd;
    SSL *ssl;
    unsigned char secret[D_SIZE];
    char mac[D_REQ];
    uint32_t addr;
};

static long long d_now(void)
{
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC,&t);
    return (long long)t.tv_sec*1000+t.tv_nsec/1000000;
}
static int d_wait(int fd,short events,long long until)
{
    struct pollfd p={.fd=fd,.events=events};
    for(;;){
        long long left=until-d_now();
        if(left<=0) return 0;
        int n=poll(&p,1,(int)left);
        if(n<0 && errno==EINTR) continue;
        return n==1 && (p.revents&events);
    }
}
static const char *d_nv(const char *k)
{
    const char *s=nvram_get(k);
    return s?s:"";
}
static int d_node(void)
{
    return !strcmp(d_nv("re_mode"),"1") && strcmp(d_nv("no_service"),"1");
}

/* Derive a separate TLS key for this endpoint; never forward the mesh key,
 * use a group identifier alone, or fall back to a Wi-Fi / login password. */
static int d_key(const char *mac,unsigned char key[D_SIZE])
{
    char context[96];
    const char *g=d_nv("cfg_group");
    if(!*g || strlen(g)>32) return 0;
    int n=snprintf(context,sizeof(context),D_ID "/%s/%s",g,mac);
    const char *k=d_nv("cfg_key");
    size_t size=strlen(k);
    unsigned int len=0;
    if(n<=0 || n>=(int)sizeof(context) || size<16 || size>64 || strspn(k,(char[]){k[0],0})==size)
        return 0;
    return HMAC(EVP_sha256(),k,(int)size,(unsigned char*)context,n,key,&len) && len==D_SIZE;
}
static unsigned int d_psk_server(SSL *ssl,const char *identity,unsigned char *key,unsigned int size)
{
    struct diag_peer *p=SSL_get_app_data(ssl);
    if(!identity || strcmp(identity,D_ID) || size<D_SIZE || !p) return 0;
    memcpy(key,p->secret,D_SIZE);
    return D_SIZE;
}
static unsigned int d_psk_client(SSL *ssl,const char *hint,char *id,unsigned int n,
                                 unsigned char *key,unsigned int size)
{
    (void)hint;
    if(n<sizeof(D_ID)) return 0;
    memcpy(id,D_ID,sizeof(D_ID));
    return d_psk_server(ssl,id,key,size);
}
static int d_more(struct diag_peer *p,int rc,long long until)
{
    int why=SSL_get_error(p->ssl,rc);
    if(why!=SSL_ERROR_WANT_WRITE && why!=SSL_ERROR_WANT_READ) return 0;
    return d_wait(p->fd,why==SSL_ERROR_WANT_WRITE?POLLOUT:POLLIN,until);
}
static void d_close(struct diag_peer *p)
{
    if(p->ssl){
        SSL_shutdown(p->ssl);
        SSL_free(p->ssl);
    }
    if(p->fd>=0) close(p->fd);
    OPENSSL_cleanse(p,sizeof(*p));
    p->fd=-1;
}
static int d_tls(struct diag_peer *p,int server,long long until)
{
    SSL_CTX *ctx=SSL_CTX_new(TLS_method());
    if(!ctx) return 0;
    /* No certificate fallback or tickets. TLS 1.3 external PSKs with SHA-256. */
    SSL_CTX_set_options(ctx,SSL_OP_NO_TICKET|SSL_OP_NO_COMPRESSION);
    SSL_CTX_set_session_cache_mode(ctx,SSL_SESS_CACHE_OFF);
    if(server) SSL_CTX_set_psk_server_callback(ctx,d_psk_server);
    else SSL_CTX_set_psk_client_callback(ctx,d_psk_client);
    if(SSL_CTX_set_min_proto_version(ctx,TLS1_3_VERSION) &&
       SSL_CTX_set_max_proto_version(ctx,TLS1_3_VERSION) &&
       SSL_CTX_set_ciphersuites(ctx,"TLS_AES_128_GCM_SHA256") &&
       SSL_CTX_set_num_tickets(ctx,0))
        p->ssl=SSL_new(ctx);
    SSL_CTX_free(ctx);
    if(!p->ssl || !SSL_set_fd(p->ssl,p->fd)) return 0;
    SSL_set_app_data(p->ssl,p);
    if(server) SSL_set_accept_state(p->ssl); else SSL_set_connect_state(p->ssl);
    do {
        ERR_clear_error();
        int rc=SSL_do_handshake(p->ssl);
        if(rc==1) return SSL_session_reused(p->ssl)==1;
        if(!d_more(p,rc,until)) return 0;
    } while(d_now()<until);
    return 0;
}
static int d_io(struct diag_peer *p,int write_mode,void *data,int len,long long until)
{
    unsigned char *b=data;
    while(len>0 && d_now()<until){
        ERR_clear_error();
        int n=write_mode?SSL_write(p->ssl,b,len):SSL_read(p->ssl,b,len);
        if(n<=0){if(!d_more(p,n,until)) return 0;}
        else {b+=n;len-=n;}
    }
    return !len;
}

/* Bind to the actual bridge even on a DHCP-configured repeater. */
static int d_lan(int fd,uint32_t target,uint32_t *local)
{
    struct ifreq q={.ifr_name="br0"};
    if(setsockopt(fd,SOL_SOCKET,SO_BINDTODEVICE,"br0",4) ||
       ioctl(fd,SIOCGIFADDR,&q)) return 0;
    *local=((struct sockaddr_in *)&q.ifr_addr)->sin_addr.s_addr;
    if(ioctl(fd,SIOCGIFNETMASK,&q)) return 0;
    return bt10_on_lan(ntohl(target),ntohl(*local),
        ntohl(((struct sockaddr_in *)&q.ifr_netmask)->sin_addr.s_addr));
}
static int d_resolve(uint32_t *cap,char mac[18])
{
    struct in_addr a;
    if(!d_node() || !bt10_probe_mac(get_lan_hwaddr(),mac)) return 0;
    const char *ip=d_nv("cfg_masterip");
    if(!*ip || !strcmp(ip,"0.0.0.0")) a.s_addr=diag_peer_table_cap(mac);
    else if(inet_pton(AF_INET,ip,&a)!=1) return 0;
    if(!bt10_private_ip(ntohl(a.s_addr))) return 0;
    *cap=a.s_addr;
    return 1;
}

struct diag_peer *diag_peer_start(const char *mac,uint32_t ipv4,const char **reason)
{
    struct sockaddr_in sa={.sin_family=AF_INET,.sin_port=htons(D_PORT),.sin_addr.s_addr=ipv4};
    struct diag_peer *p=calloc(1,sizeof(*p));
    uint32_t local;
    *reason="endpoint_unavailable";
    if(!p) return NULL;
    p->fd=-1;
    if(d_node() || !bt10_probe_mac(mac,p->mac) || !ipv4) goto fail;
    *reason="mesh_key_unavailable";
    if(!d_key(mac,p->secret)) goto fail;
    p->addr=ipv4;
    *reason="not_on_lan";
    p->fd=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    if(p->fd<0 || !d_lan(p->fd,ipv4,&local)) goto fail;
    *reason="node_unreachable_or_older_firmware";
    long long until=d_now()+3200;
    if(connect(p->fd,(struct sockaddr*)&sa,sizeof(sa))){
        int err=0;
        socklen_t n=sizeof(err);
        if(errno!=EINPROGRESS || !d_wait(p->fd,POLLOUT,until) ||
           getsockopt(p->fd,SOL_SOCKET,SO_ERROR,&err,&n) || err) goto fail;
    }
    *reason="peer_authentication_failed";
    if(!d_tls(p,0,until)) goto fail;
    *reason="node_request_failed";
    if(!d_io(p,1,p->mac,D_REQ,until)) goto fail;
    return p;
fail:
    d_close(p);
    free(p);
    return NULL;
}
static int d_recv(struct diag_peer *p,char *buf,const char **reason)
{
    /* Header contains the serving device identity, status and payload size.
     * One fresh TLS connection per job, with no shared response spool. */
    long long until=d_now()+D_REPLY_MS;
    unsigned char h[D_REQ+5];
    uint32_t len;
    *reason="node_timeout_or_disconnect";
    if(!d_io(p,0,h,sizeof(h),until)) return -1;
    *reason="node_reply_invalid";
    if(memcmp(h,p->mac,D_REQ) || h[D_REQ]>1) return -1;
    memcpy(&len,h+D_REQ+1,sizeof(len));
    len=ntohl(len);
    if(!len || len>DIAG_RE_LIMIT || !d_io(p,0,buf,len,until) || memchr(buf,0,len)) return -1;
    for(unsigned i=0;i<len;i++) if(buf[i]!='\n' && buf[i]!='\t' && (buf[i]<32 || buf[i]>126)) return -1;
    buf[len]=0;
    *reason=h[D_REQ]?"incomplete":"ok";
    return h[D_REQ];
}
int diag_peer_finish(struct diag_peer *p,char *buf,const char **reason)
{
    int state=-1;
    if(buf) state=d_recv(p,buf,reason);
    d_close(p);
    free(p);
    return state;
}

struct d_mu_item {
    int unit;
    int nband;
    int val;
    int mapped;
};
struct d_mu_local {
    int unit;
    int nband;
    int assigned;
    int val;
    int dirty;
};
struct d_mu_ctx {
    char payload[D_MU_MAX_PAYLOAD+1];
    struct d_mu_item items[D_MU_MAX_UNITS];
    struct d_mu_local locals[D_MU_MAX_UNITS];
    int cap_idx[D_MU_MAX_UNITS];
    int loc_idx[D_MU_MAX_UNITS];
    char tok[32];
    int n_items;
    int n_locals;
};

static int d_mu_parse_uint(const char *s,size_t len,int max_val) __attribute__((noinline));
static int d_mu_parse_uint(const char *s,size_t len,int max_val)
{
    int v=0;
    if(!s || !len || len>4) return -1;
    for(size_t i=0;i<len;i++){
        if(s[i]<'0' || s[i]>'9') return -1;
        v=v*10+(s[i]-'0');
        if(v>max_val) return -1;
    }
    return v;
}

static int d_mu_parse_hdr(const char hdr[D_REQ],size_t *plen_out) __attribute__((noinline));
static int d_mu_parse_hdr(const char hdr[D_REQ],size_t *plen_out)
{
    if(memcmp(hdr,"MU1:",4) || memcmp(hdr+8,D_MU_HDR_TAIL,9) || hdr[17]!='\0')
        return 0;
    int plen=d_mu_parse_uint(hdr+4,4,D_MU_MAX_PAYLOAD);
    if(plen<20 || plen>D_MU_MAX_PAYLOAD) return 0;
    *plen_out=(size_t)plen;
    return 1;
}

static int d_mu_parse_payload(struct d_mu_ctx *ctx,size_t plen,char payload_mac[18]) __attribute__((noinline));
static int d_mu_parse_payload(struct d_mu_ctx *ctx,size_t plen,char payload_mac[18])
{
    if(!ctx || plen<20 || plen>D_MU_MAX_PAYLOAD) return 0;
    if(memchr(ctx->payload,0,plen) || ctx->payload[plen-1]!='\n') return 0;
    for(size_t i=0;i+1<plen;i++){
        unsigned char c=(unsigned char)ctx->payload[i];
        if(c<0x20 || c>0x7e) return 0;
    }
    if(ctx->payload[17]!=':') return 0;
    char raw_mac[18];
    memcpy(raw_mac,ctx->payload,17);
    raw_mac[17]=0;
    if(!bt10_probe_mac(raw_mac,payload_mac)) return 0;

    const char *p=ctx->payload+18;
    const char *end=ctx->payload+(plen-1);
    if(p>=end) return 0;
    uint32_t seen_u=0;
    ctx->n_items=0;
    while(p<end){
        if(ctx->n_items>=D_MU_MAX_UNITS) return 0;
        const char *colon=memchr(p,':',(size_t)(end-p));
        if(!colon || colon==p) return 0;
        int u=d_mu_parse_uint(p,(size_t)(colon-p),D_MU_MAX_UNITS-1);
        if(u<0 || (seen_u & (1U<<(unsigned)u))) return 0;
        const char *eq=memchr(colon+1,'=',(size_t)(end-(colon+1)));
        if(!eq || eq==colon+1) return 0;
        int nband=d_mu_parse_uint(colon+1,(size_t)(eq-(colon+1)),15);
        if(nband<0) return 0;
        const char *valp=eq+1;
        if(valp>=end || (*valp!='0' && *valp!='1')) return 0;
        int val=(*valp=='1');
        p=valp+1;
        if(p<end){
            if(*p!=',') return 0;
            p++;
            if(p>=end) return 0; /* Reject trailing comma */
        }
        seen_u|=(1U<<(unsigned)u);
        struct d_mu_item *it=&ctx->items[ctx->n_items++];
        it->unit=u;
        it->nband=nband;
        it->val=val;
        it->mapped=0;
    }
    return ctx->n_items>0;
}

static int d_mu_unit_from_token(const char *tok) __attribute__((noinline));
static int d_mu_unit_from_token(const char *tok)
{
    if(!tok || !*tok) return -1;
    if(!strncmp(tok,"wl",2) && tok[2]>='0' && tok[2]<='9'){
        int u=0;
        const char *p=tok+2;
        while(*p>='0' && *p<='9'){
            u=u*10+(*p-'0');
            if(u>=D_MU_MAX_UNITS) return -1;
            p++;
        }
        if(*p=='.'){
            p++;
            if(*p<'0' || *p>'9') return -1;
            while(*p>='0' && *p<='9') p++;
        }
        return *p=='\0' ? u : -1;
    }
    for(int u=0;u<D_MU_MAX_UNITS;u++){
        char key[24];
        snprintf(key,sizeof(key),"wl%d_ifname",u);
        const char *ifn=d_nv(key);
        if(*ifn && !strcmp(ifn,tok)) return u;
    }
    return -1;
}

static void d_mu_collect_locals(struct d_mu_ctx *ctx) __attribute__((noinline));
static void d_mu_collect_locals(struct d_mu_ctx *ctx)
{
    uint32_t seen=0;
    const char *p=d_nv("wl_ifnames");
    ctx->n_locals=0;
    while(p && *p){
        while(*p==' ' || *p=='\t' || *p=='\r' || *p=='\n') p++;
        if(!*p) break;
        const char *end=p;
        while(*end && *end!=' ' && *end!='\t' && *end!='\r' && *end!='\n') end++;
        size_t len=(size_t)(end-p);
        if(len>0 && len<sizeof(ctx->tok)){
            memcpy(ctx->tok,p,len);
            ctx->tok[len]=0;
            int u=d_mu_unit_from_token(ctx->tok);
            if(u>=0 && u<D_MU_MAX_UNITS) seen|=(1U<<(unsigned)u);
        }
        p=end;
    }
    if(!seen){
        for(int u=0;u<D_MU_MAX_UNITS;u++){
            char key[24];
            snprintf(key,sizeof(key),"wl%d_nband",u);
            const char *nb=d_nv(key);
            if(*nb && d_mu_parse_uint(nb,strlen(nb),15)>=0)
                seen|=(1U<<(unsigned)u);
        }
    }
    for(int u=0;u<D_MU_MAX_UNITS && ctx->n_locals<D_MU_MAX_UNITS;u++){
        if(!(seen & (1U<<(unsigned)u))) continue;
        char key[24];
        snprintf(key,sizeof(key),"wl%d_nband",u);
        const char *nb=d_nv(key);
        int nband=*nb ? d_mu_parse_uint(nb,strlen(nb),15) : -1;
        struct d_mu_local *loc=&ctx->locals[ctx->n_locals++];
        loc->unit=u;
        loc->nband=nband;
        loc->assigned=0;
        loc->val=0;
        loc->dirty=0;
    }
}

static void d_mu_map_locals(struct d_mu_ctx *ctx) __attribute__((noinline));
static void d_mu_map_locals(struct d_mu_ctx *ctx)
{
    /* Pass 1: exact (local_u == u && local_nband == nband) match. */
    for(int i=0;i<ctx->n_items;i++){
        struct d_mu_item *it=&ctx->items[i];
        for(int r=0;r<ctx->n_locals;r++){
            struct d_mu_local *loc=&ctx->locals[r];
            if(!loc->assigned && loc->nband>=0 &&
               loc->unit==it->unit && loc->nband==it->nband){
                loc->assigned=1;
                loc->val=it->val;
                it->mapped=1;
                break;
            }
        }
    }
    /* Pass 2: heterogeneous fallback by matching nband (unique or equal-count ordinal). */
    for(int band=0;band<=15;band++){
        int n_cap=0, n_loc=0;
        for(int i=0;i<ctx->n_items;i++){
            if(!ctx->items[i].mapped && ctx->items[i].nband==band)
                ctx->cap_idx[n_cap++]=i;
        }
        if(!n_cap) continue;
        for(int r=0;r<ctx->n_locals;r++){
            if(!ctx->locals[r].assigned && ctx->locals[r].nband==band)
                ctx->loc_idx[n_loc++]=r;
        }
        if(n_cap==n_loc){
            /* Sort cap_idx by ascending CAP unit so multi-radio same-band pairing is deterministic. */
            for(int a=1;a<n_cap;a++){
                int key_i=ctx->cap_idx[a], b=a-1;
                while(b>=0 && ctx->items[ctx->cap_idx[b]].unit>ctx->items[key_i].unit){
                    ctx->cap_idx[b+1]=ctx->cap_idx[b];
                    b--;
                }
                ctx->cap_idx[b+1]=key_i;
            }
            for(int k=0;k<n_cap;k++){
                struct d_mu_item *it=&ctx->items[ctx->cap_idx[k]];
                struct d_mu_local *loc=&ctx->locals[ctx->loc_idx[k]];
                loc->assigned=1;
                loc->val=it->val;
                it->mapped=1;
            }
        }
    }
}

static int d_serve_mumimo(struct diag_peer *p,const char hdr[D_REQ],long long until) __attribute__((noinline));
static int d_serve_mumimo(struct diag_peer *p,const char hdr[D_REQ],long long until)
{
    size_t plen=0;
    char self_mac[18], payload_mac[18];
    unsigned char secret[D_SIZE];
    uint32_t cap=0;
    int ok=0, changed=0, committed=0;
    /* Only AiMesh RE (re_mode == 1) may accept MU1: control frames. */
    if(!d_node() || !d_mu_parse_hdr(hdr,&plen)) return 0;
    struct d_mu_ctx *ctx=calloc(1,sizeof(*ctx));
    if(!ctx) return 0;
    if(!d_io(p,0,ctx->payload,(int)plen,until)) goto out;
    if(!d_mu_parse_payload(ctx,plen,payload_mac)) goto out;
    if(!d_resolve(&cap,self_mac) || cap!=p->addr || strcmp(self_mac,p->mac) ||
       strcasecmp(self_mac,payload_mac) || !d_key(self_mac,secret) ||
       CRYPTO_memcmp(secret,p->secret,D_SIZE))
        goto out;
    d_mu_collect_locals(ctx);
    d_mu_map_locals(ctx);
    for(int r=0;r<ctx->n_locals;r++){
        if(!ctx->locals[r].assigned) continue;
        char key[32];
        snprintf(key,sizeof(key),"wl%d_mumimo",ctx->locals[r].unit);
        const char *want=ctx->locals[r].val?"1":"0";
        if(strcmp(d_nv(key),want)){
            ctx->locals[r].dirty=1;
            changed=1;
        }
    }
    /* Re-verify peer role/IP/MAC/key right before mutating NVRAM. */
    if(!d_resolve(&cap,self_mac) || cap!=p->addr || strcmp(self_mac,p->mac) ||
       strcasecmp(self_mac,payload_mac) || !d_key(self_mac,secret) ||
       CRYPTO_memcmp(secret,p->secret,D_SIZE))
        goto out;
    if(!changed){
        ok=d_io(p,1,"OK:0\n",5,until);
        goto out;
    }
    for(int r=0;r<ctx->n_locals;r++){
        if(!ctx->locals[r].dirty) continue;
        char key[32];
        snprintf(key,sizeof(key),"wl%d_mumimo",ctx->locals[r].unit);
        if(nvram_set(key,ctx->locals[r].val?"1":"0")!=0) goto out;
    }
    nvram_commit();
    committed=1;
    until=d_now()+1500;
    ok=d_io(p,1,"OK:1\n",5,until);
out:
    OPENSSL_cleanse(secret,sizeof(secret));
    free(ctx);
    if(committed){
        /* Gracefully close TLS before triggering restart_wireless. */
        d_close(p);
        notify_rc("restart_wireless");
    }
    return ok;
}

static int d_sync_mumimo_conn(struct diag_peer *p,const char *spec,long long until,int *applied) __attribute__((noinline));
static int d_sync_mumimo_conn(struct diag_peer *p,const char *spec,long long until,int *applied)
{
    if(applied) *applied=0;
    if(!p || !spec || !*spec) return -1;
    char *payload=calloc(1,D_MU_MAX_PAYLOAD+1);
    if(!payload) return -1;
    int plen=snprintf(payload,D_MU_MAX_PAYLOAD+1,"%s:%s\n",p->mac,spec);
    if(plen<20 || plen>D_MU_MAX_PAYLOAD){
        free(payload);
        return -1;
    }
    char hdr[D_REQ];
    if(snprintf(hdr,sizeof(hdr),"MU1:%04u" D_MU_HDR_TAIL,(unsigned)plen)!=D_REQ-1){
        free(payload);
        return -1;
    }
    int ret=-1;
    char reply[5]={0};
    if(d_tls(p,0,until) &&
       d_io(p,1,hdr,D_REQ,until) &&
       d_io(p,1,payload,plen,until) &&
       d_io(p,0,reply,5,until)){
        if(!memcmp(reply,"OK:0\n",5)){
            if(applied) *applied=0;
            ret=0;
        } else if(!memcmp(reply,"OK:1\n",5)){
            if(applied) *applied=1;
            ret=1;
        }
    }
    free(payload);
    return ret;
}

int diag_peer_sync_mumimo(const char *mac,uint32_t ipv4,const char *spec,int *applied)
{
    struct sockaddr_in sa={.sin_family=AF_INET,.sin_port=htons(D_PORT),.sin_addr.s_addr=ipv4};
    struct diag_peer *p=calloc(1,sizeof(*p));
    uint32_t local=0;
    int ret=-1;
    if(applied) *applied=0;
    if(!p) return -1;
    p->fd=-1;
    if(d_node() || !mac || !spec || !*spec || !bt10_probe_mac(mac,p->mac) || !ipv4) goto out;
    if(!d_key(p->mac,p->secret)) goto out;
    p->addr=ipv4;
    p->fd=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
    if(p->fd<0 || !d_lan(p->fd,ipv4,&local)) goto out;
    long long until=d_now()+D_MU_SYNC_MS;
    if(connect(p->fd,(struct sockaddr*)&sa,sizeof(sa))){
        int err=0;
        socklen_t n=sizeof(err);
        if(errno!=EINPROGRESS || !d_wait(p->fd,POLLOUT,until) ||
           getsockopt(p->fd,SOL_SOCKET,SO_ERROR,&err,&n) || err) goto out;
    }
    ret=d_sync_mumimo_conn(p,spec,until,applied);
out:
    d_close(p);
    free(p);
    return ret;
}

static int d_serve(struct diag_peer *p)
{
    char requested[D_REQ];
    long long until=d_now()+3000;
    if(!d_tls(p,1,until) || !d_io(p,0,requested,sizeof(requested),until))
        return 0;
    if(!memcmp(requested,"MU1:",4))
        return d_serve_mumimo(p,requested,until);
    if(memcmp(p->mac,requested,D_REQ)) return 0;
    char *data=calloc(1,DIAG_RE_LIMIT+1);
    if(!data) return 0;
    int state=diag_peer_sample(p->mac,data);
    int ok=0;
    unsigned char h[D_REQ+5], secret[D_SIZE];
    char mac[18];
    uint32_t cap,len=htonl(strlen(data));
    /* Refuse publication after role, peer or key changes during measurement. */
    if((state==0 || state==1) && d_resolve(&cap,mac) && cap==p->addr &&
       !strcmp(mac,p->mac) && d_key(mac,secret) && !CRYPTO_memcmp(secret,p->secret,D_SIZE)){
        memcpy(h,mac,D_REQ);
        h[D_REQ]=state;
        memcpy(h+D_REQ+1,&len,sizeof(len));
        until=d_now()+D_REPLY_MS;
        ok=d_io(p,1,h,sizeof(h),until) && d_io(p,1,data,strlen(data),until);
    }
    OPENSSL_cleanse(secret,sizeof(secret));
    free(data);
    return ok;
}

int diag_peer_daemon(void)
{
    int lock=open("/var/run/bt10-diag-node.lock",O_CREAT|O_NOFOLLOW|O_CLOEXEC|O_RDWR,0600);
    if(lock<0 || flock(lock,LOCK_EX|LOCK_NB)) return 1;
    int listener=-1;
    uint32_t bound=0;
    long long next=0;
    while(d_node() && access("/var/run/bt10-diag.stop",F_OK)){
        struct diag_peer p={.fd=-1};
        uint32_t local=0;
        int valid=d_resolve(&p.addr,p.mac) && d_key(p.mac,p.secret);
        if(valid && listener<0){
            listener=socket(AF_INET,SOCK_STREAM|SOCK_CLOEXEC|SOCK_NONBLOCK,0);
            if(listener>=0){
                int one=1;
                setsockopt(listener,SOL_SOCKET,SO_REUSEADDR,&one,sizeof(one));
                struct sockaddr_in sa={.sin_family=AF_INET,.sin_port=htons(D_PORT)};
                if(d_lan(listener,p.addr,&bound)){
                    sa.sin_addr.s_addr=bound;
                    if(bind(listener,(struct sockaddr*)&sa,sizeof(sa)) || listen(listener,2)) valid=0;
                }else valid=0;
            }
        }
        if(!valid || listener<0 || !d_lan(listener,p.addr,&local) || local!=bound){
            if(listener>=0) close(listener);
            listener=-1;
            OPENSSL_cleanse(&p,sizeof(p));
            sleep(5);
            continue;
        }
        if(d_wait(listener,POLLIN,d_now()+3000)){
            struct sockaddr_in remote;
            socklen_t n=sizeof(remote);
            p.fd=accept4(listener,(struct sockaddr*)&remote,&n,SOCK_CLOEXEC|SOCK_NONBLOCK);
            if(p.fd>=0 && remote.sin_addr.s_addr==p.addr && d_now()>=next){
                alarm(24);
                next=d_now()+1000;
                d_serve(&p);
                alarm(0);
            }
        }
        d_close(&p);
    }
    if(listener>=0) close(listener);
    close(lock);
    return 0;
}
