#ifndef BT10_BH_TOPOLOGY_H
#define BT10_BH_TOPOLOGY_H

#define BH_PORTS 24
struct bh_port {
	char dev[16], peer[16], group[32];
	unsigned index;
	int down, retry;
	unsigned links;
	int air_busy; /* 1 only if corroborated per-peer driver pressure */
};

/* One row per proven kernel egress. A group is never split for capacity. */
int bh_discover(struct bh_port *ports, int capacity);

#endif
