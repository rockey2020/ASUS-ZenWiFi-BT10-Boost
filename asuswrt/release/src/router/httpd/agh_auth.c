/* Account provisioning only. The AdGuard Home UI performs its own login.
 * Never use generic CGI parsing, shell arguments, NVRAM, or a cleartext
 * temporary file for passwords. */
#define _GNU_SOURCE
#include "agh_auth.h"
#include "../adguardhome/credentials.h"
#include "../nettle/blowfish.h"
#include <json.h>
#include <openssl/asn1.h>
#include <stdlib.h>
#include <sys/random.h>

static int password_valid(const unsigned char *p, int n)
{
	/* bcrypt's limit is 72 bytes, not Unicode code points. */
	int nonblank = 0;
	if (n < 1 || n > 72) return 0;
	while (n) {
		unsigned long c;
		int size = UTF8_getc(p, n, &c);
		if (size <= 0 || c < 32 || (c >= 127 && c <= 159) ||
		    (c >= 0xd800 && c <= 0xdfff) || c > 0x10ffff)
			return 0;
		/* AGH's login form requires password.trim() to be nonempty.
		 * ECMAScript WhiteSpace and LineTerminator, except the C0 controls
		 * already rejected above. Preserve all bytes of nonblank passwords. */
		if (c != 0x20 && c != 0xa0 && c != 0x1680 && !(c >= 0x2000 && c <= 0x200a) &&
		    c != 0x2028 && c != 0x2029 && c != 0x202f && c != 0x205f && c != 0x3000 && c != 0xfeff)
			nonblank = 1;
		p += size;
		n -= size;
	}
	return nonblank;
}

static int save_account(const char *name, const char *hash)
{
	char temp[] = AGH_CREDENTIAL_PATH ".XXXXXX";
	char buf[95];
	int n = snprintf(buf, sizeof(buf), "%s\n%s\n", name, hash);
	if (n <= 0 || (size_t)n >= sizeof(buf) ||
	    (mkdir(AGH_CREDENTIAL_DIR, 0700) && errno != EEXIST) || agh_private_dir())
		return -1;
	int fd = mkstemp(temp);
	if (fd < 0) return -1;
	int ok = write(fd, buf, n) == n && !fsync(fd);
	if (close(fd) || !ok || rename(temp, AGH_CREDENTIAL_PATH)) {
		unlink(temp);
		return -1;
	}
	fd = open(AGH_CREDENTIAL_DIR, O_RDONLY | O_DIRECTORY | O_NOFOLLOW);
	if (fd >= 0) {
		fsync(fd);
		close(fd);
	}
	return 0;
}

/* This json-c version normalizes duplicate names, truncates keys at NUL
 * and replaces isolated UTF-16 surrogates. Do not silently accept a different
 * password. Require exactly two string keys and two string values, leaving
 * the full JSON grammar and type checks to json-c. */
static int account_shape(const char *body)
{
	unsigned quotes = 0;
	for (const char *p = body; *p; ++p) {
		if (*p == '"') ++quotes;
		if (*p != '\\') continue;
		if (!*++p) return 0;
		if (*p != 'u') continue;
		unsigned c;
		if (strspn(p+1, "0123456789abcdefABCDEF") < 4 || sscanf(p+1, "%4x", &c) != 1 ||
		    !c || (c >= 0xdc00 && c <= 0xdfff)) return 0;
		if (c >= 0xd800 && c <= 0xdbff) {
			if (strncmp(p+5, "\\u", 2) || sscanf(p+7, "%4x", &c) != 1 ||
			    c < 0xdc00 || c > 0xdfff) return 0;
			p += 6;
		}
		p += 4;
	}
	return quotes == 8;
}

static const char *update_account(const char *body, int len, char username[33],
                                  int *is_default)
{
	struct json_object *obj, *u, *p;
	struct json_tokener *tok;
	const char *error = "Invalid username or password";
	unsigned char hash[BLOWFISH_BCRYPT_HASH_SIZE], salt[BLOWFISH_BCRYPT_BINSALT_SIZE];
	if (!account_shape(body)) return error;
	tok = json_tokener_new_ex(3);
	if (!tok) return "Insufficient memory";
	json_tokener_set_flags(tok, JSON_TOKENER_STRICT);
	obj = json_tokener_parse_ex(tok, body, len + 1);
	if (json_tokener_get_error(tok) != json_tokener_success ||
	    !obj || !json_object_is_type(obj, json_type_object) ||
	    json_object_object_length(obj) != 2 ||
	    !json_object_object_get_ex(obj, "username", &u) || !json_object_is_type(u, json_type_string) ||
	    !json_object_object_get_ex(obj, "password", &p) || !json_object_is_type(p, json_type_string))
		goto done;
	const char *name = json_object_get_string(u);
	const char *password = json_object_get_string(p);
	int n = json_object_get_string_len(p);
	if ((size_t)json_object_get_string_len(u) != strlen(name) || !agh_username_valid(name) ||
	    !password_valid((const unsigned char *)password, n)) goto done;

	if (getrandom(salt, sizeof(salt), 0) != sizeof(salt) ||
	    !blowfish_bcrypt_hash(hash, n, (const uint8_t *)password, 2, (const uint8_t *)"2b", 10, salt))
		error = "Cannot generate password hash";
	else if (save_account(name, (const char *)hash))
		error = "Cannot save credentials to JFFS";
	else {
		strcpy(username, name);
		*is_default = !strcmp(password, "admin");
		error = NULL;
	}
done:
	if (obj) json_object_put(obj);
	json_tokener_free(tok);
	return error;
}

int agh_account_request(FILE *input, int len, char reply[192])
{
	char username[33], hash[61];
	int is_default = 0;
	const char *error = NULL;
	if (!len) {
		if (agh_credentials_read(username, hash))
			error = "Cannot read credentials from JFFS";
		else
			is_default = !strcmp(hash, AGH_DEFAULT_HASH) ||
			             blowfish_bcrypt_verify(5, (const uint8_t *)"admin", 60, (const uint8_t *)hash);
	} else {
		char body[AGH_REQUEST_MAX+1];
		if (len < 0 || len > AGH_REQUEST_MAX ||
		    fread(body, 1, len, input) != (size_t)len || memchr(body, 0, len))
			error = "Invalid request";
		else {
			body[len] = 0;
			error = update_account(body, len, username, &is_default);
		}
		explicit_bzero(body, sizeof(body));
	}
	if (error)
		snprintf(reply, 192, "{\"ok\":false,\"error\":\"%s\"}", error);
	else
		snprintf(reply, 192, "{\"ok\":true,\"username\":\"%s\",\"default_password\":%s}",
		         username, is_default ? "true" : "false");
	return len && !error;
}
