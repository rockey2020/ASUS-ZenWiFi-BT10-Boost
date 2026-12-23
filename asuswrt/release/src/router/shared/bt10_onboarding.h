#ifndef BT10_ONBOARDING_H
#define BT10_ONBOARDING_H

/* An active marker would turn an explicit Auto back into 11 on restart.
 * Retry a transient delete and, if deletion is unavailable, disable it in
 * place. Only "1" denotes ownership. */
static inline int bt10_release_ob_channel(void)
{
	int attempt;

	for (attempt = 0; attempt < 2; ++attempt)
		if (nvram_unset("bt10_ob_auto") == 0 && !nvram_match("bt10_ob_auto", "1"))
			return 0;
	if (nvram_set("bt10_ob_auto", "0") != 0 || !nvram_match("bt10_ob_auto", "0"))
		return -1;
	return 0;
}

/* A first-run NVRAM commit can happen before the wireless restart. Keep
 * ownership of our temporary auto setting across that commit or a reboot.
 * Never replace a channel supplied by the user or an AiMesh controller. */
static inline int bt10_finish_ob_channel(int explicit_channel)
{
	if (!nvram_match("bt10_ob_auto", "1"))
		return 0;

	if (!explicit_channel && nvram_match("x_Setting", "0") &&
	    nvram_match("sw_mode", "1") && !nvram_get_int("re_mode"))
		return 0;

	if (!explicit_channel && nvram_match("x_Setting", "1") &&
	    nvram_match("sw_mode", "1") && !nvram_get_int("re_mode") &&
	    nvram_match("wl2_chanspec", "0") && nvram_match("wl2_bw", "1") &&
	    (nvram_set("wl2_chanspec", "11") != 0 || !nvram_match("wl2_chanspec", "11")))
		return -1;
	return bt10_release_ob_channel();
}

/* BT10: wl2 is 2.4 GHz. Let the OEM ACS daemon select its channel and
 * signal obd_allow_scan while this unit is available for enrollment. */
static inline void bt10_prepare_ob_channel(void)
{
	if (bt10_finish_ob_channel(0) != 0 ||
	    !nvram_match("x_Setting", "0") || !nvram_match("sw_mode", "1") ||
	    nvram_get_int("re_mode") || nvram_get_int("cfg_master") ||
	    *nvram_safe_get("cfg_group") || !nvram_match("wl2_radio", "1") ||
	    !nvram_match("wl2_mode", "ap") || !nvram_match("wl2_bw", "1") ||
	    !nvram_match("wl2_chanspec", "11"))
		return;

	if (nvram_set("bt10_ob_auto", "1") == 0 && nvram_match("bt10_ob_auto", "1") &&
	    (nvram_set("wl2_chanspec", "0") != 0 || !nvram_match("wl2_chanspec", "0")))
		bt10_release_ob_channel();
}

#endif
