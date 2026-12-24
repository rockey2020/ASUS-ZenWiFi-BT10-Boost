#ifndef ASUS_BT10_SMARTHAUL_H
#define ASUS_BT10_SMARTHAUL_H

/* The BT10 has three radios. The SCB v2 RSSI array also has only three
 * entries, even though other MLO fields provide four. */
#define SH_LINKS 3
#define SH_NODES 6
#define SH_FULL 0xff
#define SH_LIMIT 0xf0
#define SH_MIN_FRAMES 32
#define SH_ALL(n) ((1 << (n)) - 1)

struct sh_config {
	int enabled, mode, anchor, cycle_ms, hits, cooldown, low, high, retry;
};

struct sh_report {
	struct ether_addr mac, mld, bssid[SH_LINKS];
	int map_unit, count, unit[SH_LINKS];
};

struct sh_counts {
	struct ether_addr station;
	uint32 tx, rx, success, exhausted, retries, age, timestamp;
	uint16 channel;
	int valid;
};

struct sh_link {
	int id, unit, band, rssi, txop, obss, retry, tid;
	unsigned long long traffic;
	struct sh_counts prev;
};

struct sh_node {
	struct sh_report report;
	struct sh_link link[SH_LINKS];
	int present, control, count;
	/* requested is a bitmap of unrestricted links. Zero means unknown.
	 * A successful write is NOT a cfg_client acknowledgement. */
	int requested, owned, pending, candidate, hits, wait, failures, idle;
};

int smarthaul_main(void);

#endif
