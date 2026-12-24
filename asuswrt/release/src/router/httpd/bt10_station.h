/* Read a single SQLite snapshot. The legacy diagnostic helper also returns
 * success for an absent Nth row and treats it as counters at Unix epoch 0. */
#include <sqlite3.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

struct bt10_station_sample {
	double tx, rx, avg_tx, avg_rx, phy_tx, phy_rx;
	unsigned rows, age;
};

static double bt10_station_value(sqlite3_stmt *stmt, int col)
{
	const char *s = (const char *)sqlite3_column_text(stmt, col);
	char *end;
	double value;
	if (!s || !*s)
		return -1;
	value = strtod(s, &end);
	return !*end && __builtin_isfinite(value) && value >= 0 ? value : -1;
}

static struct bt10_station_sample
bt10_station_read(const char *path, const char *node, const char *sta, time_t now, int interval)
{
	static const char query[] =
		"SELECT data_time,sta_tbyte,sta_rbyte,sta_tx,sta_rx,sta_band "
		"FROM DATA_INFO WHERE node_mac=?1 COLLATE NOCASE AND sta_mac=?2 COLLATE NOCASE "
		"ORDER BY data_id DESC LIMIT 10";
	struct bt10_station_sample result = { -1, -1, -1, -1, -1, -1, 0, 0 };
	sqlite3 *db = NULL;
	sqlite3_stmt *stmt = NULL;
	double latest = 0, previous = 0, tx = 0, rx = 0, last_tx = 0, last_rx = 0;
	char band[32];
	int gap;

	if (interval < 1 || interval > 3600)
		interval = 60;
	gap = interval + interval/2 + 5;
	if (sqlite3_open_v2(path, &db, SQLITE_OPEN_READONLY, NULL) != SQLITE_OK ||
	    sqlite3_prepare_v2(db, query, -1, &stmt, NULL) != SQLITE_OK ||
	    sqlite3_bind_text(stmt, 1, node, -1, SQLITE_STATIC) != SQLITE_OK ||
	    sqlite3_bind_text(stmt, 2, sta, -1, SQLITE_STATIC) != SQLITE_OK)
		goto out;
	while (sqlite3_step(stmt) == SQLITE_ROW) {
		double t = bt10_station_value(stmt, 0);
		double a = bt10_station_value(stmt, 1), b = bt10_station_value(stmt, 2);
		const char *name = (const char *)sqlite3_column_text(stmt, 5);
		if (t <= 0 || t > now || t != (time_t)t)
			break;
		if (!result.rows) {
			if (now-t > gap)
				break;
			result.age = (unsigned)(now-t);
			result.phy_tx = bt10_station_value(stmt, 3);
			result.phy_rx = bt10_station_value(stmt, 4);
			latest = t;
			tx = a;
			rx = b;
			if (!name || strlen(name) >= sizeof(band))
				break;
			strcpy(band, name);
		} else if (!name || strcmp(name, band) || t >= previous || previous-t > gap ||
		           a > last_tx || b > last_rx)
			break;
		if (a < 0 || b < 0)
			break;
		previous = t;
		last_tx = a;
		last_rx = b;
		result.rows++;
		if (result.rows == 2) {
			result.tx = 8 * (tx-a) / (latest-t);
			result.rx = 8 * (rx-b) / (latest-t);
		} else if (result.rows == 10) {
			result.avg_tx = 8 * (tx-a) / (latest-t);
			result.avg_rx = 8 * (rx-b) / (latest-t);
		}
	}
out:
	sqlite3_finalize(stmt);
	sqlite3_close(db);
	return result;
}

static void bt10_station_number(FILE *stream, double value)
{
	if (value >= 0 && __builtin_isfinite(value))
		fprintf(stream, "\"%.12g\"", value);
	else
		fputs("null", stream);
}

static void bt10_station_json(FILE *stream, struct bt10_station_sample s)
{
	fputs("{\"data\":{\"tx\":", stream);
	bt10_station_number(stream, s.tx);
	fputs(",\"rx\":", stream);
	bt10_station_number(stream, s.rx);
	fputs(",\"avg_tx\":", stream);
	bt10_station_number(stream, s.avg_tx);
	fputs(",\"avg_rx\":", stream);
	bt10_station_number(stream, s.avg_rx);
	fputs("},\"phy\":{\"tx\":", stream);
	bt10_station_number(stream, s.phy_tx > 0 ? s.phy_tx : -1);
	fputs(",\"rx\":", stream);
	bt10_station_number(stream, s.phy_rx > 0 ? s.phy_rx : -1);
	fprintf(stream, "},\"rows\":%u,\"age\":%u,\"error_status\":\"200\"}", s.rows, s.age);
}
