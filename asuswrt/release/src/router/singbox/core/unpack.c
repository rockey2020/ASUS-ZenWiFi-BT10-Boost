/* A release is one XZ stream containing the original ARM executable.
 * Both the transport bytes and the decoded program have trusted digests. */
#include "unpack.h"
#include <elf.h>
#include <errno.h>
#include <fcntl.h>
#include <linux/xz.h>
#include <openssl/evp.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#define MAX_PROGRAM (96UL * 1024 * 1024)
#define MAX_DICT (8UL * 1024 * 1024)
#define CHUNK 32768

struct reader {
	EVP_MD_CTX *hash;
	struct xz_dec *decoder;
	unsigned char input[CHUNK], output[CHUNK];
};

static int verify(EVP_MD_CTX *hash, const char *expected)
{
	unsigned char digest[32];
	char hex[65];
	if (EVP_DigestFinal_ex(hash,digest,NULL)!=1) return -1;
	for (int i=0;i<32;++i) snprintf(hex+2*i,3,"%02x",digest[i]);
	return strcmp(hex,expected) ? -2 : 0;
}

/* Verify the cached package before passing it to the decoder. The same
 * descriptor stays open through both passes. */
static int check_archive(struct reader *r, int in, const struct core_asset *a)
{
	if (EVP_DigestInit_ex(r->hash,EVP_sha256(),NULL)!=1) return -1;
	unsigned long pos=0;
	while (pos<a->size) {
		size_t want=a->size-pos<CHUNK ? a->size-pos : CHUNK;
		ssize_t got=pread(in,r->input,want,pos);
		if (got<0 && errno==EINTR) continue;
		if (got<0) return -1;
		if (!got) return -2;
		/* XZ Embedded also supports streams without a checksum. Require CRC32. */
		if (pos<=7 && pos+got>7 && r->input[7-pos]!=1) return -2;
		if (EVP_DigestUpdate(r->hash,r->input,got)!=1) return -1;
		pos+=got;
	}
	return verify(r->hash,a->digest);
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

static int extract(struct reader *r, int in, int out, const struct core_asset *a)
{
	struct xz_buf b={.in=r->input,.out=r->output,.out_size=CHUNK};
	unsigned char header[sizeof(Elf32_Ehdr)];
	unsigned long left=a->size, total=0;
	if (EVP_DigestInit_ex(r->hash,EVP_sha256(),NULL)!=1) return -1;
	for (;;) {
		if (b.in_pos==b.in_size && left) {
			ssize_t got=read(in,r->input,left<CHUNK ? left : CHUNK);
			if (got<0 && errno==EINTR) continue;
			if (got<0) return -1;
			if (!got) return -2;
			left-=got;
			b.in_pos=0;
			b.in_size=got;
		}
		b.out_pos=0;
		enum xz_ret status=xz_dec_run(r->decoder,&b);
		if (status!=XZ_OK && status!=XZ_STREAM_END) return -2;
		if (b.out_pos>MAX_PROGRAM-total) return -2;
		if (total<sizeof(header)) {
			size_t need=sizeof(header)-total;
			memcpy(header+total,b.out,b.out_pos<need ? b.out_pos : need);
		}
		if (EVP_DigestUpdate(r->hash,b.out,b.out_pos)!=1 ||
		    write_all(out,b.out,b.out_pos)) return -1;
		total+=b.out_pos;
		if (status==XZ_STREAM_END) break;
	}
	if (left || b.in_pos!=b.in_size || !arm_program(header,total)) return -2;
	return verify(r->hash,a->program);
}

int core_unpack(const char *archive, const char *dest, const struct core_asset *asset)
{
	if (!archive || !dest || !asset || !asset->size || asset->size>CORE_ARCHIVE_MAX ||
	    asset->build>CORE_BUILD_MAX ||
	    strnlen(asset->digest,sizeof(asset->digest))!=64 ||
	    strnlen(asset->program,sizeof(asset->program))!=64 ||
	    !asset->version[0] || !memchr(asset->version,0,sizeof(asset->version)) ||
	    asset->version[strspn(asset->version,"0123456789.")] ||
	    (!strcmp(asset->version,CORE_BASE_VERSION) && asset->build==CORE_BASE_BUILD &&
	     strcmp(asset->program,CORE_BASE_PROGRAM)) ||
	    (!strcmp(asset->version,CORE_LEGACY_VERSION) && asset->build==0 &&
	     strcmp(asset->program,CORE_LEGACY_PROGRAM)))
		return -2;

	int in=open(archive,O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
	if (in<0) return -1;
	struct stat st;
	struct reader *r=calloc(1,sizeof(*r));
	int rc=-1;
	if (!r || fstat(in,&st)) goto done;
	if (!S_ISREG(st.st_mode) || st.st_size!=(off_t)asset->size) {
		rc=-2;
		goto done;
	}
	r->hash=EVP_MD_CTX_new();
	if (!r->hash) goto done;
	rc=check_archive(r,in,asset);
	if (rc) goto done;

	rc=-1;
	xz_crc32_init();
	r->decoder=xz_dec_init(XZ_PREALLOC,MAX_DICT);
	if (!r->decoder) goto done;
	int out=open(dest,O_WRONLY|O_CREAT|O_EXCL|O_NOFOLLOW|O_CLOEXEC,0600);
	if (out<0) goto done;
	rc=extract(r,in,out,asset);
	if (!rc && (fchmod(out,0500) || fsync(out))) rc=-1;
	if (close(out) && !rc) rc=-1;
	if (rc) unlink(dest);
done:
	close(in);
	if (r) {
		xz_dec_end(r->decoder);
		EVP_MD_CTX_free(r->hash);
		free(r);
	}
	return rc;
}
