package cmd

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"time"

	"github.com/pagopa/payments-cloudo/src/cli/internal/api"
	"github.com/pagopa/payments-cloudo/src/cli/internal/config"
	"github.com/pagopa/payments-cloudo/src/cli/internal/ui"
	"github.com/spf13/cobra"
)

func newClient() (*api.Client, *config.Config, error) {
	cfg, err := config.Load(selectedProfile)
	if err != nil {
		return nil, nil, err
	}
	c, err := api.New(cfg)
	return c, cfg, err
}

// partitions returns the partition keys to search: --date if given, else today then yesterday.
func partitions(date string) []string {
	if date != "" {
		return []string{date}
	}
	now := time.Now()
	return []string{api.PartitionKey(now), api.PartitionKey(now.Add(-24 * time.Hour))}
}

func scriptTypeFor(path, flag string) string {
	if flag != "" {
		return strings.ToLower(flag)
	}
	if strings.EqualFold(filepath.Ext(path), ".py") {
		return "python"
	}
	return "bash"
}

func newTestCmd() *cobra.Command {
	var (
		capability, scriptType, args, payload, label, ref, branch string
		noFollow                                                  bool
		timeout                                                   time.Duration
	)
	c := &cobra.Command{
		Use:   "test [script]",
		Short: "Run a script on a real worker through the orchestrator (dev test run)",
		Long: `Sends the script (or a repo path with --ref) to a worker with the given capability and
streams its output. Needs a logged-in profile and an orchestrator with FEATURE_DEV=true.

--payload is sent as the alert body, so it must be an alert document (Azure Monitor
common schema, or {"source": "...", "payload": {...}}). It is NOT the resource_info
file that "cloudo run" takes.`,
		Args: cobra.MaximumNArgs(1),
		RunE: func(cmd *cobra.Command, posArgs []string) error {
			req := api.TestRunRequest{Capability: capability, Args: args, Label: label, Branch: branch}
			switch {
			case ref != "" && len(posArgs) > 0:
				return errors.New("pass either a local script or --ref, not both")
			case ref != "":
				req.ScriptRef = ref
				req.ScriptType = scriptTypeFor(ref, scriptType)
			case len(posArgs) == 1:
				data, err := os.ReadFile(posArgs[0])
				if err != nil {
					return fmt.Errorf("script not found: %s", posArgs[0])
				}
				req.Script = string(data)
				req.ScriptType = scriptTypeFor(posArgs[0], scriptType)
				if req.Label == "" {
					req.Label = strings.TrimSuffix(filepath.Base(posArgs[0]), filepath.Ext(posArgs[0]))
				}
			default:
				return errors.New("pass a script file or --ref <path in repo>")
			}
			if payload != "" {
				data, err := os.ReadFile(payload)
				if err != nil {
					return fmt.Errorf("payload not found: %s", payload)
				}
				if !json.Valid(data) {
					return fmt.Errorf("payload is not valid JSON: %s", payload)
				}
				req.Body = json.RawMessage(data)
			}

			client, cfg, err := newClient()
			if err != nil {
				return err
			}
			ctx, cancel := context.WithTimeout(cmd.Context(), timeout)
			defer cancel()

			u := ui.New(cmd.ErrOrStderr())
			u.Section("Remote test run")
			u.KV("orchestrator", fmt.Sprintf("%s (profile %s)", cfg.URL, cfg.Profile))
			u.KV("capability", capability)
			u.KV("type", req.ScriptType)
			if ref != "" {
				u.KV("repo script", ref)
			}
			if args != "" {
				u.KV("args", args)
			}

			resp, err := client.TestRun(ctx, req)
			if err != nil {
				return err
			}
			u.OK("scheduled on queue %s", resp.Queue)
			u.KV("exec id", resp.ExecID)
			if noFollow {
				u.Hint("follow it with: cloudo logs %s -f", resp.ExecID)
				return nil
			}

			u.Section("Output")
			status, err := follow(ctx, client, u, cmd.OutOrStdout(), resp.ExecID, partitions(""), true)
			u.Blank()
			if err != nil {
				if errors.Is(err, context.DeadlineExceeded) {
					u.Fail("timed out after %s (the run may still be going: cloudo logs %s -f)", timeout, resp.ExecID)
				}
				return err
			}
			if api.Succeeded(status) {
				u.OK("%s", status)
				return nil
			}
			u.Fail("%s", status)
			return &ExitError{Code: 1}
		},
	}
	c.Flags().StringVarP(&capability, "capability", "c", "generic", "worker capability (pool) that runs it")
	c.Flags().StringVarP(&scriptType, "type", "t", "", "script type: bash | python (default: from the file extension)")
	c.Flags().StringVar(&args, "args", "", "arguments passed to the script")
	c.Flags().StringVarP(&payload, "payload", "p", "", "alert body (JSON) sent with the run")
	c.Flags().StringVar(&label, "label", "", "readable name of the test run")
	c.Flags().StringVar(&ref, "ref", "", "run a script already in the repo (path under the runbook path) instead of a local file")
	c.Flags().StringVar(&branch, "branch", "", "branch for --ref (default: the orchestrator's)")
	c.Flags().BoolVar(&noFollow, "no-follow", false, "schedule the run and return")
	c.Flags().DurationVar(&timeout, "timeout", 15*time.Minute, "give up following after this long")
	return c
}

func newLogsCmd() *cobra.Command {
	var (
		date      string
		following bool
	)
	c := &cobra.Command{
		Use:   "logs <exec_id>",
		Short: "Show (or follow) the log of an execution",
		Args:  cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			client, _, err := newClient()
			if err != nil {
				return err
			}
			u := ui.New(cmd.ErrOrStderr())
			status, err := follow(cmd.Context(), client, u, cmd.OutOrStdout(), args[0], partitions(date), following)
			if err != nil {
				return err
			}
			if api.IsTerminal(status) && !api.Succeeded(status) {
				return &ExitError{Code: 1}
			}
			return nil
		},
	}
	c.Flags().BoolVarP(&following, "follow", "f", false, "keep streaming until the execution ends")
	c.Flags().StringVar(&date, "date", "", "partition day YYYYMMDD (default: today, then yesterday)")
	return c
}
