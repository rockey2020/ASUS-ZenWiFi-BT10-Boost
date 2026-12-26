#ifndef ASUS_BT10_SMARTHAUL_H
#define ASUS_BT10_SMARTHAUL_H

/* The BT10 has three radios. The SCB v2 RSSI array also has only three
 * entries, even though other MLO fields provide four. */
#define SH_LINKS 3
#define SH_NODES 6
#define SH_FULL 0xff
#define SH_LIMIT 0xf0
#define SH_MIN_FRAMES 32
#define SH_SAMPLE_MAX_MS 30000
#define SH_EXHAUST_WARN 5  /* percent of completed unicast frames */
#define SH_EXHAUST_HIGH 20
#define SH_RECHECK 20 /* reopen to remeasure the limited path */
#define SH_RECHECK_MAX 80 /* 240s max reprobe backoff at default 3s cycle */
#define SH_REPROBE_COOLDOWN 2 /* short observation cooldown after active reprobe */
#define SH_ALL(n) ((1 << (n)) - 1)

struct sh_config {
	int enabled, mode, anchor, cycle_ms, hits, cooldown, low, high, retry;
};

struct sh_report {
	struct ether_addr mac, mld, bssid[SH_LINKS];
	int map_unit, count, unit[SH_LINKS];
};

struct sh_counts {
	struct ether_addr station, mld, cap;
	uint32 tx, rx, success, exhausted, retries, age, timestamp;
	uint16 channel, aid;
	uint64 tx_bytes, rx_bytes;
	long long sampled;
	int scb, authorized, members;
	int valid;
};

struct sh_window {
	int rssi, retry;
	unsigned tx_kbps, rx_kbps;
};

/* Completed, non-overlapping samples. The latest poll remains separate. */
struct sh_sample_counts {
	uint32 successes, retries, drops, ms;
	uint64 traffic, tx_bytes, rx_bytes;
	int ready;
};

struct sh_link {
	int id, unit, band, rssi, txop, obss, ext_busy_raw, ext_busy, ext_ewma_q8, ext_valid, bgnoise;
	int retry, exhausted, tid;
	uint32 successes;
	unsigned long long traffic;
	struct sh_counts prev;
	struct sh_sample_counts sample;
	struct ether_addr bssid, sta;
	int bss, active, assoc, tid_ul, tid_dl, channel, bw;
	const char *reason, *rssi_src, *msi, *tid_src, *lookup;
	int verified;
	uint32 tx_phy, rx_phy, tx_rspec, rx_rspec;
	uint32 ms, tx_pkts, rx_pkts, retries, drops;
	uint64 tx_bytes, rx_bytes;
	unsigned tx_kbps, rx_kbps;
	struct sh_window history[3];
	int windows, stability, mean_retry;
	unsigned mean_tx, mean_rx;
};

/* Associations must still identify the original target before a restore.
 * A link can be inactive for traffic while still associated. */
struct sh_association {
	struct sh_report report;
	struct ether_addr cap, mld, peer[SH_LINKS];
	uint16 aid[SH_LINKS];
	uint32 age[SH_LINKS];
};

struct sh_node {
	struct sh_report report;
	struct sh_link link[SH_LINKS];
	int present, control, count;
	int active, assoc, effective_active, effective_assoc, expected, reported_assoc;
	const char *maps, *scb;
	unsigned scb_tries, scb_zero, scb_exact, scb_foreign, scb_local, scb_alias, scb_bad, scb_io;
	int rtt_us, base_rtt, slow, rtt_tail_us, rtt_n, base_tail, busy;
	int fresh;
	long long rtt_stamp, checked_stamp;
	const char *reason;
	struct sh_association observed, owner;
	int limited, reopen, retry_re;
	int backoff_level, clean_hits, open_healthy, last_limited, reprobe_open;
	/* requested is a bitmap of unrestricted links. Zero means unknown.
	 * A successful write is NOT a cfg_client acknowledgement. */
	int requested, owned, pending, candidate, hits, wait, failures, idle, held;
	long long last_hit;
};

int smarthaul_main(void);

#endif
