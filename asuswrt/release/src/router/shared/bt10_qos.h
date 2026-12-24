#ifndef BT10_QOS_H
#define BT10_QOS_H

/* Shared by the worker and the read-only HTTP status. With regular QoS
 * disabled, start_iQos() can still install Gear Accelerator on models
 * where Adaptive QoS is unavailable. Match that decision in qos_multiwan.c. */
static inline int bt10_qos_conflict(void)
{
	if (!nvram_match("qos_enable","0") || nvram_get_int("rb_enable")==1) return 1;
	if (!nvram_get_int("rog_enable")) return 0;
#ifdef RTCONFIG_BWDPI
	return !dump_dpi_support(INDEX_ADAPTIVE_QOS);
#else
	return 1;
#endif
}

#endif
