// Package update checks GitHub Releases for a newer CLI version.
package update

import (
	"context"
	"encoding/json"
	"fmt"
	"net/http"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"golang.org/x/term"
)

const (
	// ReleasesURL lists the repository releases (CLI releases are tagged cli-vX.Y.Z).
	ReleasesURL = "https://api.github.com/repos/pagopa/payments-cloudo/releases?per_page=30"
	tagPrefix   = "cli-v"
	checkEvery  = 24 * time.Hour
)

// Release is the latest published CLI release.
type Release struct {
	Version string `json:"version"`
	URL     string `json:"url"`
}

type cache struct {
	CheckedAt time.Time `json:"checked_at"`
	Release   Release   `json:"release"`
}

// Newer reports whether candidate is a higher semver than current ("v" prefix optional).
// Pre-release suffixes are ignored; "dev" builds are never considered outdated.
func Newer(current, candidate string) bool {
	c, ok1 := parse(current)
	n, ok2 := parse(candidate)
	if !ok1 || !ok2 {
		return false
	}
	for i := range c {
		if n[i] != c[i] {
			return n[i] > c[i]
		}
	}
	return false
}

func parse(v string) ([3]int, bool) {
	var out [3]int
	v = strings.TrimPrefix(strings.TrimSpace(v), "v")
	if i := strings.IndexAny(v, "-+"); i >= 0 {
		v = v[:i]
	}
	parts := strings.Split(v, ".")
	if len(parts) != 3 {
		return out, false
	}
	for i, p := range parts {
		n, err := strconv.Atoi(p)
		if err != nil {
			return out, false
		}
		out[i] = n
	}
	return out, true
}

// Latest fetches the newest non-draft, non-prerelease CLI release.
func Latest(ctx context.Context, client *http.Client, url string) (*Release, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("Accept", "application/vnd.github+json")
	req.Header.Set("User-Agent", "cloudo-cli")
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return nil, fmt.Errorf("github releases: %s", resp.Status)
	}
	var releases []struct {
		Tag        string `json:"tag_name"`
		HTMLURL    string `json:"html_url"`
		Draft      bool   `json:"draft"`
		Prerelease bool   `json:"prerelease"`
	}
	if err := json.NewDecoder(resp.Body).Decode(&releases); err != nil {
		return nil, err
	}
	var best *Release
	for _, r := range releases {
		if r.Draft || r.Prerelease || !strings.HasPrefix(r.Tag, tagPrefix) {
			continue
		}
		v := strings.TrimPrefix(r.Tag, tagPrefix)
		if best == nil || Newer(best.Version, v) {
			best = &Release{Version: v, URL: r.HTMLURL}
		}
	}
	if best == nil {
		return nil, fmt.Errorf("no CLI release found")
	}
	return best, nil
}

func cachePath() (string, error) {
	dir, err := os.UserCacheDir()
	if err != nil {
		return "", err
	}
	return filepath.Join(dir, "cloudo", "update.json"), nil
}

// Cached returns the last known release without touching the network.
func Cached() *Release {
	path, err := cachePath()
	if err != nil {
		return nil
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return nil
	}
	var c cache
	if json.Unmarshal(data, &c) != nil || c.Release.Version == "" {
		return nil
	}
	return &c.Release
}

// RefreshIfStale updates the cache when it is older than 24h. Errors are returned
// for logging but callers must never fail a command because of them.
func RefreshIfStale(ctx context.Context) error {
	path, err := cachePath()
	if err != nil {
		return err
	}
	if data, err := os.ReadFile(path); err == nil {
		var c cache
		if json.Unmarshal(data, &c) == nil && time.Since(c.CheckedAt) < checkEvery {
			return nil
		}
	}
	ctx, cancel := context.WithTimeout(ctx, 2*time.Second)
	defer cancel()
	rel, err := Latest(ctx, http.DefaultClient, ReleasesURL)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(filepath.Dir(path), 0o700); err != nil {
		return err
	}
	data, _ := json.Marshal(cache{CheckedAt: time.Now(), Release: *rel})
	return os.WriteFile(path, data, 0o600)
}

// Disabled reports whether the background check must not run.
func Disabled() bool {
	if os.Getenv("CLOUDO_NO_UPDATE_CHECK") != "" || os.Getenv("CI") != "" {
		return true
	}
	return !term.IsTerminal(int(os.Stderr.Fd()))
}
