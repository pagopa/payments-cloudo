package cmd

import (
	"bufio"
	"context"
	"fmt"
	"net/http"
	"os/exec"
	"strings"
	"time"

	"github.com/pagopa/payments-cloudo/src/cli/internal/config"
	"github.com/pagopa/payments-cloudo/src/cli/internal/ui"
	"github.com/pagopa/payments-cloudo/src/cli/internal/update"
	"github.com/spf13/cobra"
)

func newVersionCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "version",
		Short: "Print the CLI version",
		Run:   func(cmd *cobra.Command, _ []string) { fmt.Fprintln(cmd.OutOrStdout(), Version) },
	}
}

func newLoginCmd() *cobra.Command {
	var url, token string
	var useIt bool
	c := &cobra.Command{
		Use:   "login",
		Short: "Store the orchestrator URL and your personal API token",
		Long: `Generate a personal API token (cloudo_...) from the Profile page in the ClouDO UI.
Use --profile to keep several endpoints (dev, prod...): cloudo login --profile prod --url ... --token ...`,
		RunE: func(cmd *cobra.Command, _ []string) error {
			in := bufio.NewReader(cmd.InOrStdin())
			ask := func(label string, v *string) error {
				if *v != "" {
					return nil
				}
				fmt.Fprintf(cmd.ErrOrStderr(), "%s: ", label)
				line, err := in.ReadString('\n')
				if err != nil && line == "" {
					return err
				}
				*v = strings.TrimSpace(line)
				return nil
			}
			if err := ask("Orchestrator URL", &url); err != nil {
				return err
			}
			if err := ask("API token", &token); err != nil {
				return err
			}
			if url == "" || token == "" {
				return fmt.Errorf("both URL and token are required")
			}
			name := selectedProfile
			if name == "" {
				name = config.DefaultProfile
			}
			f, err := config.LoadFile()
			if err != nil {
				return err
			}
			f.Set(name, url, token, useIt)
			if err := f.Save(); err != nil {
				return err
			}
			path, _ := config.Path()
			u := ui.New(cmd.OutOrStdout())
			u.Blank()
			u.OK("Logged in to %s as profile %q", strings.TrimRight(url, "/"), name)
			u.KV("saved in", path)
			if f.Current != name {
				u.Hint("current profile is still %q: `cloudo profile use %s` to switch", f.Current, name)
			}
			u.Hint("next: `cloudo doctor` to verify the connection")
			return nil
		},
	}
	c.Flags().StringVar(&url, "url", "", "orchestrator base URL")
	c.Flags().StringVar(&token, "token", "", "personal API token")
	c.Flags().BoolVar(&useIt, "use", false, "make this the current profile (the first profile always is)")
	return c
}

func newDoctorCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "doctor",
		Short: "Check Docker, login, worker image and connectivity",
		RunE: func(cmd *cobra.Command, _ []string) error {
			u := ui.New(cmd.OutOrStdout())
			passed, failed := 0, 0
			ok := func(format string, a ...any) { passed++; u.OK(format, a...) }
			bad := func(hint, format string, a ...any) {
				failed++
				u.Fail(format, a...)
				if hint != "" {
					u.Hint("%s", hint)
				}
			}

			u.Section("Environment")
			u.KV("cloudo", Version)
			if rel := update.Cached(); rel != nil && update.Newer(Version, rel.Version) {
				u.Warn("cloudo %s is available", rel.Version)
				u.Hint("run `cloudo update` for the download link")
			}
			if path, err := config.Path(); err == nil {
				u.KV("config", path)
			}

			u.Section("Local runs (cloudo run)")
			if _, err := exec.LookPath("docker"); err != nil {
				bad("install Docker Desktop or the Docker engine: `cloudo run` needs it", "docker not found in PATH")
			} else {
				ctx, cancel := context.WithTimeout(cmd.Context(), 5*time.Second)
				out, err := exec.CommandContext(ctx, "docker", "version", "--format", "{{.Server.Version}}").Output()
				cancel()
				if err != nil {
					bad("start Docker, then run `cloudo doctor` again", "docker is installed but the daemon is not reachable")
				} else {
					ok("docker %s", strings.TrimSpace(string(out)))
					image := workerImage("")
					if exec.CommandContext(cmd.Context(), "docker", "image", "inspect", image).Run() == nil {
						ok("worker image %s (cached)", image)
					} else {
						u.Info("worker image %s will be pulled on first run", image)
						u.Hint("private registry? `docker login ghcr.io` first, or pass --image")
					}
				}
			}

			u.Section("Orchestrator")
			cfg, err := config.Load(selectedProfile)
			switch {
			case err != nil:
				bad("see `cloudo profile list`, or fix the config file", "config: %v", err)
			case cfg.URL == "" || cfg.Token == "":
				bad("run `cloudo login --url <orchestrator> --token cloudo_...` (token: Profile page in the UI)", "not logged in")
			default:
				ok("profile %q: %s", cfg.Profile, cfg.URL)
				ctx, cancel := context.WithTimeout(cmd.Context(), 10*time.Second)
				req, _ := http.NewRequestWithContext(ctx, http.MethodGet, cfg.URL+"/api/features", nil)
				req.Header.Set("x-cloudo-key", cfg.Token)
				start := time.Now()
				resp, err := http.DefaultClient.Do(req)
				took := ui.Duration(time.Since(start))
				switch {
				case err != nil:
					bad("check the URL and your network/VPN", "cannot reach the orchestrator: %v", err)
				case resp.StatusCode == http.StatusUnauthorized || resp.StatusCode == http.StatusForbidden:
					bad("generate a new token in the Profile page and run `cloudo login`", "token rejected (%s)", resp.Status)
				case resp.StatusCode != http.StatusOK:
					bad("", "unexpected response: %s", resp.Status)
				default:
					ok("orchestrator reachable, token accepted (%s)", took)
				}
				if resp != nil {
					resp.Body.Close()
				}
				cancel()
			}

			u.Blank()
			if failed > 0 {
				u.Fail("%d passed, %d failed", passed, failed)
				return &ExitError{Code: 1}
			}
			u.OK("all %d checks passed", passed)
			return nil
		},
	}
}

func newUpdateCmd() *cobra.Command {
	return &cobra.Command{
		Use:   "update",
		Short: "Check for a newer CLI release",
		RunE: func(cmd *cobra.Command, _ []string) error {
			ctx, cancel := context.WithTimeout(cmd.Context(), 10*time.Second)
			defer cancel()
			rel, err := update.Latest(ctx, http.DefaultClient, update.ReleasesURL)
			if err != nil {
				return fmt.Errorf("cannot check for updates: %w", err)
			}
			u := ui.New(cmd.OutOrStdout())
			if !update.Newer(Version, rel.Version) {
				u.OK("cloudo %s is up to date", Version)
				return nil
			}
			u.Warn("cloudo %s is available (you have %s)", rel.Version, Version)
			u.KV("download", rel.URL)
			return nil
		},
	}
}
