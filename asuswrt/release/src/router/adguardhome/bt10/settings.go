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

// Do not persist bridge addresses, credentials or the loopback DoH stamps.
// Preserve direct-mode preferences even if the user edits filters in proxy mode.
var bt10Direct = []string{"upstream_dns", "bootstrap_dns", "fallback_dns",
	"local_ptr_upstreams", "use_private_ptr_resolvers", "use_http3_upstreams"}
var bt10SavedDirect = make(map[string]any)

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
func bt10Apply(data, template []byte) ([]byte, error) {
	var doc map[string]any
	if err := yaml.Unmarshal(data, &doc); err != nil {
		return nil, err
	}
	direct := make(map[string]any)
	p, err := bt10Select(doc, direct, false)
	if err != nil {
		return nil, err
	}
	buf, err := yaml.Marshal(p)
	if err != nil {
		return nil, err
	}
	candidate := &configuration{fileData: config.fileData}
	if err = yaml.Unmarshal(template, candidate); err != nil {
		return nil, err
	}
	if err = yaml.Unmarshal(buf, candidate); err != nil {
		return nil, err
	}
	if candidate.Filtering == nil || candidate.Filtering.BlockedServices == nil ||
		candidate.DNS.EDNSClientSubnet == nil || candidate.DNS.PendingRequests == nil ||
		candidate.Clients.Validate() != nil || configmgr.Theme(candidate.Theme).Validate() != nil {
		return nil, errors.New("invalid BT10 settings")
	}
	for _, client := range candidate.Clients.Persistent {
		client.Upstreams = nil
	}

	// Reapply direct-mode preferences to the snapshot only. Never copy the
	// running proxy stamps, users, bind addresses or DHCP settings to flash.
	dns := &candidate.DNS
	if bt10Proxy {
		if _, err = bt10Select(p, direct, true); err != nil {
			return nil, err
		}
		if buf, err = yaml.Marshal(p); err != nil {
			return nil, err
		}
		// A broken direct-mode field is invisible in the running proxy
		// config. Check its type before it can replace a working backup.
		var saved struct {
			DNS configmgr.DNSConfig `yaml:"dns"`
		}
		if err = yaml.Unmarshal(buf, &saved); err != nil {
			return nil, err
		}
		dns = &saved.DNS
	}
	if err = dnsforward.ValidateBT10DNS(dns, candidate.Filtering, parseSubnetSet(dns.PrivateNets)); err != nil {
		return nil, err
	}
	config, bt10SavedDirect = candidate, direct
	return buf, nil
}

// A normal dashboard save supersedes any pending boot repair. Both writers
// take the upstream config mutex, including when HTTP and DNS start together.
var bt10PendingPath string
var bt10PendingData []byte
var bt10ReadOnly bool

// Called after decoding the fresh rc template, before AGH validates it.
func bt10Load(l *slog.Logger) error {
	if bt10Dir == "" {
		return nil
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
		snapshot, err := bt10Apply(data, template)
		if err == nil {
			bt10PendingPath, bt10PendingData = backup, snapshot
			if src == backup {
				bt10PendingPath = path
				l.Warn("BT10 settings recovered from backup")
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
		if err := bt10Write(bt10PendingPath, bt10PendingData); err != nil {
			l.Warn("BT10 settings synchronization failed", "err", err)
		}
		bt10PendingData = nil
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
	if err = bt10Write(path, buf); err != nil {
		return fmt.Errorf("writing BT10 settings: %w", err)
	}
	if err = bt10Write(path+".bak", buf); err != nil {
		return fmt.Errorf("writing BT10 settings backup: %w", err)
	}
	return nil
}
