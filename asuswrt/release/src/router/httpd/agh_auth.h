#ifndef BT10_AGH_AUTH_H
#define BT10_AGH_AUTH_H

#include <stdio.h>
#include <string.h>
#include <strings.h>

#define AGH_REQUEST_MAX 1024

/* In addition to ASUS session and referer checks, compare the complete
 * origin, including the port. AGH itself runs on the same host. */
static inline int agh_request_allowed(const char *method, int len, int fromapp,
                                      int marker, int json, const char *referer,
                                      const char *host, int tls)
{
	const char *scheme = tls ? "https://" : "http://";
	if (fromapp || !marker || !referer || !*host ||
	    strncasecmp(referer, scheme, strlen(scheme)))
		return 0;
	referer += strlen(scheme);
	if (strncasecmp(referer, host, strlen(host)) || referer[strlen(host)] != '/')
		return 0;
	return (!strcasecmp(method, "GET") && !len) ||
	       (!strcasecmp(method, "POST") && json && len > 0 && len <= AGH_REQUEST_MAX);
}

/* Returns 1 after a successful write (caller must notify rc), 0 otherwise. */
int agh_account_request(FILE *input, int len, char reply[192]);

#endif
