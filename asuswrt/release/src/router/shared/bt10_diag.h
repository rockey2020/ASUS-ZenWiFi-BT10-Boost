#ifndef BT10_DIAG_H
#define BT10_DIAG_H

#include <errno.h>
#include <fcntl.h>
#include <json.h>
#include <stdio.h>
#include <stdlib.h>
#include <sys/stat.h>
#include <unistd.h>
#include "bt10_probe.h"

#ifndef BT10_DIAG_LOCK
#define BT10_DIAG_LOCK "/var/run/bt10-diag.lock"
#endif
#ifndef BT10_DIAG_FILE
#define BT10_DIAG_FILE "/tmp/bt10-diag.json"
#endif
#define BT10_DIAG_REPORT_MAX (256 * 1024)
#define BT10_DIAG_JSON_MAX (384 * 1024)
#define BT10_DIAG_TTL 120
#define BT10_DIAG_RUNNING_TTL 40
#define BT10_DIAG_ROUNDS 3

static inline int bt10_diag_job(const char *job)
{
	return job && strlen(job) == 32 && strspn(job, "0123456789abcdef") == 32;
}

static inline json_object *bt10_diag_field(json_object *o, const char *key)
{
	json_object *v = NULL;
	if (o) json_object_object_get_ex(o, key, &v);
	return v;
}

static inline const char *bt10_diag_str(json_object *o, const char *key)
{
	json_object *v = bt10_diag_field(o, key);
	const char *s;
	if (!json_object_is_type(v, json_type_string))
		return NULL;
	s = json_object_get_string(v);
	return s && strlen(s) == (size_t)json_object_get_string_len(v) ? s : NULL;
}

/* Only a terminal, successfully collected (possibly partial) result has text.
 * Validate on both sides of the handoff. Never publish arbitrary JSON fields. */
static inline int bt10_diag_valid(json_object *o)
{
	char mac[18];
	const char *node, *state, *report;
	json_object *rounds, *stamp;
	if (!o || !json_object_is_type(o, json_type_object))
		return 0;
	node = bt10_diag_str(o, "node");
	state = bt10_diag_str(o, "state");
	rounds = bt10_diag_field(o, "rounds");
	stamp = bt10_diag_field(o, "uptime");
	if (!bt10_probe_mac(node, mac) || strcmp(mac, node) || !state ||
	    !bt10_diag_job(bt10_diag_str(o, "job")) ||
	    !json_object_is_type(rounds, json_type_int) ||
	    json_object_get_int64(rounds) < 0 || json_object_get_int64(rounds) > BT10_DIAG_ROUNDS ||
	    !json_object_is_type(stamp, json_type_int) || json_object_get_int64(stamp) < 0)
		return 0;
	if (!strcmp(state, "running") || !strcmp(state, "error"))
		return json_object_object_length(o) == 5;
	report = bt10_diag_str(o, "report");
	return (!strcmp(state, "done") || !strcmp(state, "partial")) &&
	       json_object_object_length(o) == 6 && report && *report &&
	       strlen(report) <= BT10_DIAG_REPORT_MAX;
}

static inline int bt10_diag_read_all(int fd, char *p, size_t n)
{
	while (n) {
		ssize_t len = read(fd, p, n);
		if (len < 0 && errno == EINTR) continue;
		if (len <= 0) return 0;
		n -= len;
		p += len;
	}
	return 1;
}

/* Workers use atomic replacement. Read a single inode without waiting on
 * the collector's lifetime lock, including while a new round is in flight. */
static inline json_object *bt10_diag_read(void)
{
	int fd = open(BT10_DIAG_FILE, O_RDONLY|O_CLOEXEC|O_NOFOLLOW|O_NONBLOCK);
	struct stat st;
	char *text = NULL;
	json_object *o = NULL;
	struct json_tokener *tok;
	if (fd < 0) return NULL;
	if (!fstat(fd, &st) && S_ISREG(st.st_mode) && !st.st_uid &&
	    (st.st_mode & 07777) == 0600 && st.st_size > 0 && st.st_size <= BT10_DIAG_JSON_MAX &&
	    (text = malloc(st.st_size + 1)) && bt10_diag_read_all(fd, text, st.st_size) &&
	    !memchr(text, 0, st.st_size) && (tok = json_tokener_new_ex(4))) {
		text[st.st_size] = 0;
		json_tokener_set_flags(tok, JSON_TOKENER_STRICT);
		o = json_tokener_parse_ex(tok, text, st.st_size + 1);
		json_tokener_free(tok);
		if (o && !bt10_diag_valid(o)) {
			json_object_put(o);
			o = NULL;
		}
	}
	free(text);
	close(fd);
	return o;
}

/* Caller holds BT10_DIAG_LOCK. The previous complete snapshot survives any
 * allocation, size, write or rename failure. No in-place updates in /tmp. */
static inline int bt10_diag_write(const char *mac, const char *job, const char *state,
                                   int rounds, const char *report, long long uptime_sec)
{
	char path[] = BT10_DIAG_FILE ".XXXXXX";
	json_object *o;
	const char *text;
	size_t n;
	int fd, ok = 0;
	if (!mac || !job || !state || (report && strlen(report) > BT10_DIAG_REPORT_MAX) ||
	    !(o = json_object_new_object()))
		return 0;
	json_object_object_add(o, "node", json_object_new_string(mac));
	json_object_object_add(o, "job", json_object_new_string(job));
	json_object_object_add(o, "state", json_object_new_string(state));
	json_object_object_add(o, "rounds", json_object_new_int(rounds));
	json_object_object_add(o, "uptime", json_object_new_int64(uptime_sec));
	if (report)
		json_object_object_add(o, "report", json_object_new_string(report));
	if (!bt10_diag_valid(o) || !(text = json_object_to_json_string_ext(o, JSON_C_TO_STRING_PLAIN)) ||
	    (n = strlen(text)) > BT10_DIAG_JSON_MAX || (fd = mkstemp(path)) < 0)
		goto out;
	if (!fchmod(fd, 0600)) {
		while (n) {
			ssize_t len = write(fd, text, n);
			if (len < 0 && errno == EINTR) continue;
			if (len <= 0) break;
			n -= len;
			text += len;
		}
	}
	if (!close(fd) && !n && !rename(path, BT10_DIAG_FILE))
		ok = 1;
	else
		unlink(path);
out:
	json_object_put(o);
	return ok;
}

#endif
