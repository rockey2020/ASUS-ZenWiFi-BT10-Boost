#ifndef _BT10_STUB_NET_TCP_H
#define _BT10_STUB_NET_TCP_H

#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <stdio.h>
#include <limits.h>
#include <errno.h>

typedef uint8_t u8;
typedef uint16_t u16;
typedef uint32_t u32;
typedef unsigned long long u64;
typedef int8_t s8;
typedef int16_t s16;
typedef int32_t s32;
typedef long long s64;
typedef uint8_t __u8;
typedef uint16_t __u16;
typedef uint32_t __u32;
typedef unsigned long long __u64;
typedef unsigned int uint;

#ifndef U16_MAX
#define U16_MAX ((u16)~0U)
#endif
#ifndef U32_MAX
#define U32_MAX ((u32)~0U)
#endif
#ifndef S32_MAX
#define S32_MAX ((s32)(U32_MAX >> 1))
#endif

#define HZ 1000
#define MSEC_PER_SEC 1000L
#define USEC_PER_MSEC 1000L
#define USEC_PER_SEC 1000000L
#define NSEC_PER_USEC 1000L
#define NSEC_PER_SEC 1000000000ULL

#define BITS_PER_TYPE(t) (sizeof(t) * 8U)
#define __read_mostly
#define __init
#define __exit
#define THIS_MODULE NULL
#define __stringify_1(x...) #x
#define __stringify(x...) __stringify_1(x)

#define likely(x) __builtin_expect(!!(x), 1)
#define unlikely(x) __builtin_expect(!!(x), 0)

#define READ_ONCE(x) (x)
#define WRITE_ONCE(x, val) ((x) = (val))
#define cmpxchg(ptr, old, newv) ({ \
	__typeof__(*(ptr)) __old = *(ptr); \
	if (__old == (old)) *(ptr) = (newv); \
	__old; \
})

#define BUILD_BUG_ON(cond) _Static_assert(!(cond), "BUILD_BUG_ON: " #cond)

#define container_of(ptr, type, member) ({ \
	const __typeof__(((type *)0)->member) *__mptr = (ptr); \
	(type *)((char *)__mptr - offsetof(type, member)); \
})

#define min(x, y) ({ \
	__typeof__(x) _min1 = (x); \
	__typeof__(y) _min2 = (y); \
	(void)(&_min1 == &_min2); \
	_min1 < _min2 ? _min1 : _min2; \
})

#define max(x, y) ({ \
	__typeof__(x) _max1 = (x); \
	__typeof__(y) _max2 = (y); \
	(void)(&_max1 == &_max2); \
	_max1 > _max2 ? _max1 : _max2; \
})

#define min_t(type, x, y) ({ \
	type __min1 = (x); \
	type __min2 = (y); \
	__min1 < __min2 ? __min1 : __min2; \
})

#define max_t(type, x, y) ({ \
	type __max1 = (x); \
	type __max2 = (y); \
	__max1 > __max2 ? __max1 : __max2; \
})

#define DIV_ROUND_UP(n, d) (((n) + (d) - 1) / (d))
#define DIV_ROUND_UP_ULL(ll, d) (((u64)(ll) + (d) - 1ULL) / (d))

#define do_div(n, base) ({ \
	u32 __base = (base); \
	u32 __rem = (u32)((u64)(n) % __base); \
	(n) = (u64)(n) / __base; \
	__rem; \
})

static inline u64 div_u64(u64 dividend, u32 divisor)
{
	return dividend / divisor;
}

static inline u64 div64_u64(u64 dividend, u64 divisor)
{
	return dividend / divisor;
}

static inline int fls64(u64 x)
{
	if (!x)
		return 0;
	return 64 - __builtin_clzll(x);
}

static int bt10_stub_warn_count;
#define WARN_ONCE(cond, fmt, ...) ({ \
	int __ret = !!(cond); \
	if (0) printf(fmt, ##__VA_ARGS__); \
	if (__ret) bt10_stub_warn_count++; \
	__ret; \
})
#define WARN_ON_ONCE(cond) ({ \
	int __ret = !!(cond); \
	if (__ret) bt10_stub_warn_count++; \
	__ret; \
})
#define pr_err_once(fmt, ...) ((void)0)
#define pr_warn_once(fmt, ...) ((void)0)

#define GSO_MAX_SIZE 65536
#define TCP_INIT_CWND 10
#define TCP_INFINITE_SSTHRESH 0x7fffffffU
#define TCP_CA_NAME_MAX 16
#define ICSK_CA_PRIV_SIZE (13 * sizeof(u64)) /* 104 bytes */

#define TCP_CONG_NON_RESTRICTED 0x1
#define TCP_CONG_NEEDS_ECN      0x2
#define TCP_CONG_FAST_ACK_MODE  0x8
#define TCP_CONG_HAS_EXT_OPS    0x10

#define TCPCB_SACKED_ACKED  0x01
#define TCPCB_SACKED_RETRANS 0x02
#define TCPCB_LOST          0x04
#define TCPCB_TAGBITS       0x07
#define TCPCB_EVER_RETRANS  0x80
#define TCPCB_RETRANS       (TCPCB_SACKED_RETRANS | TCPCB_EVER_RETRANS)

enum {
	SK_PACING_NONE = 0,
	SK_PACING_NEEDED = 1,
	SK_PACING_FQ = 2,
};

enum tcp_ca_state {
	TCP_CA_Open = 0,
	TCP_CA_Disorder = 1,
	TCP_CA_CWR = 2,
	TCP_CA_Recovery = 3,
	TCP_CA_Loss = 4,
};

enum tcp_ca_event {
	CA_EVENT_TX_START,
	CA_EVENT_CWND_RESTART,
	CA_EVENT_COMPLETE_CWR,
	CA_EVENT_LOSS,
	CA_EVENT_ECN_NO_CE,
	CA_EVENT_ECN_IS_CE,
	CA_EVENT_TLP_RECOVERY,
};

enum {
	INET_DIAG_NONE,
	INET_DIAG_MEMINFO,
	INET_DIAG_INFO,
	INET_DIAG_VEGASINFO,
	INET_DIAG_CONG,
	INET_DIAG_TOS,
	INET_DIAG_TCLASS,
	INET_DIAG_SKMEMINFO,
	INET_DIAG_SHUTDOWN,
	INET_DIAG_DCTCPINFO,
	INET_DIAG_PROTOCOL,
	INET_DIAG_SKV6ONLY,
	INET_DIAG_LOCALS,
	INET_DIAG_PEERS,
	INET_DIAG_PAD,
	INET_DIAG_MARK,
	INET_DIAG_BBRINFO,
};

struct tcp_bbr_info {
	__u32 bbr_bw_lo;
	__u32 bbr_bw_hi;
	__u32 bbr_min_rtt;
	__u32 bbr_pacing_gain;
	__u32 bbr_cwnd_gain;
};

union tcp_cc_info {
	struct tcp_bbr_info bbr;
};

struct list_head {
	struct list_head *next, *prev;
};

struct module;

struct netns_ipv4 {
	int sysctl_tcp_min_tso_segs;
	int sysctl_tcp_slow_start_after_idle;
	int sysctl_tcp_pacing_ss_ratio;
};

struct net {
	struct netns_ipv4 ipv4;
};

struct ack_sample {
	u32 pkts_acked;
	s32 rtt_us;
	u32 in_flight;
};

struct rate_sample {
	u64 prior_mstamp;
	u32 prior_delivered;
	s32 delivered;
	long interval_us;
	u32 snd_interval_us;
	u32 rcv_interval_us;
	long rtt_us;
	int losses;
	u32 acked_sacked;
	u32 prior_in_flight;
	bool is_app_limited;
	bool is_retrans;
	bool is_ack_delayed;
	u32 prior_lost;
	u32 tx_in_flight;
	s32 lost;
	bool is_acking_tlp_retrans_seq;
	bool is_ece;
};

struct sock;
struct sk_buff;

struct tcp_congestion_ops {
	struct list_head list;
	u32 key;
	u32 flags;
	void (*init)(struct sock *sk);
	void (*release)(struct sock *sk);
	u32 (*ssthresh)(struct sock *sk);
	void (*cong_avoid)(struct sock *sk, u32 ack, u32 acked);
	void (*set_state)(struct sock *sk, u8 new_state);
	void (*cwnd_event)(struct sock *sk, enum tcp_ca_event ev);
	void (*in_ack_event)(struct sock *sk, u32 flags);
	u32 (*undo_cwnd)(struct sock *sk);
	void (*pkts_acked)(struct sock *sk, const struct ack_sample *sample);
	u32 (*min_tso_segs)(struct sock *sk);
	u32 (*sndbuf_expand)(struct sock *sk);
	void (*cong_control)(struct sock *sk, const struct rate_sample *rs);
	size_t (*get_info)(struct sock *sk, u32 ext, int *attr,
			   union tcp_cc_info *info);
	char name[TCP_CA_NAME_MAX];
	struct module *owner;
};

struct tcp_congestion_ops_ext {
	struct tcp_congestion_ops ops;
	void (*skb_marked_lost)(struct sock *sk, const struct sk_buff *skb);
	void (*tlp_probe_sent)(struct sock *sk, bool is_app_limited);
};

static inline const struct tcp_congestion_ops_ext *
tcp_ca_ext_ops(const struct tcp_congestion_ops *ca_ops)
{
	return (ca_ops->flags & TCP_CONG_HAS_EXT_OPS) ?
		container_of(ca_ops, const struct tcp_congestion_ops_ext, ops) :
		NULL;
}

struct tcp_skb_cb {
	u32 seq;
	u32 end_seq;
	u16 tcp_gso_segs;
	u16 tcp_gso_size;
	u8  sacked;
	u8  pad0[3];
	struct {
		u64 first_tx_mstamp;
		u64 delivered_mstamp;
		u32 delivered;
		u32 in_flight;
		u8  is_app_limited:1;
	} tx;
	u8  pad_to_72[72 - 48];
};

#define TCPCB_IN_FLIGHT_BITS 20
#define TCPCB_IN_FLIGHT_MAX  ((1U << TCPCB_IN_FLIGHT_BITS) - 1U)

struct tcp_skb_bbr_cb {
	u32 tx_in_flight:20,
	    unused:12;
	u32 tx_lost;
};

struct sk_buff {
	char cb[80] __attribute__((aligned(8)));
};

#define TCP_SKB_CB(__skb) ((struct tcp_skb_cb *)&((__skb)->cb[0]))
#define TCP_SKB_BBR_CB(__skb) \
	((struct tcp_skb_bbr_cb *)&((__skb)->cb[sizeof(struct tcp_skb_cb)]))

struct sock {
	struct net *sk_net_ptr;
	unsigned long sk_pacing_rate;
	unsigned long sk_max_pacing_rate;
	u32 sk_pacing_status;
	u8 sk_pacing_shift;
};

struct inet_connection_sock {
	struct sock icsk_sk;
	u32 icsk_rto;
	const struct tcp_congestion_ops *icsk_ca_ops;
	u8 icsk_ca_state;
	u64 icsk_ca_priv[ICSK_CA_PRIV_SIZE / sizeof(u64)] __attribute__((aligned(8)));
};

struct tcp_sock {
	struct inet_connection_sock inet_conn;
	u64 tcp_mstamp;
	u64 delivered_mstamp;
	u32 snd_nxt;
	u32 snd_una;
	u32 snd_cwnd;
	u32 snd_cwnd_cnt;
	u32 snd_cwnd_clamp;
	u32 snd_ssthresh;
	u32 prior_cwnd;
	u32 mss_cache;
	u32 srtt_us;
	u32 min_rtt_val;
	u32 packets_out;
	u32 retrans_out;
	u32 sacked_out;
	u32 lost_out;
	u32 delivered;
	u32 lost;
	u32 app_limited;
	u32 lsndtime;
	u8 is_cwnd_limited:1,
	   is_sack_reneg:1;
};

static inline struct inet_connection_sock *inet_csk(const struct sock *sk)
{
	return (struct inet_connection_sock *)sk;
}

static inline void *inet_csk_ca(const struct sock *sk)
{
	return (void *)inet_csk(sk)->icsk_ca_priv;
}

static inline struct tcp_sock *tcp_sk(const struct sock *sk)
{
	return (struct tcp_sock *)sk;
}

static inline struct net *sock_net(const struct sock *sk)
{
	return sk->sk_net_ptr;
}

#define BT10_HAVE_TCP_SND_CWND 1
static inline u32 tcp_snd_cwnd(const struct tcp_sock *tp)
{
	return tp->snd_cwnd;
}

static inline void tcp_snd_cwnd_set(struct tcp_sock *tp, u32 val)
{
	tp->snd_cwnd = val;
}

static inline u32 tcp_min_rtt(const struct tcp_sock *tp)
{
	return tp->min_rtt_val;
}

static inline u32 tcp_packets_in_flight(const struct tcp_sock *tp)
{
	return tp->packets_out - (tp->sacked_out + tp->lost_out) + tp->retrans_out;
}

static inline u32 tcp_skb_pcount(const struct sk_buff *skb)
{
	return TCP_SKB_CB(skb)->tcp_gso_segs ? TCP_SKB_CB(skb)->tcp_gso_segs : 1U;
}

static inline bool tcp_skb_tx_in_flight_is_suspicious(u32 skb_pcount,
						      u32 skb_sacked_flags,
						      u32 tx_in_flight)
{
	return (skb_pcount > tx_in_flight) && !(skb_sacked_flags & TCPCB_LOST);
}

static inline u32 tcp_stamp_us_delta(u64 t1, u64 t0)
{
	return max_t(s64, (s64)(t1 - t0), 0);
}

static inline u32 tcp_stamp32_us_delta(u32 t1, u32 t0)
{
	return max_t(s32, (s32)(t1 - t0), 0);
}

static inline bool before(u32 seq1, u32 seq2)
{
	return (s32)(seq1 - seq2) < 0;
}

#define after(seq2, seq1) before(seq1, seq2)

static inline bool time_after32(u32 a, u32 b)
{
	return (s32)(b - a) < 0;
}

static inline bool time_between32(u32 t, u32 min_v, u32 max_v)
{
	return (u32)(t - min_v) <= (u32)(max_v - min_v);
}

static u32 bt10_stub_jiffies32;
#define tcp_jiffies32 bt10_stub_jiffies32

static inline u32 jiffies_to_usecs(const unsigned long j)
{
	return (u32)(j * (USEC_PER_SEC / HZ));
}

static inline unsigned long usecs_to_jiffies(const unsigned int u)
{
	return DIV_ROUND_UP(u, USEC_PER_SEC / HZ);
}

static inline unsigned long msecs_to_jiffies(const unsigned int m)
{
	return m; /* HZ == 1000 */
}

static u32 bt10_stub_rand_val;
static inline u32 prandom_u32_max(u32 ep_ro)
{
	return ep_ro ? (bt10_stub_rand_val % ep_ro) : 0U;
}

static inline bool tcp_in_slow_start(const struct tcp_sock *tp)
{
	return tp->snd_cwnd < tp->snd_ssthresh;
}

static inline bool tcp_is_cwnd_limited(const struct sock *sk)
{
	return tcp_sk(sk)->is_cwnd_limited;
}

static inline bool tcp_in_cwnd_reduction(const struct sock *sk)
{
	u8 st = inet_csk(sk)->icsk_ca_state;
	return st == TCP_CA_CWR || st == TCP_CA_Recovery;
}

static inline u32 tcp_slow_start(struct tcp_sock *tp, u32 acked)
{
	u32 cwnd = min(tp->snd_cwnd + acked, tp->snd_ssthresh);
	acked -= cwnd - tp->snd_cwnd;
	tp->snd_cwnd = min(cwnd, tp->snd_cwnd_clamp);
	return acked;
}

static inline void tcp_cong_avoid_ai(struct tcp_sock *tp, u32 w, u32 acked)
{
	if (tp->snd_cwnd_cnt >= w) {
		tp->snd_cwnd_cnt = 0;
		tp->snd_cwnd++;
	}
	tp->snd_cwnd_cnt += acked;
	if (tp->snd_cwnd_cnt >= w) {
		u32 delta = tp->snd_cwnd_cnt / w;
		tp->snd_cwnd_cnt -= delta * w;
		tp->snd_cwnd += delta;
	}
	tp->snd_cwnd = min(tp->snd_cwnd, tp->snd_cwnd_clamp);
}

static inline u32 tcp_reno_undo_cwnd(struct sock *sk)
{
	const struct tcp_sock *tp = tcp_sk(sk);
	return max(tp->snd_cwnd, tp->prior_cwnd);
}

static struct tcp_congestion_ops *bt10_stub_registered_cc[8];
static int bt10_stub_registered_cc_cnt;

static inline int tcp_register_congestion_control(struct tcp_congestion_ops *ca)
{
	if (bt10_stub_registered_cc_cnt < 8)
		bt10_stub_registered_cc[bt10_stub_registered_cc_cnt++] = ca;
	return 0;
}

static inline void tcp_unregister_congestion_control(struct tcp_congestion_ops *ca)
{
	(void)ca;
}

struct kernel_param {
	void *arg;
};

struct kernel_param_ops {
	int (*set)(const char *val, const struct kernel_param *kp);
	int (*get)(char *buffer, const struct kernel_param *kp);
};

static inline int kstrtoint(const char *s, unsigned int base, int *res)
{
	char *end = NULL;
	long v;
	if (!s || !*s)
		return -EINVAL;
	errno = 0;
	v = strtol(s, &end, (int)base);
	if (errno || end == s || *end != '\0' || v < INT_MIN || v > INT_MAX)
		return -EINVAL;
	*res = (int)v;
	return 0;
}

static inline int param_set_int(const char *val, const struct kernel_param *kp)
{
	int v;
	int ret = kstrtoint(val, 10, &v);
	if (ret)
		return ret;
	*(int *)kp->arg = v;
	return 0;
}

static inline int param_get_int(char *buffer, const struct kernel_param *kp)
{
	return snprintf(buffer, 32, "%d", *(int *)kp->arg);
}

#define module_param(name, type, perm)
#define module_param_cb(name, ops, arg, perm)
#define MODULE_PARM_DESC(parm, desc)
#define MODULE_AUTHOR(a)
#define MODULE_LICENSE(l)
#define MODULE_DESCRIPTION(d)
#define MODULE_VERSION(v)
#define module_init(fn)
#define module_exit(fn)

#endif /* _BT10_STUB_NET_TCP_H */
