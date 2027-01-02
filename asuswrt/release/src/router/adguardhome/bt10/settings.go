// BT10 integration for AdGuard Home v1.0.3.  GPL-3.0.
// The firmware owns the login, listener addresses, DHCP and proxy tunnels.
// Only settings edited through the dashboard should outlive this process.
package home

import (
	"bytes"
	"errors"
	"fmt"
	"log/slog"
	"os"
	"path/filepath"

	"github.com/AdguardTeam/AdGuardHome/internal/configmgr"
	"github.com/AdguardTeam/AdGuardHome/internal/dnsforward"
	"github.com/google/renameio/v2/maybe"
	yaml "go.yaml.in/yaml/v4"
)

var bt10Dir = os.Getenv("BT10_AGH_DIR")
var bt10Proxy = os.Getenv("BT10_AGH_PROXY") == "1"

const bt10DNSVer202620 = 202620
const bt10DNSVer = 202625
const bt10ProxyCacheMaxTTL uint32 = 86400

// bt10ClampProxyCacheTTL enforces the < 90000s pxdom ipset timeout invariant
// while proxy mode is active: cache_ttl_max is clamped into [1, 86400] and
// cache_ttl_min is kept <= cache_ttl_max so startup never triggers .bad.
func bt10ClampProxyCacheTTL(d *configmgr.DNSConfig) {
	if !bt10Proxy || d == nil {
		return
	}
	if d.CacheMaxTTL == 0 || d.CacheMaxTTL > bt10ProxyCacheMaxTTL {
		d.CacheMaxTTL = bt10ProxyCacheMaxTTL
	}
	if d.CacheMinTTL > d.CacheMaxTTL {
		d.CacheMinTTL = d.CacheMaxTTL
	}
}

// Do not persist bridge addresses, credentials or the loopback DoH stamps.
// Preserve direct-mode preferences even if the user edits filters in proxy mode.
var bt10Direct = []string{"upstream_dns", "bootstrap_dns", "fallback_dns",
	"local_ptr_upstreams", "use_private_ptr_resolvers", "use_http3_upstreams",
	"edns_client_subnet", "upstream_mode"}
var bt10SavedDirect = make(map[string]any)
var bt10TemplateUpstreams []string

var bt10LegacyFactoryUpstreams = []string{
	"https://dns.cloudflare.com/dns-query",
	"https://dns.google/dns-query",
	"https://doh.opendns.com/dns-query",
}

func bt10StringSlice(v any) ([]string, bool) {
	items, ok := v.([]any)
	if !ok {
		return nil, false
	}
	out := make([]string, 0, len(items))
	for _, item := range items {
		s, ok := item.(string)
		if !ok {
			return nil, false
		}
		out = append(out, s)
	}
	return out, true
}

func bt10SameStrings(a, b []string) bool {
	if len(a) != len(b) {
		return false
	}
	for i := range a {
		if a[i] != b[i] {
			return false
		}
	}
	return true
}

func bt10DocVersion(doc map[string]any) int {
	switch v := doc["bt10_dns_ver"].(type) {
	case int:
		return v
	case int64:
		return int(v)
	case uint64:
		return int(v)
	case float64:
		return int(v)
	default:
		return 0
	}
}

func bt10Int64(v any) (int64, bool) {
	switch n := v.(type) {
	case int:
		return int64(n), true
	case int64:
		return n, true
	case uint64:
		return int64(n), true
	case float64:
		return int64(n), true
	default:
		return 0, false
	}
}

// One-time migration for legacy pre-2026.20 JFFS settings.yaml snapshots:
// clear stale factory defaults so the 2026.20 template's parallel mode,
// optimistic cache, direct-mode ECS and dynamic WAN ISP DNS take effect once,
// while preserving any user-customized upstreams and all future dashboard edits.
func bt10MigrateDNS(p, direct map[string]any) {
	dns, ok := p["dns"].(map[string]any)
	if !ok {
		return
	}
	if opt, ok := dns["cache_optimistic"].(bool); ok && !opt {
		delete(dns, "cache_optimistic")
	}
	target := dns
	if bt10Proxy {
		target = direct
	}
	if mode, ok := target["upstream_mode"].(string); ok && (mode == "" || mode == "load_balance") {
		delete(target, "upstream_mode")
	}
	if ecs, ok := target["edns_client_subnet"].(map[string]any); ok {
		enabled, _ := ecs["enabled"].(bool)
		useCustom, _ := ecs["use_custom"].(bool)
		if !enabled && !useCustom {
			delete(target, "edns_client_subnet")
		}
	}
	if ups, ok := bt10StringSlice(target["upstream_dns"]); ok &&
		bt10SameStrings(ups, bt10LegacyFactoryUpstreams) {
		delete(target, "upstream_dns")
	}
}

// One-time migration for pre-2026.25 JFFS snapshots: upgrade exact legacy
// factory defaults (4 MiB cache, 10s upstream timeout, 0/0 TTL bounds, 7d
// querylog) while strictly preserving any manual user overrides.
func bt10MigrateDNS202625(p, tplDoc map[string]any) {
	if dns, ok := p["dns"].(map[string]any); ok {
		if sz, ok := bt10Int64(dns["cache_size"]); ok && sz == 4194304 {
			delete(dns, "cache_size")
		}
		if to, ok := dns["upstream_timeout"].(string); ok && (to == "" || to == "10s") {
			delete(dns, "upstream_timeout")
		}
		// Only migrate TTL bounds when BOTH min and max remain at legacy 0,
		// preventing a manual cache_ttl_max (e.g. 30) from triggering min > max.
		// Populate from template rather than deleting so bt10Select's required-key
		// check keeps passing both in proxy mode and on subsequent reboots.
		minV, hasMin := bt10Int64(dns["cache_ttl_min"])
		maxV, hasMax := bt10Int64(dns["cache_ttl_max"])
		if (!hasMin || minV == 0) && (!hasMax || maxV == 0) {
			var tplDNS map[string]any
			if tplDoc != nil {
				tplDNS, _ = tplDoc["dns"].(map[string]any)
			}
			if tplDNS != nil && tplDNS["cache_ttl_min"] != nil {
				dns["cache_ttl_min"] = tplDNS["cache_ttl_min"]
			} else {
				dns["cache_ttl_min"] = 0
			}
			if tplDNS != nil && tplDNS["cache_ttl_max"] != nil {
				dns["cache_ttl_max"] = tplDNS["cache_ttl_max"]
			} else {
				dns["cache_ttl_max"] = 86400
			}
		}
	}
	if ql, ok := p["querylog"].(map[string]any); ok {
		if ivl, ok := ql["interval"].(string); ok && (ivl == "7d" || ivl == "168h") {
			delete(ql, "interval")
		}
	}
}

func bt10Select(doc, direct map[string]any, saving bool) (map[string]any, error) {
	out := make(map[string]any)
	for _, key := range []string{"language", "theme", "dns", "filtering", "filters",
		"whitelist_filters", "user_rules", "querylog", "statistics", "clients"} {
		// All dashboard snapshots include these sections, even when their
		// lists are empty. A document cut at a line boundary can parse as
		// valid YAML but must not overwrite a complete backup.
		if doc[key] == nil {
			return nil, errors.New("incomplete BT10 settings")
		}
		out[key] = doc[key]
	}
	dns, ok := out["dns"].(map[string]any)
	// Proxy-only saves may omit direct upstreams. The common DNS fields
	// are always written, even when rate limiting is disabled.
	if !ok || dns["ratelimit"] == nil || dns["cache_ttl_min"] == nil || dns["cache_ttl_max"] == nil {
		return nil, errors.New("missing DNS settings")
	}
	for _, k := range []string{"bind_hosts", "port", "serve_plain_dns", "handle_ddr",
		"upstream_dns_file", "ipset_file", "trusted_proxies"} {
		delete(dns, k)
	}
	if !bt10Proxy && saving && len(bt10TemplateUpstreams) > 0 {
		// If the user did not customize upstreams (e.g. only edited filters),
		// avoid freezing transient boot-time WAN ISP DNS IPs into flash.
		if ups, ok := bt10StringSlice(dns["upstream_dns"]); ok &&
			bt10SameStrings(ups, bt10TemplateUpstreams) {
			delete(dns, "upstream_dns")
		}
	}
	if bt10Proxy {
		for _, k := range bt10Direct {
			if !saving {
				if val, ok := dns[k]; ok {
					direct[k] = val
				}
			}
			delete(dns, k)
			if saving {
				if val, ok := direct[k]; ok {
					dns[k] = val
				}
			}
		}
	}
	out["bt10_dns_ver"] = bt10DNSVer
	return out, nil
}

func bt10Path() (string, error) {
	fi, err := os.Lstat(bt10Dir)
	if err != nil {
		return "", err
	}
	if !fi.IsDir() || fi.Mode().Perm()&0077 != 0 {
		return "", errors.New("unsafe AdGuard Home settings directory")
	}
	return filepath.Join(bt10Dir, "settings.yaml"), nil
}

// Never follow a link or block on a pipe. An inaccessible file is not a
// damaged preference document and must not be replaced during recovery.
func bt10Read(path string) ([]byte, error) {
	fi, err := os.Lstat(path)
	if err != nil {
		return nil, err
	}
	if !fi.Mode().IsRegular() || fi.Mode().Perm()&0077 != 0 {
		return nil, errors.New("unsafe BT10 settings file")
	}
	return os.ReadFile(path)
}

func bt10Write(path string, data []byte) error {
	old, err := bt10Read(path)
	if err == nil && bytes.Equal(old, data) {
		return nil
	}
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	return maybe.WriteFile(path, data, 0600)
}

// During startup, stage both the configuration and the direct DNS fields.
// A failed typed unmarshal may already have changed nested maps and pointers.
// Keep the rc template intact until the entire candidate has been checked.
func bt10Apply(data, template []byte) ([]byte, bool, error) {
	var doc map[string]any
	if err := yaml.Unmarshal(data, &doc); err != nil {
		return nil, false, err
	}
	docVer := bt10DocVersion(doc)
	migrated := docVer < bt10DNSVer
	direct := make(map[string]any)
	p, err := bt10Select(doc, direct, false)
	if err != nil {
		return nil, false, err
	}
	if docVer < bt10DNSVer202620 {
		bt10MigrateDNS(p, direct)
	}
	if docVer < bt10DNSVer {
		var tplDoc map[string]any
		_ = yaml.Unmarshal(template, &tplDoc)
		bt10MigrateDNS202625(p, tplDoc)
	}
	buf, err := yaml.Marshal(p)
	if err != nil {
		return nil, false, err
	}
	candidate := &configuration{fileData: config.fileData}
	if err = yaml.Unmarshal(template, candidate); err != nil {
		return nil, false, err
	}
	if err = yaml.Unmarshal(buf, candidate); err != nil {
		return nil, false, err
	}
	if candidate.Filtering == nil || candidate.Filtering.BlockedServices == nil ||
		candidate.DNS.EDNSClientSubnet == nil || candidate.DNS.PendingRequests == nil ||
		candidate.Clients.Validate() != nil || configmgr.Theme(candidate.Theme).Validate() != nil {
		return nil, false, errors.New("invalid BT10 settings")
	}
	for _, client := range candidate.Clients.Persistent {
		client.Upstreams = nil
	}
	bt10ClampProxyCacheTTL(&candidate.DNS)

	// Reapply direct-mode preferences to the snapshot only. Never copy the
	// running proxy stamps, users, bind addresses or DHCP settings to flash.
	dns := &candidate.DNS
	if bt10Proxy {
		if _, err = bt10Select(p, direct, true); err != nil {
			return nil, false, err
		}
		if buf, err = yaml.Marshal(p); err != nil {
			return nil, false, err
		}
		// A broken direct-mode field is invisible in the running proxy
		// config. Check its type before it can replace a working backup.
		// Start from the rc template so keys cleared during one-time migration
		// keep valid defaults while any invalid persisted value still fails.
		var saved struct {
			DNS configmgr.DNSConfig `yaml:"dns"`
		}
		if err = yaml.Unmarshal(template, &saved); err != nil {
			return nil, false, err
		}
		if err = yaml.Unmarshal(buf, &saved); err != nil {
			return nil, false, err
		}
		dns = &saved.DNS
	}
	if err = dnsforward.ValidateBT10DNS(dns, candidate.Filtering, parseSubnetSet(dns.PrivateNets)); err != nil {
		return nil, false, err
	}
	config, bt10SavedDirect = candidate, direct
	return buf, migrated, nil
}

// A normal dashboard save supersedes any pending boot repair. Both writers
// take the upstream config mutex, including when HTTP and DNS start together.
var bt10PendingPaths []string
var bt10PendingData []byte
var bt10ReadOnly bool

// Called after decoding the fresh rc template, before AGH validates it.
func bt10Load(l *slog.Logger) error {
	defer func() {
		if config != nil {
			bt10ClampProxyCacheTTL(&config.DNS)
		}
	}()
	if bt10Dir == "" {
		return nil
	}
	if !bt10Proxy {
		bt10TemplateUpstreams = append([]string(nil), config.DNS.UpstreamDNS...)
	} else {
		bt10TemplateUpstreams = nil
	}
	path, err := bt10Path()
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	template, err := yaml.Marshal(config)
	if err != nil {
		return err
	}
	backup := path + ".bak"
	damaged := false
	for _, src := range []string{path, backup} {
		data, err := bt10Read(src)
		if errors.Is(err, os.ErrNotExist) {
			continue
		}
		if err != nil {
			return err
		}
		snapshot, migrated, err := bt10Apply(data, template)
		if err == nil {
			bt10PendingData = snapshot
			if migrated {
				bt10PendingPaths = []string{path, backup}
			} else if src == backup {
				bt10PendingPaths = []string{path}
				l.Warn("BT10 settings recovered from backup")
			} else {
				bt10PendingPaths = []string{backup}
			}
			return nil
		}
		damaged = true
		// Parser errors can contain private values. Keep only one damaged
		// primary for manual repair, without copying it over the backup.
		if src == path {
			l.Warn("BT10 settings invalid; trying backup")
			if os.Rename(path, path+".bad") != nil {
				bt10ReadOnly = true
				l.Warn("BT10 settings could not be isolated; saving disabled")
			}
		} else {
			l.Warn("BT10 settings backup invalid")
		}
	}
	if damaged {
		l.Warn("BT10 settings unavailable; using managed defaults")
	}
	return nil
}

// Only promote a migrated or recovered file once AGH actually starts DNS.
// A read-only or full JFFS must not bring down an already working resolver.
func bt10Started(l *slog.Logger) {
	if bt10Dir == "" {
		return
	}
	config.Lock()
	defer config.Unlock()
	if !bt10ReadOnly && bt10PendingData != nil {
		for _, dst := range bt10PendingPaths {
			if err := bt10Write(dst, bt10PendingData); err != nil {
				l.Warn("BT10 settings synchronization failed", "err", err)
			}
		}
		bt10PendingData = nil
		bt10PendingPaths = nil
	}
}

// Invoked under the upstream config mutex. No write for unchanged data.
// The session DB, statistics, query logs and downloaded lists stay in RAM.
func bt10Save(data []byte) error {
	if bt10ReadOnly {
		return errors.New("BT10 settings not saved; damaged file still in place")
	}
	if err := os.Mkdir(bt10Dir, 0700); err != nil && !errors.Is(err, os.ErrExist) {
		return err
	}
	path, err := bt10Path()
	if err != nil {
		return err
	}
	var doc map[string]any
	if err = yaml.Unmarshal(data, &doc); err != nil {
		return err
	}
	p, err := bt10Select(doc, bt10SavedDirect, true)
	if err != nil {
		return err
	}
	buf, err := yaml.Marshal(p)
	if err != nil {
		return err
	}
	bt10PendingData = nil
	bt10PendingPaths = nil
	if err = bt10Write(path, buf); err != nil {
		return fmt.Errorf("writing BT10 settings: %w", err)
	}
	if err = bt10Write(path+".bak", buf); err != nil {
		return fmt.Errorf("writing BT10 settings backup: %w", err)
	}
	return nil
}
