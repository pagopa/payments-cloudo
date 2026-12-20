// Package config stores the CLI profiles: one orchestrator URL + personal API token each.
package config

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"sort"
	"strings"
)

// DefaultProfile is used when nothing else selects a profile.
const DefaultProfile = "default"

// Profile is one orchestrator endpoint with its credentials.
type Profile struct {
	URL   string `json:"url"`
	Token string `json:"token"`
}

// File is the on-disk document. The top-level URL/Token pair is the legacy
// single-profile format, still read (as profile "default") and migrated on save.
type File struct {
	Current  string             `json:"current,omitempty"`
	Profiles map[string]Profile `json:"profiles,omitempty"`

	LegacyURL   string `json:"url,omitempty"`
	LegacyToken string `json:"token,omitempty"`
}

// Config is the resolved profile used by a command.
type Config struct {
	Profile string
	URL     string
	Token   string
}

// Path returns the config file location (per-user config dir, so it works on Windows too).
func Path() (string, error) {
	if p := os.Getenv("CLOUDO_CONFIG"); p != "" {
		return p, nil
	}
	dir, err := os.UserConfigDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, "cloudo", "config.json"), nil
}

// LoadFile reads the config document; a missing file is an empty document.
func LoadFile() (*File, error) {
	path, err := Path()
	if err != nil {
		return nil, err
	}
	f := &File{}
	data, err := os.ReadFile(path)
	switch {
	case err == nil:
		if err := json.Unmarshal(data, f); err != nil {
			return nil, fmt.Errorf("invalid config %s: %w", path, err)
		}
	case !errors.Is(err, os.ErrNotExist):
		return nil, err
	}
	f.migrate()
	return f, nil
}

// migrate folds the legacy single-profile fields into Profiles["default"].
func (f *File) migrate() {
	if f.Profiles == nil {
		f.Profiles = map[string]Profile{}
	}
	if f.LegacyURL != "" || f.LegacyToken != "" {
		if _, exists := f.Profiles[DefaultProfile]; !exists {
			f.Profiles[DefaultProfile] = Profile{URL: f.LegacyURL, Token: f.LegacyToken}
		}
		f.LegacyURL, f.LegacyToken = "", ""
	}
	if f.Current == "" && len(f.Profiles) > 0 {
		f.Current = f.names()[0]
		if _, ok := f.Profiles[DefaultProfile]; ok {
			f.Current = DefaultProfile
		}
	}
}

func (f *File) names() []string {
	out := make([]string, 0, len(f.Profiles))
	for n := range f.Profiles {
		out = append(out, n)
	}
	sort.Strings(out)
	return out
}

// Names lists the profile names, sorted.
func (f *File) Names() []string { return f.names() }

// Save writes the document readable by the current user only (0600; on Windows the
// per-user config dir is already private to the account).
func (f *File) Save() error {
	path, err := Path()
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	data, err := json.MarshalIndent(f, "", "  ")
	if err != nil {
		return err
	}
	return os.WriteFile(path, data, 0o600)
}

// Set adds or replaces a profile; the first profile (or makeCurrent) becomes the current one.
func (f *File) Set(name, url, token string, makeCurrent bool) {
	f.Profiles[name] = Profile{URL: strings.TrimRight(url, "/"), Token: token}
	if makeCurrent || f.Current == "" {
		f.Current = name
	}
}

// Use switches the current profile.
func (f *File) Use(name string) error {
	if _, ok := f.Profiles[name]; !ok {
		return fmt.Errorf("unknown profile %q (known: %s)", name, f.known())
	}
	f.Current = name
	return nil
}

// Remove deletes a profile; if it was the current one another becomes current.
func (f *File) Remove(name string) error {
	if _, ok := f.Profiles[name]; !ok {
		return fmt.Errorf("unknown profile %q (known: %s)", name, f.known())
	}
	delete(f.Profiles, name)
	if f.Current == name {
		f.Current = ""
		if names := f.names(); len(names) > 0 {
			f.Current = names[0]
		}
	}
	return nil
}

func (f *File) known() string {
	if len(f.Profiles) == 0 {
		return "none, run `cloudo login`"
	}
	return strings.Join(f.names(), ", ")
}

// Load resolves the profile to use. Precedence: the `name` argument (--profile flag),
// CLOUDO_PROFILE, the file's current profile, then "default". CLOUDO_URL / CLOUDO_TOKEN
// override the URL and token of whatever profile was selected.
func Load(name string) (*Config, error) {
	f, err := LoadFile()
	if err != nil {
		return nil, err
	}
	if name == "" {
		name = os.Getenv("CLOUDO_PROFILE")
	}
	explicit := name != ""
	if name == "" {
		name = f.Current
	}
	if name == "" {
		name = DefaultProfile
	}
	p, ok := f.Profiles[name]
	if !ok && explicit {
		return nil, fmt.Errorf("unknown profile %q (known: %s)", name, f.known())
	}
	cfg := &Config{Profile: name, URL: p.URL, Token: p.Token}
	if v := os.Getenv("CLOUDO_URL"); v != "" {
		cfg.URL = v
	}
	if v := os.Getenv("CLOUDO_TOKEN"); v != "" {
		cfg.Token = v
	}
	cfg.URL = strings.TrimRight(cfg.URL, "/")
	return cfg, nil
}
