/* Only DB-IP's disjoint country partition can be offloaded. The supplemental
 * lists overlap other countries. A failed load leaves traffic in sing-box. */
#if defined(SB_MANAGED_CORE) || defined(SB_FAST_TEST)
#include "../singbox/geo/store.h"
#include <arpa/inet.h>
#include <sys/wait.h>
#include <signal.h>
#include <errno.h>
#include <zlib.h>

#define SB_FAST_IPSET "/usr/sbin/ipset"
#define SB_FAST_MAX (2*1024*1024)

/* Emit an exact cover of a closed range. hash:net needs CIDRs for IPv6. */
static int sb_fast_range(FILE *fp, const char *set, const unsigned char *begin,
                         const unsigned char *last, int width, unsigned *entries)
{
	unsigned char cur[16], end[16];
	char address[INET6_ADDRSTRLEN];
	memcpy(cur,begin,width);
	do {
		int prefix=width*8;
		memcpy(end,cur,width);
		while (prefix>1) {
			int byte=(prefix-1)/8, bit=1<<((8-prefix%8)%8);
			if (cur[byte]&bit) break;
			end[byte]|=bit;
			if (memcmp(end,last,width)>0) { end[byte]^=bit; break; }
			prefix--;
		}
		if (++*entries>65536 ||
		    !inet_ntop(width==4 ? AF_INET : AF_INET6,cur,address,sizeof(address)) ||
		    fprintf(fp,"add %s %s/%d\n",set,address,prefix)<0) return 0;
		if (!memcmp(end,last,width)) return 1;
		memcpy(cur,end,width);
		int i=width;
		while (i && !++cur[--i]) {}
	} while (memcmp(cur,last,width)<=0);
	return 0;
}

/* Same bounded v2 SRS format as geo/convert.c. Reject unexpected rules
 * instead of treating arbitrary SRS contents as an allow list. */
static int sb_fast_write(FILE *fp, int v6, const unsigned char *data, size_t size)
{
	const char *name=v6 ? "BT10_CN6" : "BT10_CN4";
	const char *tmp=v6 ? "BT10_new6" : "BT10_new4";
	const unsigned char *end=data+size, *previous=NULL;
	int prev_width=0;
	unsigned entries=0;
	if (size<14 || memcmp(data,"\1\0\6\1\0\0\0\0",8)) return 0;
	uint32_t count;
	memcpy(&count,data+8,4);
	data+=12;
	fprintf(fp,"create %s hash:net family inet%s hashsize 8192 maxelem 65536 -exist\n"
	           "create %s hash:net family inet%s hashsize 8192 maxelem 65536 -exist\n"
	           "flush %s\n",name,v6?"6":"",tmp,v6?"6":"",tmp);
	for (unsigned n=ntohl(count);n;--n) {
		if (data==end) return 0;
		int w=*data++;
		if ((w!=4 && w!=16) || w<prev_width || end-data<2*w+1 || data[w]!=w ||
		    (w==prev_width && memcmp(previous,data,w)>=0) ||
		    memcmp(data,data+w+1,w)>0) return 0;
		previous=data+w+1;
		prev_width=w;
		if ((w==16)==v6 && !sb_fast_range(fp,tmp,data,previous,w,&entries)) return 0;
		data+=2*w+1;
	}
	if (!entries || end-data!=2 || data[0]!=255 || data[1]) return 0;
	return fprintf(fp,"swap %s %s\ndestroy %s\n",tmp,name,tmp)>0 && !ferror(fp);
}

static int sb_fast_cn(int v6, int expected)
{
	struct geo_marker db=geo_active(1);
	/* The geo updater publishes independently of PID 1. If a slot was
	 * replaced or rejected since the profile snapshot, defer to the core. */
	if (db.version!=expected) return 0;
	char path[512], tmp[]=SB_RUNTIME "/set.XXXXXX";
	const char *dir=db.slot<0 ? SB_GEO_DIR : geo_slot(db.slot);
	if (snprintf(path,sizeof(path),"%s/CN.srs",dir)>=(int)sizeof(path)) return 0;
	FILE *input=fopen(path,"rb");
	if (!input) return 0;
	unsigned char *packed=malloc(SB_FAST_MAX), *data=malloc(SB_FAST_MAX);
	size_t bytes=packed ? fread(packed,1,SB_FAST_MAX,input) : 0;
	int complete=feof(input) && !ferror(input);
	fclose(input);
	uLongf len=SB_FAST_MAX;
	int ok=complete && bytes>4 && data && !memcmp(packed,"SRS\2",4) &&
	       uncompress(data,&len,packed+4,bytes-4)==Z_OK;
	free(packed);
	int fd=ok ? mkstemp(tmp) : -1;
	if (fd>=0) unlink(tmp);
	FILE *fp=fd<0 ? NULL : fdopen(fd,"w+");
	ok=fp && sb_fast_write(fp,v6,data,len) && fflush(fp)==0 && fseek(fp,0,SEEK_SET)==0;
	free(data);
	if (ok) {
		pid_t pid=fork();
		if (!pid) {
			/* PID 1 may block or ignore SIGALRM. Bound ipset restore even
			 * when we inherit its signal dispositions. */
			sigset_t signals;
			sigemptyset(&signals);
			sigaddset(&signals,SIGALRM);
			if (dup2(fd,STDIN_FILENO)<0 || signal(SIGALRM,SIG_DFL)==SIG_ERR ||
			    sigprocmask(SIG_UNBLOCK,&signals,NULL)) _exit(126);
			alarm(10);
			execl(SB_FAST_IPSET,"ipset","restore",(char *)NULL);
			_exit(127);
		}
		int status=0;
		pid_t done;
		do { done=pid>0 ? waitpid(pid,&status,0) : -1; } while (pid>0 && done<0 && errno==EINTR);
		ok=pid>0 && done==pid && WIFEXITED(status) && WEXITSTATUS(status)==0;
	}
	if (fp) fclose(fp);
	else if (fd>=0) close(fd);
	return ok;
}
#else
static inline int sb_fast_cn(int v6, int expected) { (void)v6; (void)expected; return 0; }
#endif
