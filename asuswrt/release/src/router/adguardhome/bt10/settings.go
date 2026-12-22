// BT10 integration for AdGuard Home v1.0.3.  GPL-3.0.
// The firmware owns the login, listener addresses, DHCP and proxy tunnels.
// Only settings edited through the dashboard should outlive this process.
package home

import (
	"bytes"
	"errors"
	"fmt"
	"os"
	"path/filepath"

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

func bt10Select(doc map[string]any, saving bool) (map[string]any, error) {
	out := make(map[string]any)
	for _, key := range []string{"language", "theme", "dns", "filtering", "filters",
		"whitelist_filters", "user_rules", "querylog", "statistics", "clients"} {
		if v, ok := doc[key]; ok {
			out[key] = v
		}
	}
	dns, ok := out["dns"].(map[string]any)
	if !ok {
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
					bt10SavedDirect[k] = val
				}
			}
			delete(dns, k)
			if saving {
				if val, ok := bt10SavedDirect[k]; ok {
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

// Called after decoding the fresh rc template, before AGH validates it.
func bt10Load() error {
	if bt10Dir == "" {
		return nil
	}
	path, err := bt10Path()
	if err != nil {
		if errors.Is(err, os.ErrNotExist) {
			return nil
		}
		return err
	}
	data, err := os.ReadFile(path)
	if errors.Is(err, os.ErrNotExist) {
		return nil
	}
	if err != nil {
		return err
	}
	var doc map[string]any
	if err = yaml.Unmarshal(data, &doc); err != nil {
		return err
	}
	p, err := bt10Select(doc, false)
	if err != nil {
		return err
	}
	buf, err := yaml.Marshal(p)
	if err != nil {
		return err
	}
	if err = yaml.Unmarshal(buf, config); err != nil {
		return err
	}
	for _, client := range config.Clients.Persistent {
		if client != nil {
			client.Upstreams = nil
		}
	}
	return nil
}

// Invoked under the upstream config mutex. No write for unchanged data.
// The session DB, statistics, query logs and downloaded lists stay in RAM.
func bt10Save(data []byte) error {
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
	p, err := bt10Select(doc, true)
	if err != nil {
		return err
	}
	buf, err := yaml.Marshal(p)
	if err != nil {
		return err
	}
	old, err := os.ReadFile(path)
	if err == nil && bytes.Equal(old, buf) {
		return nil
	}
	if err != nil && !errors.Is(err, os.ErrNotExist) {
		return err
	}
	if err = maybe.WriteFile(path, buf, 0600); err != nil {
		return fmt.Errorf("writing BT10 settings: %w", err)
	}
	return nil
}
