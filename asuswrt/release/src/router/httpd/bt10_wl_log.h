/* BT10's Broadcom wl_status formatter always passes zero for sim_links.
 * wl_bss_info_v109_1_t contains mlo_cap and mld_addr, but no simultaneous
 * link count. Neither the number of associations nor the active bitmap
 * is a substitute. Correct just that complete vendor line, before the
 * ASP and feedback paths diverge. No driver polling or temporary file.
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int bt10_log_mlo(const char *line, size_t len)
{
	static const char prefix[] = "MLO: MLD Address: ";
	static const char suffix[] = " sim_links: 0";
	unsigned i;

	if (len != sizeof(prefix)-1 + 17 + sizeof(suffix)-1 ||
	    memcmp(line, prefix, sizeof(prefix)-1))
		return 0;
	line += sizeof(prefix)-1;
	for (i = 0; i < 17; ++i)
		if ((i % 3 == 2) ? line[i] != ':' :
		    !line[i] || !strchr("0123456789abcdefABCDEF", line[i]))
			return 0;
	return !memcmp(line+17, suffix, sizeof(suffix)-1);
}

static int bt10_wl_log(int eid, FILE *out, int all)
{
	char *buf = NULL, *line, *end, *next, *start;
	size_t size = 0;
	FILE *capture = open_memstream(&buf, &size);
	int ret;

	if (!capture)
		return 0;
	ret = all ? ej_wl_status_2g(eid, capture, 0, NULL) :
		ej_wl_status(eid, capture, 0, NULL, 0);
	if (fclose(capture) || !buf) {
		free(buf);
		return 0;
	}
	start = buf;
	for (line = buf; line < buf+size; line = next) {
		end = memchr(line, '\n', buf+size-line);
		next = end ? end+1 : buf+size;
		if (!end)
			end = next;
		if (end > line && end[-1] == '\r')
			--end;
		if (bt10_log_mlo(line, end-line)) {
			fwrite(start, 1, end-1-start, out);
			fputs("N/A (not reported by BSS)", out);
			start = end;
		}
	}
	fwrite(start, 1, buf+size-start, out);
	free(buf);
	return ferror(out) ? 0 : ret;
}
