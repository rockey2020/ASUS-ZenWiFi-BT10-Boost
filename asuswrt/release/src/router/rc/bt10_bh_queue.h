/* Per-egress queue owner. Caller serializes all operations, including recovery. */
#ifndef BT10_BH_QUEUE_H
#define BT10_BH_QUEUE_H

struct bh_qstat {
	int owned, counted; /* distinguish noqueue from a measured zero */
	unsigned long long bytes;
	unsigned direct; /* HTB packets bypassing the class, cumulative */
	unsigned backlog, drops, rate; /* bytes, packets, kbit/s */
};

/* Zero on success. A failed read is not an idle sample. */
int bh_qread(const char *dev, unsigned index, struct bh_qstat *q);
int bh_qset(const char *dev, unsigned index, unsigned rate);
int bh_qdrop(const char *dev, unsigned index);
int bh_qcleanup(void);
#endif
