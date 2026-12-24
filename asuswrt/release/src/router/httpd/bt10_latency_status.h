#ifndef BT10_LATENCY_STATUS_H
#define BT10_LATENCY_STATUS_H

#include "../shared/bt10_qos.h"

/* Authenticated, read-only snapshots. Keep settings separate from the last
 * observed state. Never serve raw status files or interpolate NVRAM text. */
#ifndef BT10_RUN_DIR
#define BT10_RUN_DIR "/var/run"
#endif

static void bt10_latency_status(char *url, FILE *stream)
{
	FILE *fp;
	char state[16], wan[16], extra;
	long now = uptime(), stamp;
	int mode, up, down, cpu, tx, rx, oem, nodes, valid, ready, assisted;
	(void)url;
	if (!is_router_mode() || nvram_match("re_mode", "1")) {
		fputs("{}", stream);
		return;
	}
	fprintf(stream, "{\"bt10_sqm\":%d,\"bt10_sqm_up\":%d,\"bt10_sqm_down\":%d,"
		"\"bt10_mlo_latency\":%d,\"qos\":%d,\"sqm\":",
		nvram_get_int("bt10_sqm"), nvram_get_int("bt10_sqm_up"),
		nvram_get_int("bt10_sqm_down"), nvram_get_int("bt10_mlo_latency"),
		bt10_qos_conflict());

	fp = fopen(BT10_RUN_DIR "/bt10-sqm.status", "r");
	if (fp && fscanf(fp, "%15[a-z] %15[a-zA-Z0-9_.-] %1d %8d %8d %3d %4d %4d %9ld %c",
			state, wan, &mode, &up, &down, &cpu, &tx, &rx, &stamp, &extra) == 9 &&
			stamp >= 0 && stamp <= now && now - stamp <= 30 &&
			mode <= 2 && up >= 0 && down >= 0 && cpu >= 0 && cpu <= 100 &&
			tx >= -1 && tx <= 100 && rx >= -1 && rx <= 100)
		fprintf(stream, "{\"state\":\"%s\",\"wan\":\"%s\",\"mode\":%d,"
			"\"up\":%d,\"down\":%d,\"cpu\":%d,\"tx\":%d,\"rx\":%d}",
			state, wan, mode, up, down, cpu, tx, rx);
	else
		fputs("null", stream);
	if (fp) fclose(fp);

	fputs(",\"mlo\":", stream);
	fp = fopen(BT10_RUN_DIR "/bt10-mlo-latency.status", "r");
	if (fp && fscanf(fp, "%1d %1d %5d %5d %5d %5d %9ld %c",
			&mode, &oem, &nodes, &valid, &ready, &assisted, &stamp, &extra) == 7 &&
			stamp >= 0 && stamp <= now && now - stamp <= 30 &&
			mode >= 1 && mode <= 2 && oem <= 1 &&
			nodes <= 6 && /* MAP_MAX_AGENT_COUNT in smarthaul.c */
			nodes >= valid && valid >= ready && ready >= assisted && assisted >= 0 &&
			(!assisted || (mode == 2 && oem)))
		fprintf(stream, "{\"mode\":%d,\"oem\":%d,\"nodes\":%d,"
			"\"valid\":%d,\"ready\":%d,\"assisted\":%d}",
			mode, oem, nodes, valid, ready, assisted);
	else
		fputs("null", stream);
	if (fp) fclose(fp);
	fputc('}', stream);
}
#endif
