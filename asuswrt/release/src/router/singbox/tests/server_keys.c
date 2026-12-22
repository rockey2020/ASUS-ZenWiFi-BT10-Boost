/* Isolated host / ARM harness for the private credential helpers. No
 * credentials on argv and no writes outside the test process. */
#include "../config.c"
#include "../server_keys.h"
int main(int argc, char **argv)
{
	char buf[16384];
	if (argc!=2 || !fgets(buf,sizeof(buf),stdin)) return 2;
	Json *item=parse(buf);
	if (!item) return 2;
	int create=!strcmp(argv[1],"generate");
	int ok=(!create || srv_generate(item)) && srv_material_ok(item);
	if (create && ok) puts(encode(item));
	json_object_put(item);
	return !ok;
}
