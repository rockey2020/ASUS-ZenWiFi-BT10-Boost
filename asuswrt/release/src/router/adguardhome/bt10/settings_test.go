package home

import (
	"bytes"
	"context"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"time"

	"github.com/AdguardTeam/AdGuardHome/internal/aghtls"
	"github.com/AdguardTeam/AdGuardHome/internal/configmgr"
	"github.com/AdguardTeam/AdGuardHome/internal/dnsforward"
	"github.com/AdguardTeam/AdGuardHome/internal/filtering"
	"github.com/AdguardTeam/dnsproxy/proxy"
	"github.com/AdguardTeam/golibs/timeutil"
	yaml "go.yaml.in/yaml/v4"
)

func bt10TestTemplate(t *testing.T, proxyMode bool) *configuration {
	t.Helper()
	var ups, boot []string
	ecsEnabled := !proxyMode
	mode := "parallel"
	if proxyMode {
		mode = "load_balance"
		ups = []string{
			"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTEAEmRucy5jbG91ZGZsYXJlLmNvbQovZG5zLXF1ZXJ5",
			"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTIACmRucy5nb29nbGUKL2Rucy1xdWVyeQ",
			"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTMAD2RvaC5vcGVuZG5zLmNvbQovZG5zLXF1ZXJ5",
		}
		boot = []string{"127.0.0.1:17900"}
	} else {
		ups = []string{
			"192.168.8.1",
			"https://dns.cloudflare.com/dns-query",
			"https://dns.google/dns-query",
			"https://doh.opendns.com/dns-query",
		}
		boot = []string{"1.1.1.1", "8.8.8.8"}
	}
	return &configuration{
		Language: "en",
		Theme:    "auto",
		DNS: configmgr.DNSConfig{
			UpstreamDNS:            ups,
			BootstrapDNS:           boot,
			FallbackDNS:            []string{},
			UpstreamMode:           proxy.UpstreamMode(mode),
			CacheOptimistic:        true,
			CacheEnabled:           true,
			CacheSize:              16777216,
			CacheMinTTL:            0,
			CacheMaxTTL:            86400,
			UpstreamTimeout:        timeutil.Duration(4 * time.Second),
			Ratelimit:              0,
			RatelimitSubnetLenIPv4: 24,
			RatelimitSubnetLenIPv6: 56,
			EDNSClientSubnet: &configmgr.EDNSClientSubnet{
				Enabled: ecsEnabled,
			},
			PendingRequests: &configmgr.PendingRequests{
				Enabled: true,
			},
		},
		Filtering: &filtering.Config{
			BlockingMode: filtering.BlockingModeDefault,
			BlockedServices: &filtering.BlockedServices{
				IDs: []string{},
			},
		},
		Clients: &configmgr.ClientsConfig{
			Sources: &configmgr.ClientSourcesConfig{},
		},
		Filters:          []filtering.FilterYAML{},
		WhitelistFilters: []filtering.FilterYAML{},
		UserRules:        []string{},
		QueryLog:         configmgr.QueryLogConfig{Enabled: true, Interval: timeutil.Duration(24 * time.Hour)},
		Stats:            configmgr.StatsConfig{Enabled: true},
	}
}

func bt10LegacySettingsYAML(t *testing.T, customUpstream bool) []byte {
	t.Helper()
	ups := bt10LegacyFactoryUpstreams
	if customUpstream {
		ups = []string{"https://custom.example.org/dns-query"}
	}
	doc := map[string]any{
		"language": "en",
		"theme":    "auto",
		"dns": map[string]any{
			"upstream_dns":     ups,
			"bootstrap_dns":    []string{"1.1.1.1", "8.8.8.8"},
			"fallback_dns":     []string{},
			"upstream_mode":    "load_balance",
			"cache_optimistic": false,
			"cache_enabled":    true,
			"cache_size":       4194304,
			"cache_ttl_min":    0,
			"cache_ttl_max":    0,
			"ratelimit":                 0,
			"ratelimit_subnet_len_ipv4": 24,
			"ratelimit_subnet_len_ipv6": 56,
			"edns_client_subnet": map[string]any{
				"enabled":    false,
				"use_custom": false,
			},
		},
		"filtering": map[string]any{
			"blocking_mode":    "default",
			"blocked_services": map[string]any{"ids": []string{}},
		},
		"filters":           []any{},
		"whitelist_filters": []any{},
		"user_rules":        []string{"||legacy-rule.example^"},
		"querylog":          map[string]any{"enabled": true},
		"statistics":        map[string]any{"enabled": true},
		"clients":           map[string]any{"persistent": []any{}},
	}
	b, err := yaml.Marshal(doc)
	if err != nil {
		t.Fatalf("marshal legacy yaml: %v", err)
	}
	return b
}

func bt10ResetGlobals(t *testing.T, dir string, proxy bool, cfg *configuration) {
	t.Helper()
	origDir := bt10Dir
	origProxy := bt10Proxy
	origSavedDirect := bt10SavedDirect
	origTemplateUpstreams := bt10TemplateUpstreams
	origPendingPaths := bt10PendingPaths
	origPendingData := bt10PendingData
	origReadOnly := bt10ReadOnly
	origConfig := config
	t.Cleanup(func() {
		bt10Dir = origDir
		bt10Proxy = origProxy
		bt10SavedDirect = origSavedDirect
		bt10TemplateUpstreams = origTemplateUpstreams
		bt10PendingPaths = origPendingPaths
		bt10PendingData = origPendingData
		bt10ReadOnly = origReadOnly
		config = origConfig
	})
	bt10Dir = dir
	bt10Proxy = proxy
	bt10SavedDirect = make(map[string]any)
	bt10TemplateUpstreams = nil
	bt10PendingPaths = nil
	bt10PendingData = nil
	bt10ReadOnly = false
	config = cfg
}

func TestBT10OneTimeDNSMigrationAndUserOverride(t *testing.T) {
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	primary := filepath.Join(dir, "settings.yaml")
	backup := primary + ".bak"
	if err := os.WriteFile(primary, bt10LegacySettingsYAML(t, false), 0600); err != nil {
		t.Fatal(err)
	}

	logger := slog.New(slog.NewTextHandler(os.Stderr, nil))
	bt10ResetGlobals(t, dir, false, bt10TestTemplate(t, false))
	if err := bt10Load(logger); err != nil {
		t.Fatalf("bt10Load legacy failed: %v", err)
	}
	// Legacy defaults migrated -> 2026.20 template values apply, user rules preserved.
	if config.DNS.UpstreamMode != "parallel" {
		t.Fatalf("expected upstream_mode=parallel after migration, got %q", config.DNS.UpstreamMode)
	}
	if !config.DNS.CacheOptimistic {
		t.Fatalf("expected cache_optimistic=true after migration")
	}
	if !config.DNS.EDNSClientSubnet.Enabled {
		t.Fatalf("expected edns_client_subnet.enabled=true in direct mode after migration")
	}
	if len(config.DNS.UpstreamDNS) != 4 || config.DNS.UpstreamDNS[0] != "192.168.8.1" {
		t.Fatalf("expected dynamic WAN ISP DNS + 3 DoH after legacy upstream migration, got %v", config.DNS.UpstreamDNS)
	}
	if len(config.UserRules) != 1 || config.UserRules[0] != "||legacy-rule.example^" {
		t.Fatalf("expected legacy user_rules preserved, got %v", config.UserRules)
	}

	// Promote migrated snapshot to BOTH primary and .bak.
	bt10Started(logger)
	pBytes, err := os.ReadFile(primary)
	if err != nil {
		t.Fatal(err)
	}
	bBytes, err := os.ReadFile(backup)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(pBytes, bBytes) {
		t.Fatalf("primary and backup differ after migration promotion")
	}
	if !bytes.Contains(pBytes, []byte("bt10_dns_ver: 202625")) {
		t.Fatalf("migrated settings missing bt10_dns_ver: 202625:\n%s", string(pBytes))
	}
	if config.DNS.CacheSize != 16777216 || config.DNS.CacheMinTTL != 0 || config.DNS.CacheMaxTTL != 86400 {
		t.Fatalf("expected 202625 cache defaults, got size=%d min=%d max=%d",
			config.DNS.CacheSize, config.DNS.CacheMinTTL, config.DNS.CacheMaxTTL)
	}

	// Now user explicitly edits DNS in dashboard to disable optimistic cache, ECS, and use load_balance.
	config.DNS.CacheOptimistic = false
	config.DNS.UpstreamMode = "load_balance"
	config.DNS.EDNSClientSubnet.Enabled = false
	config.DNS.UpstreamDNS = []string{"https://user-chosen.example/dns-query"}
	rawSave, err := yaml.Marshal(config)
	if err != nil {
		t.Fatal(err)
	}
	if err := bt10Save(rawSave); err != nil {
		t.Fatalf("bt10Save user override failed: %v", err)
	}

	// Next boot: bt10_dns_ver == 202620 -> migration MUST NOT overwrite user's manual edits!
	bt10ResetGlobals(t, dir, false, bt10TestTemplate(t, false))
	if err := bt10Load(logger); err != nil {
		t.Fatalf("bt10Load post-override failed: %v", err)
	}
	if config.DNS.CacheOptimistic {
		t.Fatalf("user cache_optimistic=false was overwritten after migration")
	}
	if config.DNS.UpstreamMode != "load_balance" {
		t.Fatalf("user upstream_mode=load_balance was overwritten, got %q", config.DNS.UpstreamMode)
	}
	if config.DNS.EDNSClientSubnet.Enabled {
		t.Fatalf("user edns_client_subnet.enabled=false was overwritten")
	}
	if len(config.DNS.UpstreamDNS) != 1 || config.DNS.UpstreamDNS[0] != "https://user-chosen.example/dns-query" {
		t.Fatalf("user upstream_dns was overwritten, got %v", config.DNS.UpstreamDNS)
	}
}

func TestBT10LegacyCustomUpstreamsPreserved(t *testing.T) {
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	primary := filepath.Join(dir, "settings.yaml")
	if err := os.WriteFile(primary, bt10LegacySettingsYAML(t, true), 0600); err != nil {
		t.Fatal(err)
	}
	logger := slog.New(slog.NewTextHandler(os.Stderr, nil))
	bt10ResetGlobals(t, dir, false, bt10TestTemplate(t, false))
	if err := bt10Load(logger); err != nil {
		t.Fatalf("bt10Load custom legacy failed: %v", err)
	}
	if len(config.DNS.UpstreamDNS) != 1 || config.DNS.UpstreamDNS[0] != "https://custom.example.org/dns-query" {
		t.Fatalf("custom legacy upstream_dns was clobbered: %v", config.DNS.UpstreamDNS)
	}
	if config.DNS.UpstreamMode != "parallel" || !config.DNS.CacheOptimistic || !config.DNS.EDNSClientSubnet.Enabled {
		t.Fatalf("expected other legacy stale defaults migrated even with custom upstreams")
	}
}

func TestBT10ProxyModeECSIsolationAndDirectRetention(t *testing.T) {
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	logger := slog.New(slog.NewTextHandler(os.Stderr, nil))

	// Save direct-mode settings with ECS enabled and custom upstream.
	bt10ResetGlobals(t, dir, false, bt10TestTemplate(t, false))
	config.DNS.EDNSClientSubnet.Enabled = true
	config.DNS.UpstreamDNS = []string{"https://direct-only.example/dns-query"}
	rawDirect, err := yaml.Marshal(config)
	if err != nil {
		t.Fatal(err)
	}
	if err := bt10Save(rawDirect); err != nil {
		t.Fatalf("bt10Save direct failed: %v", err)
	}

	// Boot in proxy mode: ECS MUST stay false (no client subnet leak to proxy DoH!).
	bt10ResetGlobals(t, dir, true, bt10TestTemplate(t, true))
	if err := bt10Load(logger); err != nil {
		t.Fatalf("bt10Load proxy failed: %v", err)
	}
	if config.DNS.EDNSClientSubnet.Enabled {
		t.Fatalf("SECURITY FAILURE: direct-mode ECS leaked into proxy mode!")
	}
	if len(config.DNS.UpstreamDNS) != 3 || config.DNS.UpstreamDNS[0][:7] != "sdns://" {
		t.Fatalf("proxy mode lost sdns:// upstreams: %v", config.DNS.UpstreamDNS)
	}

	// Edit a filter rule in proxy mode and save -> direct ECS=true & direct upstream preserved on disk!
	config.UserRules = []string{"||proxy-edit.example^"}
	rawProxy, err := yaml.Marshal(config)
	if err != nil {
		t.Fatal(err)
	}
	if err := bt10Save(rawProxy); err != nil {
		t.Fatalf("bt10Save proxy failed: %v", err)
	}
	savedBytes, err := os.ReadFile(filepath.Join(dir, "settings.yaml"))
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Contains(savedBytes, []byte("sdns://")) {
		t.Fatalf("proxy stamps leaked into flash settings.yaml")
	}

	// Switch back to direct mode -> ECS=true, custom upstream, AND filter edit all preserved!
	bt10ResetGlobals(t, dir, false, bt10TestTemplate(t, false))
	if err := bt10Load(logger); err != nil {
		t.Fatalf("bt10Load direct restore failed: %v", err)
	}
	if !config.DNS.EDNSClientSubnet.Enabled {
		t.Fatalf("direct-mode ECS was clobbered by proxy save")
	}
	if len(config.DNS.UpstreamDNS) != 1 || config.DNS.UpstreamDNS[0] != "https://direct-only.example/dns-query" {
		t.Fatalf("direct-mode upstream_dns was lost after proxy save: %v", config.DNS.UpstreamDNS)
	}
	if len(config.UserRules) != 1 || config.UserRules[0] != "||proxy-edit.example^" {
		t.Fatalf("proxy-mode filter edit lost: %v", config.UserRules)
	}
}

func TestBT10UnchangedFilterSaveDoesNotFreezeDynamicWANDNS(t *testing.T) {
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	logger := slog.New(slog.NewTextHandler(os.Stderr, nil))

	// Boot 1 with ISP DNS 192.168.8.1; user adds a filter rule without touching upstream_dns.
	bt10ResetGlobals(t, dir, false, bt10TestTemplate(t, false))
	if err := bt10Load(logger); err != nil {
		t.Fatal(err)
	}
	config.UserRules = []string{"||ad.example^"}
	raw, err := yaml.Marshal(config)
	if err != nil {
		t.Fatal(err)
	}
	if err := bt10Save(raw); err != nil {
		t.Fatal(err)
	}

	// Boot 2 with a NEW ISP DNS 100.64.20.1 from rc template: AGH must adopt the new ISP DNS!
	tpl2 := bt10TestTemplate(t, false)
	tpl2.DNS.UpstreamDNS[0] = "100.64.20.1"
	bt10ResetGlobals(t, dir, false, tpl2)
	if err := bt10Load(logger); err != nil {
		t.Fatal(err)
	}
	if len(config.DNS.UpstreamDNS) != 4 || config.DNS.UpstreamDNS[0] != "100.64.20.1" {
		t.Fatalf("expected new dynamic ISP DNS 100.64.20.1, got %v", config.DNS.UpstreamDNS)
	}
	if len(config.UserRules) != 1 || config.UserRules[0] != "||ad.example^" {
		t.Fatalf("expected filter rule preserved, got %v", config.UserRules)
	}
}

type bt10TestRegistrar map[string]http.HandlerFunc

func (r bt10TestRegistrar) Register(method, path string, h http.HandlerFunc) {
	r[method+" "+path] = h
}

func TestBT10ProxyModeRejectsECSConfigAPI(t *testing.T) {
	storeGlobals(t)
	t.Setenv("BT10_AGH_PROXY", "1")

	reg := make(bt10TestRegistrar)
	srv, err := dnsforward.NewServer(dnsforward.DNSCreateParams{
		Logger:     testLogger,
		TLSManager: aghtls.EmptyManager{},
	})
	if err != nil {
		t.Fatalf("dnsforward.NewServer: %v", err)
	}
	err = srv.Prepare(context.Background(), &dnsforward.ServerConfig{
		TLSConf:          &dnsforward.TLSConfig{},
		HTTPReg:          reg,
		UpstreamMode:     proxy.UpstreamModeLoadBalance,
		UpstreamDNS:      []string{"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTEAEmRucy5jbG91ZGZsYXJlLmNvbQovZG5zLXF1ZXJ5"},
		BootstrapDNS:     []string{"127.0.0.1:17900"},
		EDNSClientSubnet: &dnsforward.EDNSClientSubnet{Enabled: false, UseCustom: false},
		ClientsContainer: dnsforward.EmptyClientsContainer{},
		ServePlainDNS:    true,
		CacheMinTTL:      60,
		CacheMaxTTL:      86400,
	})
	if err != nil {
		t.Fatalf("srv.Prepare: %v", err)
	}
	h, ok := reg[http.MethodPost+" /control/dns_config"]
	if !ok {
		t.Fatalf("POST /control/dns_config handler was not registered")
	}

	for _, tc := range []struct {
		name string
		body string
	}{
		{"edns_cs_enabled", `{"edns_cs_enabled":true}`},
		{"edns_cs_use_custom", `{"edns_cs_use_custom":true,"edns_cs_custom_ip":"203.0.113.1"}`},
		{"both_ecs_flags", `{"edns_cs_enabled":true,"edns_cs_use_custom":true}`},
		{"upstream_mode_parallel", `{"upstream_mode":"parallel"}`},
		{"upstream_mode_fastest_addr", `{"upstream_mode":"fastest_addr"}`},
		{"ttl_max_zero", `{"cache_ttl_max":0}`},
		{"ttl_max_over_86400", `{"cache_ttl_max":86401}`},
		{"ttl_min_over_86400", `{"cache_ttl_min":90000}`},
		{"ttl_max_lt_cur_min_60_30", `{"cache_ttl_max":30}`},
		{"ttl_min_gt_new_max", `{"cache_ttl_min":120,"cache_ttl_max":60}`},
	} {
		t.Run(tc.name, func(t *testing.T) {
			req := httptest.NewRequest(http.MethodPost, "/control/dns_config", strings.NewReader(tc.body))
			rec := httptest.NewRecorder()
			h(rec, req)
			if rec.Code != http.StatusConflict {
				t.Fatalf("expected 409 Conflict for %s in proxy mode, got %d (%s)",
					tc.name, rec.Code, rec.Body.String())
			}
		})
	}

	// Also verify raising cache_ttl_min above a lower current cache_ttl_max (3600) is rejected with 409.
	t.Run("ttl_min_gt_cur_max_3600", func(t *testing.T) {
		err := srv.Prepare(context.Background(), &dnsforward.ServerConfig{
			TLSConf:          &dnsforward.TLSConfig{},
			HTTPReg:          reg,
			UpstreamMode:     proxy.UpstreamModeLoadBalance,
			UpstreamDNS:      []string{"sdns://AgAAAAAAAAAACjEyNy4wLjAuMTEAEmRucy5jbG91ZGZsYXJlLmNvbQovZG5zLXF1ZXJ5"},
			BootstrapDNS:     []string{"127.0.0.1:17900"},
			EDNSClientSubnet: &dnsforward.EDNSClientSubnet{Enabled: false, UseCustom: false},
			ClientsContainer: dnsforward.EmptyClientsContainer{},
			ServePlainDNS:    true,
			CacheMinTTL:      60,
			CacheMaxTTL:      3600,
		})
		if err != nil {
			t.Fatalf("srv.Prepare(3600): %v", err)
		}
		req := httptest.NewRequest(http.MethodPost, "/control/dns_config", strings.NewReader(`{"cache_ttl_min":7200}`))
		rec := httptest.NewRecorder()
		h(rec, req)
		if rec.Code != http.StatusConflict {
			t.Fatalf("expected 409 Conflict for ttl_min_gt_cur_max_3600, got %d (%s)", rec.Code, rec.Body.String())
		}
	})

	// Also verify default 60..86400 persisted settings.yaml stays intact (zero .bad)
	// after rejecting POST {"cache_ttl_max": 30} and {"upstream_mode": "parallel"}.
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	primary := filepath.Join(dir, "settings.yaml")
	logger := slog.New(slog.NewTextHandler(os.Stderr, nil))
	bt10ResetGlobals(t, dir, true, bt10TestTemplate(t, true))
	rawSave, err := yaml.Marshal(config)
	if err != nil {
		t.Fatal(err)
	}
	if err := bt10Save(rawSave); err != nil {
		t.Fatalf("bt10Save initial proxy settings: %v", err)
	}
	beforeBytes, err := os.ReadFile(primary)
	if err != nil {
		t.Fatal(err)
	}
	for _, body := range []string{`{"cache_ttl_max":30}`, `{"upstream_mode":"parallel"}`} {
		req := httptest.NewRequest(http.MethodPost, "/control/dns_config", strings.NewReader(body))
		rec := httptest.NewRecorder()
		h(rec, req)
		if rec.Code != http.StatusConflict {
			t.Fatalf("expected 409 for %s, got %d (%s)", body, rec.Code, rec.Body.String())
		}
	}
	// Reload from disk to prove settings.yaml is valid and never quarantined as .bad.
	bt10ResetGlobals(t, dir, true, bt10TestTemplate(t, true))
	if err := bt10Load(logger); err != nil {
		t.Fatalf("bt10Load after rejected API calls failed: %v", err)
	}
	bt10Started(logger)
	if _, err := os.Stat(primary + ".bad"); err == nil {
		t.Fatalf("settings.yaml unexpectedly quarantined as .bad")
	}
	afterBytes, err := os.ReadFile(primary)
	if err != nil {
		t.Fatal(err)
	}
	if !bytes.Equal(beforeBytes, afterBytes) {
		t.Fatalf("settings.yaml mutated after rejected 409 requests")
	}
	if config.DNS.CacheMinTTL != 0 || config.DNS.CacheMaxTTL != 86400 {
		t.Fatalf("expected TTL 0..86400 preserved, got %d..%d", config.DNS.CacheMinTTL, config.DNS.CacheMaxTTL)
	}
}

func TestBT10Migration202620To202625AndManualTTLMax30(t *testing.T) {
	logger := slog.New(slog.NewTextHandler(os.Stderr, nil))

	// Case 1: 202620 snapshot with manual cache_optimistic=false, upstream_mode=load_balance,
	// and legacy 4MiB / 10s / 0..0 / 7d defaults -> migrates ONLY 202625 defaults, NEVER
	// re-runs 202620 migration; survives proxy mode AND reboot #2 without .bad!
	for _, proxyMode := range []bool{false, true} {
		dir := t.TempDir()
		if err := os.Chmod(dir, 0700); err != nil {
			t.Fatal(err)
		}
		primary := filepath.Join(dir, "settings.yaml")
		doc := map[string]any{
			"bt10_dns_ver": 202620,
			"language":     "en",
			"theme":        "auto",
			"dns": map[string]any{
				"upstream_dns":              []string{"https://custom.example/dns-query"},
				"bootstrap_dns":             []string{"1.1.1.1"},
				"fallback_dns":              []string{},
				"upstream_mode":             "parallel",
				"cache_optimistic":          false, // manual 202620 override -> MUST be preserved!
				"cache_enabled":             true,
				"cache_size":                4194304,
				"cache_ttl_min":             0,
				"cache_ttl_max":             0,
				"upstream_timeout":          "10s",
				"ratelimit":                 0,
				"ratelimit_subnet_len_ipv4": 24,
				"ratelimit_subnet_len_ipv6": 56,
				"edns_client_subnet":        map[string]any{"enabled": false, "use_custom": false},
			},
			"filtering":         map[string]any{"blocking_mode": "default", "blocked_services": map[string]any{"ids": []string{}}},
			"filters":           []any{},
			"whitelist_filters": []any{},
			"user_rules":        []string{"||keep.example^"},
			"querylog":          map[string]any{"enabled": true, "interval": "7d"},
			"statistics":        map[string]any{"enabled": true},
			"clients":           map[string]any{"persistent": []any{}},
		}
		raw, err := yaml.Marshal(doc)
		if err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(primary, raw, 0600); err != nil {
			t.Fatal(err)
		}

		bt10ResetGlobals(t, dir, proxyMode, bt10TestTemplate(t, proxyMode))
		if err := bt10Load(logger); err != nil {
			t.Fatalf("proxy=%v bt10Load failed: %v", proxyMode, err)
		}
		if config.DNS.CacheOptimistic {
			t.Fatalf("proxy=%v: 202620 migration re-ran and clobbered manual cache_optimistic=false", proxyMode)
		}
		if config.DNS.CacheSize != 16777216 || config.DNS.CacheMinTTL != 0 || config.DNS.CacheMaxTTL != 86400 {
			t.Fatalf("proxy=%v: 202625 cache migration failed: size=%d min=%d max=%d",
				proxyMode, config.DNS.CacheSize, config.DNS.CacheMinTTL, config.DNS.CacheMaxTTL)
		}
		if time.Duration(config.DNS.UpstreamTimeout) != 4*time.Second {
			t.Fatalf("proxy=%v: expected upstream_timeout=4s, got %v", proxyMode, config.DNS.UpstreamTimeout)
		}
		if time.Duration(config.QueryLog.Interval) != 24*time.Hour {
			t.Fatalf("proxy=%v: expected querylog.interval=24h, got %v", proxyMode, config.QueryLog.Interval)
		}
		if proxyMode && config.DNS.UpstreamMode != "load_balance" {
			t.Fatalf("proxy mode must stay load_balance despite saved direct parallel, got %q", config.DNS.UpstreamMode)
		}
		bt10Started(logger)
		if _, err := os.Stat(primary + ".bad"); err == nil {
			t.Fatalf("proxy=%v: settings.yaml was quarantined as .bad!", proxyMode)
		}

		// Reboot #2: reload persisted 202625 snapshot -> MUST succeed with zero .bad!
		bt10ResetGlobals(t, dir, proxyMode, bt10TestTemplate(t, proxyMode))
		if err := bt10Load(logger); err != nil {
			t.Fatalf("proxy=%v reboot#2 bt10Load failed: %v", proxyMode, err)
		}
		if _, err := os.Stat(primary + ".bad"); err == nil {
			t.Fatalf("proxy=%v reboot#2: settings.yaml was quarantined as .bad!", proxyMode)
		}
		if config.DNS.CacheMinTTL != 0 || config.DNS.CacheMaxTTL != 86400 {
			t.Fatalf("proxy=%v reboot#2: lost TTL bounds: %d..%d", proxyMode, config.DNS.CacheMinTTL, config.DNS.CacheMaxTTL)
		}
	}

	// Case 2: User manually set cache_ttl_min=0, cache_ttl_max=30 -> MUST NOT migrate min to 60 (60 > 30 -> .bad!)
	dir := t.TempDir()
	if err := os.Chmod(dir, 0700); err != nil {
		t.Fatal(err)
	}
	primary := filepath.Join(dir, "settings.yaml")
	doc := map[string]any{
		"bt10_dns_ver": 202620,
		"language":     "en",
		"theme":        "auto",
		"dns": map[string]any{
			"upstream_dns":              []string{"https://custom.example/dns-query"},
			"bootstrap_dns":             []string{"1.1.1.1"},
			"fallback_dns":              []string{},
			"upstream_mode":             "parallel",
			"cache_optimistic":          true,
			"cache_enabled":             true,
			"cache_size":                8388608, // custom -> preserve
			"cache_ttl_min":             0,
			"cache_ttl_max":             30, // manual low cap -> MUST prevent 60 > 30!
			"upstream_timeout":          "6s", // custom -> preserve
			"ratelimit":                 0,
			"ratelimit_subnet_len_ipv4": 24,
			"ratelimit_subnet_len_ipv6": 56,
			"edns_client_subnet":        map[string]any{"enabled": true, "use_custom": false},
			"ipset_file":                "/var/run/bt10-singbox/ipset.conf",
		},
		"filtering":         map[string]any{"blocking_mode": "default", "blocked_services": map[string]any{"ids": []string{}}},
		"filters":           []any{},
		"whitelist_filters": []any{},
		"user_rules":        []string{"||ttl30.example^"},
		"querylog":          map[string]any{"enabled": true, "interval": "48h"}, // custom -> preserve
		"statistics":        map[string]any{"enabled": true},
		"clients":           map[string]any{"persistent": []any{}},
	}
	raw, err := yaml.Marshal(doc)
	if err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(primary, raw, 0600); err != nil {
		t.Fatal(err)
	}
	bt10ResetGlobals(t, dir, false, bt10TestTemplate(t, false))
	if err := bt10Load(logger); err != nil {
		t.Fatalf("manual cache_ttl_max=30 failed bt10Load: %v", err)
	}
	bt10Started(logger)
	if _, err := os.Stat(primary + ".bad"); err == nil {
		t.Fatalf("manual cache_ttl_max=30 was quarantined as .bad!")
	}
	if config.DNS.CacheMinTTL != 0 || config.DNS.CacheMaxTTL != 30 {
		t.Fatalf("manual TTL bounds clobbered: got %d..%d", config.DNS.CacheMinTTL, config.DNS.CacheMaxTTL)
	}
	if config.DNS.CacheSize != 8388608 || time.Duration(config.DNS.UpstreamTimeout) != 6*time.Second ||
		time.Duration(config.QueryLog.Interval) != 48*time.Hour {
		t.Fatalf("custom non-default values were clobbered")
	}
	saved, err := os.ReadFile(primary)
	if err != nil {
		t.Fatal(err)
	}
	if bytes.Contains(saved, []byte("ipset_file")) {
		t.Fatalf("ipset_file leaked into JFFS settings.yaml:\n%s", string(saved))
	}
}

func TestBT10ProxyModeCacheTTLClampAndAPI(t *testing.T) {
	logger := slog.New(slog.NewTextHandler(os.Stderr, nil))

	// 1. Startup clamp in proxy mode: cache_ttl_max == 0, > 86400, and min > 86400 all clamp cleanly
	//    without quarantining settings.yaml as .bad; valid custom cap (e.g. 30) is preserved.
	for _, tc := range []struct {
		name               string
		inMin, inMax       uint32
		wantMin, wantMax   uint32
	}{
		{"zero_max_unlimited", 60, 0, 60, 86400},
		{"over_86400_max", 300, 172800, 300, 86400},
		{"both_over_86400", 100000, 172800, 86400, 86400},
		{"high_min_zero_max", 100000, 0, 86400, 86400},
		{"valid_low_cap_preserved", 0, 30, 0, 30},
	} {
		t.Run(tc.name, func(t *testing.T) {
			dir := t.TempDir()
			if err := os.Chmod(dir, 0700); err != nil {
				t.Fatal(err)
			}
			primary := filepath.Join(dir, "settings.yaml")
			doc := map[string]any{
				"bt10_dns_ver": 202625,
				"language":     "en",
				"theme":        "auto",
				"dns": map[string]any{
					"upstream_dns":              []string{"https://custom.example/dns-query"},
					"bootstrap_dns":             []string{"1.1.1.1"},
					"fallback_dns":              []string{},
					"upstream_mode":             "parallel",
					"cache_optimistic":          true,
					"cache_enabled":             true,
					"cache_size":                16777216,
					"cache_ttl_min":             tc.inMin,
					"cache_ttl_max":             tc.inMax,
					"upstream_timeout":          "4s",
					"ratelimit":                 0,
					"ratelimit_subnet_len_ipv4": 24,
					"ratelimit_subnet_len_ipv6": 56,
					"edns_client_subnet":        map[string]any{"enabled": true, "use_custom": false},
				},
				"filtering":         map[string]any{"blocking_mode": "default", "blocked_services": map[string]any{"ids": []string{}}},
				"filters":           []any{},
				"whitelist_filters": []any{},
				"user_rules":        []string{},
				"querylog":          map[string]any{"enabled": true, "interval": "24h"},
				"statistics":        map[string]any{"enabled": true},
				"clients":           map[string]any{"persistent": []any{}},
			}
			raw, err := yaml.Marshal(doc)
			if err != nil {
				t.Fatal(err)
			}
			if err := os.WriteFile(primary, raw, 0600); err != nil {
				t.Fatal(err)
			}
			bt10ResetGlobals(t, dir, true, bt10TestTemplate(t, true))
			if err := bt10Load(logger); err != nil {
				t.Fatalf("bt10Load failed: %v", err)
			}
			bt10Started(logger)
			if _, err := os.Stat(primary + ".bad"); err == nil {
				t.Fatalf("settings.yaml unexpectedly quarantined as .bad")
			}
			if config.DNS.CacheMinTTL != tc.wantMin || config.DNS.CacheMaxTTL != tc.wantMax {
				t.Fatalf("expected TTL %d..%d, got %d..%d",
					tc.wantMin, tc.wantMax, config.DNS.CacheMinTTL, config.DNS.CacheMaxTTL)
			}
		})
	}
}
