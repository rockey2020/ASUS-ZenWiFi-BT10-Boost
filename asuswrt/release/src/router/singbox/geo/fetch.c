/* DB-IP data is mirrored by the publisher. The worker accepts only the
 * requested UTC month and verifies both the gzip and the decoded CSV. */
#include "fetch.h"
#include "cdn.h"
#define ARCHIVE_LIMIT (12 * 1024 * 1024)

static int valid_month(const char *v)
{
	if (!v || strlen(v)!=7 || v[4]!='-') return 0;
	for (int i=0;i<7;i++)
		if (i!=4 && (v[i]<'0' || v[i]>'9')) return 0;
	int m=10*(v[5]-'0')+v[6]-'0';
	return m>=1 && m<=12;
}

int geo_fetch(const char *version,const char *gzip_path,unsigned char expected_sha1[20])
{
	if (!valid_month(version) || !gzip_path || !expected_sha1) return -2;
	if (curl_global_init(CURL_GLOBAL_DEFAULT)) return -1;
	struct json_object *obj=NULL;
	int ret=rules_manifest(RULES_CDN "dbip.json",4,&obj);
	if (!ret) {
		struct object_key key;
		const char *sum=rules_string(obj,"csv_sha1");
		ret=-2;
		if (json_object_object_length(obj)==4 && !strcmp(version,rules_string(obj,"month")) &&
		    rules_object(obj,ARCHIVE_LIMIT,&key) && strlen(sum)==40 &&
		    strspn(sum,"0123456789abcdef")==40) {
			for (int i=0;i<20;i++) sscanf(sum+2*i,"%2hhx",expected_sha1+i);
			char url[sizeof(RULES_CDN "dbip/.csv.gz")+64];
			snprintf(url,sizeof(url),RULES_CDN "dbip/%s.csv.gz",key.sha256);
			int fd=open(gzip_path,O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC|O_NOFOLLOW,0600);
			ret=-1;
			if (fd>=0) {
				ret=rules_fetch_object(url,&key,NULL,fd);
				if (close(fd)) ret=-1;
				if (ret) unlink(gzip_path);
			}
		}
		json_object_put(obj);
	}
	curl_global_cleanup();
	return ret;
}
