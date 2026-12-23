/* Stream DB-IP Country Lite into the small subset of SRS v2 used by BT10.
 * Keep only packed IP ranges in RAM, never the CSV, expanded CIDRs or JSON.
 * See sing-box v1.14.11 common/srs/{binary,ip_set}.go and geo/SOURCES.md. */
#ifndef _POSIX_C_SOURCE
#define _POSIX_C_SOURCE 200809L
#endif
#include "convert.h"
#include "regions.h"
#include <arpa/inet.h>
#include <fcntl.h>
#include <openssl/evp.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>
#include <zlib.h>

#define MAX_ARCHIVE (12 * 1024 * 1024)
#define MAX_CSV (64 * 1024 * 1024)
#define MIN_ROWS 200000
#define MAX_ROWS 700000
#define SRS_HEADER 12
#define SRS_TRAILER 2

static const char codes[] = SB_REGIONS; /* Two letters followed by a space or NUL. */

struct region {
	unsigned char *data;
	size_t used, capacity;
	unsigned count;
	int allowed;
};

struct database {
	struct region regions[26 * 26];
	unsigned rows4, rows6, width;
	unsigned char next[16];
};

static struct region *region_for(struct database *db, const char *cc)
{
	return &db->regions[(cc[0] - 'A') * 26 + cc[1] - 'A'];
}

/* Lengths 4 and 16 are one-byte uvarints. DB-IP is already globally
 * ordered and disjoint, so the per-country subsequences are ordered too. */
static int add_range(struct region *region, unsigned width,
                     const unsigned char *first, const unsigned char *last)
{
	size_t needed = region->used + 2 * (width + 1) + SRS_TRAILER;
	if (needed > region->capacity) {
		size_t size = region->capacity + region->capacity / 4 + 512;
		unsigned char *data = realloc(region->data,size);
		if (!data) return -1;
		region->data = data;
		region->capacity = size;
	}
	unsigned char *p = region->data + region->used;
	*p++ = width;
	memcpy(p,first,width);
	p += width;
	*p++ = width;
	memcpy(p,last,width);
	region->used += 2 * (width + 1);
	region->count++;
	return 0;
}

static int parse_row(struct database *db, char *line)
{
	char *end = strchr(line,',');
	if (!end) return -1;
	*end++ = 0;
	char *cc = strchr(end,',');
	if (!cc) return -1;
	*cc++ = 0;
	if (strlen(cc)!=2 || cc[0]<'A' || cc[0]>'Z' || cc[1]<'A' || cc[1]>'Z') return -1;

	unsigned width = db->width;
	int family = width==4 ? AF_INET : AF_INET6;
	unsigned char first[16], last[16];
	if (!width || inet_pton(family,line,first)!=1 || inet_pton(family,end,last)!=1 ||
	    memcmp(first,db->next,width) || memcmp(first,last,width)>0) return -1;
	unsigned *rows = width==4 ? &db->rows4 : &db->rows6;
	if (++*rows > MAX_ROWS) return -1;

	/* DB-IP includes ZZ for unknown space. Require complete coverage from
	 * zero through all ones, then and only then move on to the next family. */
	memcpy(db->next,last,width);
	unsigned i = width;
	while (i) {
		if (++db->next[i-1]) break;
		--i;
	}
	if (!i) db->width = width==4 ? 16 : 0;
	if (!strcmp(cc,"ZZ")) return 0;
	struct region *region = region_for(db,cc);
	return region->allowed ? add_range(region,width,first,last) : -1;
}

/* Use inflate in gzip-only mode. In contrast to gzread, this rejects plain
 * input, additional gzip members, missing CRC trailers and trailing junk. */
static int read_rows(FILE *input, z_stream *stream, struct database *db, EVP_MD_CTX *md)
{
	unsigned char in[4096], out[4096];
	char line[96];
	size_t used = 0;
	int status;
	do {
		if (!stream->avail_in) {
			stream->next_in = in;
			stream->avail_in = fread(in,1,sizeof(in),input);
			if (!stream->avail_in) return -1;
		}
		stream->next_out = out;
		stream->avail_out = sizeof(out);
		status = inflate(stream,Z_NO_FLUSH);
		if ((status!=Z_OK && status!=Z_STREAM_END) ||
		    stream->total_out > MAX_CSV || stream->total_in > MAX_ARCHIVE) return -1;
		size_t n = sizeof(out) - stream->avail_out;
		if (md && EVP_DigestUpdate(md,out,n)!=1) return -1;
		for (size_t i=0; i<n; i++) {
			if (out[i]=='\n') {
				if (used && line[used-1]=='\r') --used;
				line[used] = 0;
				if (parse_row(db,line)) return -1;
				used = 0;
			} else {
				if (!out[i] || used>=sizeof(line)-1) return -1;
				line[used++] = out[i];
			}
		}
	} while (status!=Z_STREAM_END);
	if (stream->avail_in || fgetc(input)!=EOF || ferror(input)) return -1;
	if (used) {
		line[used] = 0;
		if (parse_row(db,line)) return -1;
	}
	return db->width || db->rows4<MIN_ROWS || db->rows6<MIN_ROWS ? -1 : 0;
}

static int write_region(int dir, const char *cc, struct region *region)
{
	/* One default rule, IP CIDR item 6, IP set v1, big-endian uint64 count,
	 * packed ranges, final item and invert=false. */
	unsigned char *data = region->data;
	memcpy(data,"\x01\x00\x06\x01\0\0\0\0",8);
	uint32_t count = htonl(region->count);
	memcpy(data+8,&count,4);
	data[region->used] = 0xff;
	data[region->used+1] = 0;
	uLong size = region->used + SRS_TRAILER, length = compressBound(size);
	unsigned char *packed = malloc(length);
	if (!packed) return -1;
	int result = -1;
	if (compress2(packed,&length,data,size,Z_DEFAULT_COMPRESSION)!=Z_OK) goto done;
	char file[] = "XX.srs";
	memcpy(file,cc,2);
	int fd = openat(dir,file,O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC,0600);
	if (fd<0) goto done;
	/* A short write or close error invalidates the whole staged database. */
	if (write(fd,"SRS\x02",4)==4 && write(fd,packed,length)==(ssize_t)length) result = 0;
	if (close(fd)) result = -1;
done:
	free(packed);
	return result;
}

int geo_convert(const char *gzip_path, const char *empty_output_dir,
                unsigned char digest[20])
{
	struct stat st;
	z_stream stream = {0};
	struct database *db = NULL;
	EVP_MD_CTX *md = NULL;
	int result = -1, dir = -1;
	unsigned len;
	if (!gzip_path || !empty_output_dir) return -1;
	int fd = open(gzip_path,O_RDONLY|O_NOFOLLOW|O_NONBLOCK|O_CLOEXEC);
	if (fd<0) return -1;
	FILE *input = fdopen(fd,"rb");
	if (!input) {
		close(fd);
		return -1;
	}
	if (fstat(fd,&st) || !S_ISREG(st.st_mode) || st.st_size<=0 ||
	    st.st_size>MAX_ARCHIVE) goto done;
	dir = open(empty_output_dir,O_DIRECTORY|O_NOFOLLOW|O_RDONLY|O_CLOEXEC);
	if (dir<0) goto done;
	db = calloc(1,sizeof(*db));
	if (!db) goto done;
	db->width = 4;
	for (const char *p=codes; p<codes+sizeof(codes); p+=3) {
		struct region *region = region_for(db,p);
		region->allowed = 1;
		region->used = SRS_HEADER;
	}
	if (digest) {
		md = EVP_MD_CTX_new();
		if (!md || EVP_DigestInit_ex(md,EVP_sha1(),NULL)!=1) goto done;
	}
	if (inflateInit2(&stream,16+MAX_WBITS)!=Z_OK) goto done;
	int invalid = read_rows(input,&stream,db,md);
	if (inflateEnd(&stream)!=Z_OK || invalid) goto done;
	if (md && (EVP_DigestFinal_ex(md,digest,&len)!=1 || len!=20)) goto done;
	for (const char *p=codes; p<codes+sizeof(codes); p+=3)
		if (!region_for(db,p)->count) goto done;
	for (const char *p=codes; p<codes+sizeof(codes); p+=3)
		if (write_region(dir,p,region_for(db,p))) goto done;
	result = 0;
done:
	if (db) {
		for (const char *p=codes; p<codes+sizeof(codes); p+=3)
			free(region_for(db,p)->data);
		free(db);
	}
	EVP_MD_CTX_free(md);
	if (dir>=0) close(dir);
	fclose(input);
	return result;
}
