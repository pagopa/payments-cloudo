// Package cmd wires the cloudo command tree.
package cmd

import (
	"context"
	"errors"
	"fmt"
	"os"
	"time"

	"github.com/pagopa/payments-cloudo/src/cli/internal/banner"
	"github.com/pagopa/payments-cloudo/src/cli/internal/config"
	"github.com/pagopa/payments-cloudo/src/cli/internal/ui"
	"github.com/pagopa/payments-cloudo/src/cli/internal/update"
	"github.com/spf13/cobra"
)

// Version is set at build time: -ldflags "-X .../internal/cmd.Version=1.2.3".
var Version = "dev"

// selectedProfile is the global --profile flag (empty: CLOUDO_PROFILE, then the saved current profile).
var selectedProfile string

func newRoot() *cobra.Command {
	root := &cobra.Command{
		Use:           "cloudo",
		Short:         "ClouDO developer CLI: write, try and ship runbooks",
		SilenceUsage:  true,
		SilenceErrors: true,
		PersistentPreRun: func(cmd *cobra.Command, _ []string) {
			// Brand banner on stderr: never in pipes, never for machine-oriented commands.
			switch cmd.Name() {
			case "version", "help", "completion", "bash", "zsh", "fish", "powershell", cobra.ShellCompRequestCmd:
				return
			}
			if banner.Enabled(os.Stderr) {
				banner.Print(cmd.ErrOrStderr(), Version)
				printContext(ui.New(cmd.ErrOrStderr()), cmd.Name())
			}
		},
	}
	root.PersistentFlags().StringVar(&selectedProfile, "profile", "", "profile to use (see `cloudo profile list`; env: CLOUDO_PROFILE)")
	root.AddCommand(newProfileCmd(), newVersionCmd(), newLoginCmd(), newDoctorCmd(), newUpdateCmd(), newRunCmd(), newNewCmd(), newLintCmd(), newTestCmd(), newLogsCmd())
	return root
}

// Execute runs the CLI and returns the process exit code.
func Execute() int {
	root := newRoot()
	stop := startUpdateCheck()
	err := root.Execute()
	stop()
	var exit *ExitError
	if errors.As(err, &exit) {
		return exit.Code
	}
	if err != nil {
		fmt.Fprintln(os.Stderr, "error:", err)
		return 1
	}
	return 0
}

// startUpdateCheck refreshes the cached latest version in the background (never blocks
// or fails a command) and returns a func that prints a one-line hint on stderr.
func startUpdateCheck() func() {
	if update.Disabled() || Version == "dev" {
		return func() {}
	}
	done := make(chan struct{})
	go func() {
		defer close(done)
		_ = update.RefreshIfStale(context.Background())
	}()
	return func() {
		// Show the hint from what is already cached; the refresh will serve the next run.
		if rel := update.Cached(); rel != nil && update.Newer(Version, rel.Version) {
			fmt.Fprintf(os.Stderr, "\ncloudo %s is available (you have %s). Run `cloudo update`.\n", rel.Version, Version)
		}
		// Give a stale-cache refresh a brief chance to finish; never hold the command back.
		select {
		case <-done:
		case <-time.After(300 * time.Millisecond):
		}
	}
}

// printContext shows who/what the CLI is talking to, right under the banner.
// Local-only commands (new, lint, run) don't need an orchestrator, so they show nothing.
func printContext(u *ui.UI, command string) {
	if command == "login" || command == "profile" || command == "list" || command == "use" || command == "rm" || command == "new" || command == "lint" || command == "run" {
		return
	}
	cfg, err := config.Load(selectedProfile)
	switch {
	case err != nil:
		u.KV("orchestrator", u.Red("config error: ")+err.Error())
	case cfg.URL == "" || cfg.Token == "":
		u.KV("orchestrator", u.Yellow("not logged in")+u.Dim(" (run `cloudo login`)"))
	default:
		u.KV("orchestrator", cfg.URL+u.Dim(" (profile "+cfg.Profile+")"))
	}
	u.Blank()
}
