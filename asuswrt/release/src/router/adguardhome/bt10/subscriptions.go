// BT10 integration for AdGuard Home v1.0.3. GPL-3.0.
package filtering

import (
	"os"
	"time"
)

var bt10Managed = os.Getenv("BT10_AGH_DIR") != ""
var bt10Clock = os.Getenv("BT10_AGH_CLOCK")

// BT10 stores downloaded lists on a RAM disk. Wait for the first clock sync
// before the automatic HTTPS requests, without delaying DNS or the dashboard.
// The existing update loop serializes this with manual refreshes and reloads.
func (d *DNSFilter) bt10Refresh(previous time.Duration) time.Duration {
	const poll = 5 * time.Second
	if bt10Clock != "" {
		if _, err := os.Stat(bt10Clock); err != nil {
			return poll
		}
	}

	d.conf.filtersMu.RLock()
	enabled := d.conf.FilteringEnabled
	d.conf.filtersMu.RUnlock()
	if !enabled {
		return poll
	}

	// Check both arrays even after a partial download. The upstream network
	// error flag only covers failure of an entire array.
	_, _, ok := d.tryRefreshFilters(true, true, false)
	if !ok {
		return poll
	}
	if len(d.listsToUpdate(&d.conf.Filters, false)) != 0 ||
		len(d.listsToUpdate(&d.conf.WhitelistFilters, false)) != 0 {
		if previous >= time.Hour {
			return 2 * poll
		}
		return min(2*previous, 5*time.Minute)
	}
	return time.Hour
}

// The router may still be counting seconds from 1970 when AGH creates
// its ID generator. Both kinds of subscriptions share one RAM directory.
// Reserve all saved IDs before loadFilters assigns IDs to missing entries.
func (d *DNSFilter) bt10ReserveIDs() {
	seed := d.idGen.current.Load()
	seen := make(map[uint64]bool)
	for _, lists := range [][]FilterYAML{d.conf.Filters, d.conf.WhitelistFilters} {
		for i := range lists {
			id := uint64(lists[i].ID)
			if seen[id] || id >= 1<<53 {
				// Reassign collisions and IDs outside the WebUI integer range.
				lists[i].ID = 0
				continue
			}
			seen[id] = true
			seed = max(seed, id)
		}
	}
	d.idGen.current.Store(seed)
}
