/* Shared by BT10 rc (read) and the authenticated ASUS httpd (read/write). */
#ifndef BT10_AGH_CREDENTIALS_H
#define BT10_AGH_CREDENTIALS_H

#include <errno.h>
#include <fcntl.h>
#include <string.h>
#include <sys/stat.h>
#include <unistd.h>

#ifndef AGH_CREDENTIAL_DIR
#define AGH_CREDENTIAL_DIR "/jffs/bt10-adguard"
#endif
#define AGH_CREDENTIAL_PATH AGH_CREDENTIAL_DIR "/credentials"
#define AGH_DEFAULT_HASH "$2b$10$CWPDHJTZXRiBx99bWKlZu.71jOwR0FXbunOtm6p7bwaeniGfMuEwe"

static inline int agh_username_valid(const char *s)
{
	size_t len = strspn(s, "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789._-");
	return len && len <= 32 && s[len] == 0;
}

static inline int agh_private_dir(void)
{
	struct stat st;
	if (lstat(AGH_CREDENTIAL_DIR, &st))
		return -1;
	if (!S_ISDIR(st.st_mode) || st.st_uid != geteuid() || (st.st_mode & 077)) {
		errno = EACCES;
		return -1;
	}
	return 0;
}

/* Two lines, username and bcrypt. Only a missing record gets factory
 * credentials. Reject unsafe permissions and corrupt or truncated data. */
static inline int agh_credentials_read(char username[33], char hash[61])
{
	char record[32 + 1 + 60 + 1 + 1];
	struct stat st;
	int fd = -1;
	ssize_t n;
	if (!agh_private_dir())
		fd = open(AGH_CREDENTIAL_PATH, O_RDONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
	if (fd < 0) {
		if (errno != ENOENT) return -1;
		strcpy(username, "admin");
		strcpy(hash, AGH_DEFAULT_HASH);
		return 0;
	}
	if (fstat(fd, &st) || !S_ISREG(st.st_mode) || st.st_uid != geteuid() ||
	    (st.st_mode & 077) || st.st_nlink != 1 || st.st_size < 63 || st.st_size > 94) {
		close(fd);
		return -1;
	}
	n = read(fd, record, sizeof(record));
	close(fd);
	if (n != st.st_size || memchr(record, 0, n) || record[n-1] != '\n' || record[n-62] != '\n')
		return -1;
	record[n-1] = record[n-62] = 0;
	const char *saved = record + n - 61;
	if (!agh_username_valid(record) || strncmp(saved, "$2b$10$", 7) ||
	    strspn(saved+7, "./ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789") != 53)
		return -1;
	strcpy(username, record);
	strcpy(hash, saved);
	return 0;
}
#endif
