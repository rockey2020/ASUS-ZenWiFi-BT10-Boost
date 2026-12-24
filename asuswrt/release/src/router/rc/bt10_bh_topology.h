#ifndef BT10_BH_TOPOLOGY_H
#define BT10_BH_TOPOLOGY_H

#define BH_PORTS 24
struct bh_port {
	char dev[16], peer[16], group[32];
	unsigned index;
	int down, retry;
	unsigned links, active_mask; /* association count and active unit bitmap */
	unsigned char station[3][6]; /* reassociation guard, never serialized */
	unsigned short aid[3];
	unsigned char bssid[3][6];
	unsigned age[3], members[3]; /* latest association age and exact egress set */
	unsigned filled; /* unit mask, cfg gaps or STA-only evidence */
	const char *detail; /* specific discovery failure, observer rows only */
	const char *observe; /* non-NULL: RTT only, no kernel interface */
	int air_us; /* sum of cumulative medium access delay deltas, -1 if absent */
	int air_busy; /* 1 only if corroborated per-peer driver pressure */
};

/* One row per proven egress, followed by optional RTT-only nodes.
 * A group is never split for capacity. Never shape an observation row. */
int bh_discover(struct bh_port *ports, int capacity);

#endif
