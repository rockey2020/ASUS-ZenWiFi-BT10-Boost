#include "fetch.h"
#include <ctype.h>
#include <curl/curl.h>
#include <errno.h>
#include <fcntl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#ifndef GEO_CA_FILE
#define GEO_CA_FILE "/rom/etc/ssl/certs/ca-certificates.crt"
#endif
#define DBIP_INDEX "https://db-ip.com/db/download/ip-to-country-lite"
#define DBIP_BASE "https://download.db-ip.com/free/dbip-country-lite-"
#define INDEX_LIMIT (128 * 1024)
#define ARCHIVE_LIMIT (12 * 1024 * 1024)

struct sink {
	char *page;
	int fd;
	size_t used, limit;
};

static size_t receive(char *bytes, size_t size, size_t count, void *opaque)
{
	struct sink *s = opaque;
	if (!size || count > (s->limit - s->used) / size) return 0;
	size_t n = size * count;
	if (s->page) {
		if (memchr(bytes, 0, n)) return 0;
		memcpy(s->page + s->used, bytes, n);
		s->page[s->used + n] = 0;
	} else {
		size_t pos = 0;
		while (pos < n) {
			ssize_t w = write(s->fd, bytes + pos, n - pos);
			if (w < 0 && errno == EINTR) continue;
			if (w <= 0) return 0;
			pos += w;
		}
	}
	s->used += n;
	return n;
}

static int download(const char *url, struct sink *s)
{
	CURL *curl = curl_easy_init();
	if (!curl) return -1;
	long code = 0;
	/* BT10 builds libcurl with CURL_DISABLE_PROXY. On other builds explicitly
	 * disable environment proxies. Neither the URL nor the CA is user input. */
	CURLcode proxy = curl_easy_setopt(curl, CURLOPT_PROXY, "");
	int failed = (proxy != CURLE_OK && proxy != CURLE_NOT_BUILT_IN &&
	              proxy != CURLE_UNKNOWN_OPTION) ||
		curl_easy_setopt(curl, CURLOPT_URL, url) ||
		curl_easy_setopt(curl, CURLOPT_PROTOCOLS_STR, "https") ||
		curl_easy_setopt(curl, CURLOPT_FOLLOWLOCATION, 0L) ||
		curl_easy_setopt(curl, CURLOPT_CAINFO, GEO_CA_FILE) ||
		curl_easy_setopt(curl, CURLOPT_CAPATH, (char *)NULL) ||
		curl_easy_setopt(curl, CURLOPT_SSL_VERIFYPEER, 1L) ||
		curl_easy_setopt(curl, CURLOPT_SSL_VERIFYHOST, 2L) ||
		curl_easy_setopt(curl, CURLOPT_CONNECTTIMEOUT, 10L) ||
		curl_easy_setopt(curl, CURLOPT_TIMEOUT, s->page ? 20L : 90L) ||
		curl_easy_setopt(curl, CURLOPT_MAXFILESIZE, (long)s->limit) ||
		curl_easy_setopt(curl, CURLOPT_FAILONERROR, 1L) ||
		curl_easy_setopt(curl, CURLOPT_USERAGENT, "BT10-Boost/1.0") ||
		curl_easy_setopt(curl, CURLOPT_WRITEFUNCTION, receive) ||
		curl_easy_setopt(curl, CURLOPT_WRITEDATA, s) ||
		curl_easy_perform(curl) ||
		curl_easy_getinfo(curl, CURLINFO_RESPONSE_CODE, &code);
	curl_easy_cleanup(curl);
	return failed || code != 200 || !s->used ? -1 : 0;
}

static int valid_month(const char *v)
{
	if (!v || strlen(v) != 7 || v[4] != '-') return 0;
	for (int i = 0; i < 7; i++)
		if (i != 4 && (v[i] < '0' || v[i] > '9')) return 0;
	int m = 10 * (v[5] - '0') + (v[6] - '0');
	return m >= 1 && m <= 12;
}

/* Match the checksum and download anchor in the same CSV card. DB-IP also
 * lists MMDB and a different digest on this page. Never follow a parsed URL. */
static int metadata(const char *page, const char *url, unsigned char sha1[20])
{
	const char *csv = strstr(page, "<dd>CSV</dd>");
	if (!csv || strstr(csv + 1, "<dd>CSV</dd>")) return -2;
	const char *end = strstr(csv, "</dl>");
	const char *label = strstr(csv, "<dt>SHA1SUM</dt>");
	if (!end || !label || label >= end) return -2;
	const char *dd = strstr(label, "<dd");
	const char *value = dd ? strchr(dd, '>') : NULL;
	if (!value || value >= end) return -2;
	value++;
	while (isspace((unsigned char)*value)) value++;
	if (end - value < 40) return -2;
	for (int i = 0; i < 40; ++i) {
		unsigned char c = value[i];
		if (!isxdigit(c)) return -2;
		int x = isdigit(c) ? c - '0' : tolower(c) - 'a' + 10;
		if (i % 2) sha1[i/2] |= x;
		else sha1[i/2] = (unsigned char)(x << 4);
	}
	value += 40;
	while (isspace((unsigned char)*value)) value++;
	if (strncmp(value, "</dd>", 5)) return -2;

	const char *next = strstr(end, "<dl");
	const char *anchor = strstr(end, "<a ");
	if (!anchor || (next && next < anchor)) return -2;
	const char *href = strstr(anchor, "href=");
	const char *close = strchr(anchor, '>');
	if (!href || !close || href >= close || !isspace((unsigned char)href[-1]))
		return -2;
	href += 5;
	char quote = *href++;
	size_t len = strlen(url);
	if ((quote != '\'' && quote != '"') || close - href <= (long)len ||
	    strncmp(href, url, len) || href[len] != quote) return -2;
	return 0;
}

int geo_fetch(const char *version, const char *gzip_path, unsigned char expected_sha1[20])
{
	char url[sizeof(DBIP_BASE "YYYY-MM.csv.gz")];
	if (!valid_month(version) || !gzip_path || !expected_sha1) return -2;
	snprintf(url, sizeof(url), DBIP_BASE "%s.csv.gz", version);
	if (curl_global_init(CURL_GLOBAL_DEFAULT)) return -1;
	struct sink index = { .page = malloc(INDEX_LIMIT + 1), .limit = INDEX_LIMIT };
	int result = index.page ? download(DBIP_INDEX, &index) : -1;
	if (!result) result = metadata(index.page, url, expected_sha1);
	free(index.page);
	if (!result) {
		struct sink data = {
			.fd = open(gzip_path, O_WRONLY|O_CREAT|O_EXCL|O_CLOEXEC|O_NOFOLLOW, 0600),
			.limit = ARCHIVE_LIMIT
		};
		if (data.fd < 0) result = -1;
		else {
			result = download(url, &data);
			if (close(data.fd)) result = -1;
			if (result) unlink(gzip_path);
		}
	}
	curl_global_cleanup();
	return result;
}
