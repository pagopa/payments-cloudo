package config

import (
	"encoding/json"
	"os"
	"path/filepath"
	"testing"
)

func isolate(t *testing.T) string {
	t.Helper()
	path := filepath.Join(t.TempDir(), "sub", "config.json")
	t.Setenv("CLOUDO_CONFIG", path)
	for _, k := range []string{"CLOUDO_URL", "CLOUDO_TOKEN", "CLOUDO_PROFILE"} {
		t.Setenv(k, "")
	}
	return path
}

func TestMissingFileIsEmpty(t *testing.T) {
	isolate(t)
	cfg, err := Load("")
	if err != nil || cfg.URL != "" || cfg.Token != "" || cfg.Profile != DefaultProfile {
		t.Fatalf("got %+v, err %v", cfg, err)
	}
}

func TestMultipleProfilesAndSelection(t *testing.T) {
	isolate(t)
	f, _ := LoadFile()
	f.Set("dev", "https://dev.example/", "cloudo_dev", false)
	f.Set("prod", "https://prod.example", "cloudo_prod", false)
	if err := f.Save(); err != nil {
		t.Fatal(err)
	}

	cfg, _ := Load("")
	if cfg.Profile != "dev" || cfg.URL != "https://dev.example" {
		t.Fatalf("first profile must be current: %+v", cfg)
	}
	cfg, _ = Load("prod")
	if cfg.Token != "cloudo_prod" {
		t.Fatalf("flag selection: %+v", cfg)
	}
	t.Setenv("CLOUDO_PROFILE", "prod")
	if cfg, _ = Load(""); cfg.Profile != "prod" {
		t.Fatalf("env selection: %+v", cfg)
	}
	if cfg, _ = Load("dev"); cfg.Profile != "dev" {
		t.Fatalf("flag must beat env: %+v", cfg)
	}
	if _, err := Load("nope"); err == nil {
		t.Fatal("unknown explicit profile must fail")
	}
}

func TestUseAndRemove(t *testing.T) {
	isolate(t)
	f, _ := LoadFile()
	f.Set("a", "https://a", "ta", false)
	f.Set("b", "https://b", "tb", false)
	if err := f.Use("b"); err != nil || f.Current != "b" {
		t.Fatalf("use: %v %q", err, f.Current)
	}
	if f.Use("zzz") == nil {
		t.Fatal("unknown profile must fail")
	}
	if err := f.Remove("b"); err != nil || f.Current != "a" {
		t.Fatalf("remove current must fall back: %v %q", err, f.Current)
	}
}

func TestLegacyFormatIsMigrated(t *testing.T) {
	path := isolate(t)
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(`{"url":"https://old/","token":"cloudo_old"}`), 0o600); err != nil {
		t.Fatal(err)
	}
	cfg, err := Load("")
	if err != nil || cfg.Profile != DefaultProfile || cfg.URL != "https://old" || cfg.Token != "cloudo_old" {
		t.Fatalf("legacy config not read: %+v %v", cfg, err)
	}
	f, _ := LoadFile()
	if err := f.Save(); err != nil {
		t.Fatal(err)
	}
	raw, _ := os.ReadFile(path)
	if string(raw) == "" || filepath.Base(path) == "" || containsLegacy(raw) {
		t.Fatalf("legacy keys must be gone after save: %s", raw)
	}
}

func containsLegacy(raw []byte) bool {
	var m map[string]any
	_ = json.Unmarshal(raw, &m)
	_, a := m["url"]
	_, b := m["token"]
	return a || b
}

func TestEnvOverridesSelectedProfile(t *testing.T) {
	isolate(t)
	f, _ := LoadFile()
	f.Set("dev", "https://dev", "t", false)
	_ = f.Save()
	t.Setenv("CLOUDO_TOKEN", "cloudo_env")
	t.Setenv("CLOUDO_URL", "https://env/")
	cfg, _ := Load("")
	if cfg.Token != "cloudo_env" || cfg.URL != "https://env" || cfg.Profile != "dev" {
		t.Fatalf("env override: %+v", cfg)
	}
}
