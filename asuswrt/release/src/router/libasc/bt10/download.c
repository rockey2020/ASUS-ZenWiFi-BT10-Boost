/* BT10 Boost: retain the vendor's local scanners and unrelated features.
 * The AHS and ASD daemons can request forced updates even when the
 * firmware page has opted out. Enforce the same choice on each download. */
#include <dlfcn.h>
#include "libasc.h"

#ifndef BT10_ASC_PROVIDER
#define BT10_ASC_PROVIDER "/usr/lib/libasc-asus.so"
#endif

int curl_download_file(int feature, const char *url, const char *file_path)
{
	typedef int (*download_fn)(int, const char *, const char *);
	void *provider;
	download_fn download;
	int result = LIBASC_INIT_FAIL;

	if (feature == AHS || feature == SECURITY_DAEMON)
		return LIBASC_CANNOT_GET_DL_PATH;

	/* Keep the prebuilt ASUS implementation for VPN and network map.
	 * Use a fixed, read-only path. No fallback to an alternate provider. */
	provider = dlopen(BT10_ASC_PROVIDER, RTLD_NOW | RTLD_LOCAL);
	if (!provider)
		return result;
	download = (download_fn)dlsym(provider, "curl_download_file");
	if (download && download != curl_download_file)
		result = download(feature, url, file_path);
	dlclose(provider);
	return result;
}
