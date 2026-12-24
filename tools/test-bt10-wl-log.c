/* Compile with cc -std=c99 -Wall -Wextra -Werror tools/test-bt10-wl-log.c */
#define _GNU_SOURCE
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#define LINE "MLO: MLD Address: 02:10:aa:BA:98:76 sim_links: "
#define KNOWN "N/A (not reported by BSS)"
#define REST "SSID: \"" LINE "0\"\n" LINE "2\nMLO: MLD Address: invalid sim_links: 0\n"
static int ej_wl_status_2g(int eid, FILE *f, int argc, char **argv)
{
	assert(eid == 1 && !argc && !argv);
	fputs(LINE "0\n" REST LINE "0\r\n" LINE "0", f);
	return 3;
}
static int ej_wl_status(int eid, FILE *f, int argc, char **argv, int unit)
{
	assert(eid == 2 && !argc && !argv && !unit);
	fputs(REST, f);
	return 1;
}
#include "../asuswrt/release/src/router/httpd/bt10_wl_log.h"

static void test(int all, const char *expected)
{
	char *s = NULL;
	size_t n;
	FILE *fp = open_memstream(&s, &n);
	assert(fp);
	assert(bt10_wl_log(all ? 1 : 2, fp, all) == (all ? 3 : 1));
	assert(fclose(fp) == 0);
	assert(n == strlen(expected) && !strcmp(s, expected));
	free(s);
}
int main(void)
{
	test(0, REST);
	test(1, LINE KNOWN "\n" REST LINE KNOWN "\r\n" LINE KNOWN);
	puts("PASS BT10 BSS log placeholder, CRLF, SSID and nonzero preservation");
	return 0;
}
