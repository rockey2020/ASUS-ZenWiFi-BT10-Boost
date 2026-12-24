/* Offline compatibility for the pinned R16 cache only. No network input. */
/* Streaming reader for the official sing-box linux-armv7 release archive.
 * Archive names are compared as data, never passed to the filesystem. */
#include "unpack.h"
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <openssl/evp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

#define MAX_ARCHIVE (32UL * 1024 * 1024)
#define MAX_PROGRAM (96UL * 1024 * 1024)
#define RECORD 512

struct reader {
	int fd, ended;
	unsigned long left;
	EVP_MD_CTX *hash;
	z_stream z;
	unsigned char input[32768];
};

/* Request whole tar records. Reject partial records, extra gzip members and
 * bytes after the gzip trailer. Include every input byte in the digest. */
static int records(struct reader *r, unsigned char *buf, unsigned len)
{
	r->z.next_out=buf;
	r->z.avail_out=len;
	while (r->z.avail_out) {
		if (r->ended) return r->z.avail_out==len ? 0 : -2;
		if (!r->z.avail_in && r->left) {
			size_t n=r->left<sizeof(r->input) ? r->left : sizeof(r->input);
			ssize_t got=read(r->fd,r->input,n);
			if (got<0 && errno==EINTR) continue;
			if (got<0) return -1;
			if (!got) return -2;
			if (EVP_DigestUpdate(r->hash,r->input,got)!=1) return -1;
			r->left-=got;
			r->z.next_in=r->input;
			r->z.avail_in=got;
		}
		int rc=inflate(&r->z,Z_NO_FLUSH);
		if (rc==Z_STREAM_END) {
			if (r->z.avail_in || r->left) return -2;
			r->ended=1;
		} else if (rc!=Z_OK) return rc==Z_MEM_ERROR ? -1 : -2;
	}
	return 1;
}

static int zeros(const unsigned char *p, size_t n)
{
	while (n--) if (*p++) return 0;
	return 1;
}

/* Release headers use octal fields, with NUL and/or space padding. */
static long octal(const unsigned char *p, size_t n)
{
	long v=0;
	if (!n || *p<'0' || *p>'7') return -1;
	while (n && *p>='0' && *p<='7') {
		if (v > (long)MAX_PROGRAM/8) return -1;
		v=v*8+(*p++-'0');
		--n;
	}
	for (; n; --n, ++p) if (*p && *p!=32) return -1;
	return v;
}

static int arm_program(const unsigned char *b, unsigned long size)
{
	Elf32_Ehdr h;
	if (size<sizeof(h)) return 0;
	memcpy(&h,b,sizeof(h));
	/* The SoC and build/test hosts are little endian. Only the standalone
	 * ARM EABI5 binary is supported, not an arm64 or hard-float build. */
	return !memcmp(h.e_ident,ELFMAG,SELFMAG) && h.e_ident[EI_CLASS]==ELFCLASS32 &&
		h.e_ident[EI_DATA]==ELFDATA2LSB && h.e_ident[EI_VERSION]==EV_CURRENT &&
		h.e_machine==EM_ARM && h.e_type==ET_EXEC && h.e_version==EV_CURRENT &&
		(h.e_flags & 0xff000400U)==0x05000000U && h.e_ehsize==sizeof(h) &&
		h.e_entry && h.e_phnum && h.e_phentsize==sizeof(Elf32_Phdr) &&
		h.e_phoff<=size && h.e_phnum<=(size-h.e_phoff)/sizeof(Elf32_Phdr);
}

static int write_all(int fd, const unsigned char *p, size_t n)
{
	while (n) {
		ssize_t w=write(fd,p,n);
		if (w<0 && errno==EINTR) continue;
		if (w<=0) return -1;
		p+=w;
		n-=w;
	}
	return 0;
}

static int extract(struct reader *r, const char *version, int out)
{
	unsigned char buf[16384];
	char prefix[96];
	int prefix_len=snprintf(prefix,sizeof(prefix),"sing-box-%s-linux-armv7/",version);
	if (prefix_len<=0 || prefix_len>=(int)sizeof(prefix)) return -2;
	int padding=0, seen=0;
	for (;;) {
		int got=records(r,buf,RECORD);
		if (got<0) return got;
		if (!got) return padding>=2 && (seen&1) ? 0 : -2;
		if (zeros(buf,RECORD)) {
			if (++padding>128) return -2;
			continue;
		}
		long sum=0;
		for (int i=0; i<RECORD; ++i) sum+=i>=148 && i<156 ? ' ' : buf[i];
		size_t len=strnlen((char *)buf,100);
		if (padding || sum!=octal(buf+148,8) || memcmp(buf+257,"ustar",5) ||
		    !zeros(buf+157,100) || !zeros(buf+345,167) ||
		    len>=100 || !zeros(buf+len,100-len) || memcmp(buf,prefix,prefix_len))
			return -2;
		const char *name=(char *)buf+prefix_len;
		long size=octal(buf+124,12);
		if (size<0 || size>(long)MAX_PROGRAM) return -2;
		if (buf[156]=='5' && !*name && !size && !(seen&2)) {
			seen|=2;
			continue;
		}
		if (buf[156]!='0' && buf[156]!=0) return -2;
		int program=!strcmp(name,"sing-box");
		if (program && !(seen&1) && size>0) seen|=1;
		else if (!strcmp(name,"LICENSE") && !(seen&4) && size<=128*1024) seen|=4;
		else return -2;
		for (long left=size; left>0;) {
			unsigned n=left<(long)sizeof(buf) ? (unsigned)left : sizeof(buf);
			unsigned padded=(n+RECORD-1)/RECORD*RECORD;
			got=records(r,buf,padded);
			if (got!=1) return got<0 ? got : -2;
			if (!zeros(buf+n,padded-n)) return -2;
			if (program) {
				if (left==size && !arm_program(buf,size)) return -2;
				if (write_all(out,buf,n)) return -1;
			}
			left-=n;
		}
	}
}

int core_unpack_r16(const char *archive, const char *dest, const struct core_asset *asset)
{
	if (!archive || !dest || !asset || !asset->size || asset->size>MAX_ARCHIVE ||
	    strnlen(asset->digest,sizeof(asset->digest))!=64 ||
	    !asset->version[0] || !memchr(asset->version,0,sizeof(asset->version)) ||
	    asset->version[strspn(asset->version,"0123456789.")]) return -2;
	struct reader *r=calloc(1,sizeof(*r));
	if (!r) return -1;
	int rc=-1, out=-1;
	struct stat st;
	r->fd=open(archive,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
	if (r->fd<0 || fstat(r->fd,&st)) goto done;
	if (!S_ISREG(st.st_mode) || st.st_size!=(off_t)asset->size) {
		rc=-2;
		goto done;
	}
	r->left=asset->size;
	r->hash=EVP_MD_CTX_new();
	if (!r->hash || EVP_DigestInit_ex(r->hash,EVP_sha256(),NULL)!=1 ||
	    inflateInit2(&r->z,MAX_WBITS+16)!=Z_OK) goto done;
	out=open(dest,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
	if (out>=0) {
		rc=extract(r,asset->version,out);
		if (!rc) {
			unsigned char digest[32];
			char hex[65];
			if (EVP_DigestFinal_ex(r->hash,digest,NULL)!=1) rc=-1;
			else {
				for (int i=0;i<32;++i) snprintf(hex+2*i,3,"%02x",digest[i]);
				if (strcmp(hex,asset->digest)) rc=-2;
			}
		}
		if (!rc && (fchmod(out,0500) || fsync(out))) rc=-1;
		if (close(out) && !rc) rc=-1;
		if (rc) unlink(dest);
	}
	inflateEnd(&r->z);
done:
	if (r->fd>=0) close(r->fd);
	EVP_MD_CTX_free(r->hash);
	free(r);
	return rc;
}
