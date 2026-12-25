#ifndef BT10_DIAG_REQUEST_H
#define BT10_DIAG_REQUEST_H

#include <string.h>
#include <strings.h>

#define BT10_DIAG_FORM_MAX 96

static inline int bt10_diag_route(const char *file)
{
	return !strcmp(file, "bt10_diag.cgi") || !strcmp(file, "bt10_diag_status.cgi");
}

static inline int bt10_diag_form_type(const char *s)
{
	const char *type = "application/x-www-form-urlencoded";
	const char *charset = "charset=UTF-8";
	s += strspn(s, " \t");
	if (strncasecmp(s, type, strlen(type))) return 0;
	s += strlen(type);
	s += strspn(s, " \t");
	if (*s == ';') {
		++s;
		s += strspn(s, " \t");
		if (strncasecmp(s, charset, strlen(charset))) return 0;
		s += strlen(charset);
	}
	return !s[strspn(s, " \t\r\n")];
}

/* Check the port as well as the scheme and host. Keep the stock session
 * and referer checks mandatory even for clients with app-like user agents. */
static inline int bt10_diag_request_allowed(const char *method, int len, int fromapp,
                                            int form, const char *referer,
                                            const char *origin, const char *host, int tls)
{
	const char *scheme = tls ? "https://" : "http://";
	size_t n = strlen(scheme), h = strlen(host);
	if (fromapp || strcasecmp(method, "POST") || len <= 0 || len > BT10_DIAG_FORM_MAX ||
	    form != 1 || !h || !referer || strncasecmp(referer, scheme, n) ||
	    strncasecmp(referer+n, host, h) || referer[n+h] != '/')
		return 0;
	if (origin) {
		if (strncasecmp(origin, scheme, n) || strncasecmp(origin+n, host, h))
			return 0;
		origin += n+h;
		if (origin[strspn(origin, " \t\r\n")]) return 0;
	}
	return 1;
}

#endif
