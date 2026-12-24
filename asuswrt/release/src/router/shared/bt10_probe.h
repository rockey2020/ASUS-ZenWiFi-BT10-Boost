#ifndef BT10_PROBE_H
#define BT10_PROBE_H
#include <stdint.h>
#include <string.h>
#include <ctype.h>
#define BT10_PROBE_FILE "/tmp/bt10-backhaul.json"
#define BT10_PROBE_LOCK "/var/run/bt10-backhaul.lock"
static inline int bt10_private_ip(uint32_t ip)
{
    return (ip>>24)==10 || (ip>>20)==0xac1 || (ip>>16)==0xc0a8;
}
static inline int bt10_probe_mac(const char *text, char out[18])
{
    int i;
    if(!text || strlen(text)!=17) return 0;
    for(i=0;i<17;i++){
        unsigned char c=text[i];
        if(i%3==2 ? c!=':' : !isxdigit(c)) return 0;
        out[i]=toupper(c);
    }
    out[17]=0;
    return !strchr("13579BDF",out[1]) && strcmp(out,"00:00:00:00:00:00")!=0;
}
static inline int bt10_probe_form(const char *body,char mac[18])
{
    char raw[18];
    if(strncmp(body,"node=",5)) return 0;
    body+=5;
    for(int i=0;i<17;i++){
        if(!*body) return 0;
        if(i%3==2 && *body=='%' && body[1]=='3' && (body[2]=='a'||body[2]=='A')){
            raw[i]=':';body+=3;
        } else raw[i]=*body++;
    }
    raw[17]=0;
    return !*body && bt10_probe_mac(raw,mac);
}
static inline int bt10_on_lan(uint32_t ip,uint32_t lan,uint32_t mask)
{
    uint32_t hosts=~mask;
    return bt10_private_ip(ip) && mask && !(hosts&(hosts+1)) &&
        (ip&mask)==(lan&mask) && ip!=lan && (ip&hosts) && (ip&hosts)!=hosts;
}
#endif
