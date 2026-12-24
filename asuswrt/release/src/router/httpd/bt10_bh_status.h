/* Consume only fresh, bounded snapshots from bt10-bhd. Do not export
 * arbitrary status lines or endpoints from the management socket. */
#include <errno.h>
#include <time.h>
#include <string.h>
#include <stdlib.h>

static json_object *bt10_bhd_rows(char *buf, long long now)
{
	static const char *const known[] = { "tx_kbit", "q_kbit", "rate_kbit", "coverage_pct",
		"rtt_us", "rtt_p95_us", "rtt_n", "dt_ms", "active_mask", "local_busy", "air_busy",
		"tx_bytes", "q_bytes", "backlog", "drops", "air_us", "qos", "coexist",
		"cov30", "cov_n", "share_pct", "filled", "direct", NULL };
	char *row, *save, *item, *fields, extra;
	long long stamp;
	int ports, count = 0, i, nodes = 0;
	json_object *o = NULL, *rows, *field;
	if (!buf || !*buf || buf[strlen(buf)-1] != '\n')
		return NULL;
	row = strtok_r(buf, "\n", &save);
	if (!row || sscanf(row, "uptime_ms=%lld ports=%d%c", &stamp, &ports, &extra) != 2 ||
	    stamp < 1 || stamp > now || now-stamp > 6000 || ports < 0 || ports > 24)
		return NULL;
	rows = json_object_new_array();
	while ((row = strtok_r(NULL, "\n", &save))) {
		int node;
		item = strtok_r(row, " ", &fields);
		if (!item) goto invalid;
		if (!strcmp(item, "up")) { count++; continue; }
		node = !strcmp(item, "node");
		if (node) {
			if (++nodes > 24) goto invalid;
		} else if (strcmp(item, "down") || ++count > ports)
			goto invalid;
		o = json_object_new_object();
		while ((item = strtok_r(NULL, " ", &fields))) {
			char *v = strchr(item, '='), *end;
			long long value;
			if (!v || !v[1]) goto invalid;
			*v++ = 0;
			if (json_object_object_get_ex(o, item, &field)) goto invalid;
			if (!strcmp(item, "reason") || (node && !strcmp(item, "detail")) || (node ? !strcmp(item, "mac") :
			    (!strcmp(item, "group") || !strcmp(item, "dev") || !strcmp(item, "state")))) {
				if (strlen(v) > 36 || v[strspn(v, "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-_.")])
					goto invalid;
				json_object_object_add(o, item, json_object_new_string(v));
				continue;
			}
			for (i = 0; known[i] && strcmp(item, known[i]); i++) {}
			if (!known[i]) continue;
			errno = 0;
			value = strtoll(v, &end, 10);
			if (errno || *end) goto invalid;
			if (value >= 0 && value <= 9007199254740991LL && (value != 4294967295LL ||
			    !strcmp(item, "tx_bytes") || !strcmp(item, "q_bytes")))
				json_object_object_add(o, item, json_object_new_int64(value));
		}
		if (!json_object_object_get_ex(o, node ? "mac" : "group", &field) ||
		    !json_object_object_get_ex(o, "reason", &field) ||
		    (!node && !json_object_object_get_ex(o, "dev", &field))) goto invalid;
		json_object_array_add(rows, o);
		o = NULL;
	}
	if (count == ports)
		return rows;
invalid:
	if (o) json_object_put(o);
	json_object_put(rows);
	return NULL;
}

static json_object *bt10_bhd_status(void)
{
	char *buf = bt10_snapshot_text("/var/run/bt10-backhaul-qos.status");
	struct timespec now;
	json_object *rows = NULL;
	if (buf && !clock_gettime(CLOCK_MONOTONIC, &now))
		rows = bt10_bhd_rows(buf, (long long)now.tv_sec * 1000 + now.tv_nsec/1000000);
	free(buf);
	return rows;
}
