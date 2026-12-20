package cmd

import (
	"context"
	"fmt"
	"io"
	"strings"
	"time"

	"github.com/pagopa/payments-cloudo/src/cli/internal/api"
	"github.com/pagopa/payments-cloudo/src/cli/internal/ui"
)

// pollInterval is how often follow asks the orchestrator for news (var for tests).
var pollInterval = 2 * time.Second

// findExecution looks the execution up in the given partitions, newest first.
func findExecution(ctx context.Context, c *api.Client, execID string, partitions []string) (*api.Execution, string, error) {
	for _, pk := range partitions {
		ex, err := c.Execution(ctx, pk, execID)
		if err != nil {
			return nil, "", err
		}
		if ex != nil {
			return ex, pk, nil
		}
	}
	return nil, "", nil
}

// follow prints the execution log (to out) and the status changes (to u) until it reaches
// a final status or ctx ends. With follow=false it prints the current state once.
// It returns the last status seen.
func follow(ctx context.Context, c *api.Client, u *ui.UI, out io.Writer, execID string, partitions []string, keepFollowing bool) (string, error) {
	printed := ""
	lastStatus := ""
	var pk string
	waitingShown := false
	// Leave the terminal at the start of a line even if the script's last line had no \n.
	defer func() {
		if printed != "" && !strings.HasSuffix(printed, "\n") {
			fmt.Fprintln(out)
		}
	}()

	for {
		var ex *api.Execution
		var err error
		if pk != "" {
			ex, err = c.Execution(ctx, pk, execID)
		} else {
			ex, pk, err = findExecution(ctx, c, execID, partitions)
		}
		if err != nil {
			return lastStatus, err
		}
		if ex == nil {
			if !keepFollowing {
				return "", fmt.Errorf("execution %s not found (partitions tried: %s; use --date YYYYMMDD)", execID, strings.Join(partitions, ", "))
			}
			if !waitingShown {
				u.Info("waiting for the execution to appear...")
				waitingShown = true
			}
		} else {
			if s := strings.ToLower(ex.Status); s != lastStatus {
				lastStatus = s
				if printed != "" && !strings.HasSuffix(printed, "\n") {
					fmt.Fprintln(out) // keep the status line off the end of an unfinished log line
					printed += "\n"
				}
				u.Info("status: %s", ex.Status)
			}
			// "accepted"/"pending" rows carry an internal JSON note, not script output.
			if api.IsTerminal(ex.Status) || strings.EqualFold(ex.Status, "running") {
				printed = emitNewLog(out, printed, ex.Log, api.IsTerminal(ex.Status))
			}
			if api.IsTerminal(ex.Status) || !keepFollowing {
				return lastStatus, nil
			}
		}
		select {
		case <-ctx.Done():
			return lastStatus, ctx.Err()
		case <-time.After(pollInterval):
		}
	}
}

// emitNewLog writes only what has not been printed yet. Running snapshots are prefixes of
// the final log; if the final log is not an extension of what we showed (it was replaced),
// it is printed in full once, after a separator.
func emitNewLog(out io.Writer, printed, current string, final bool) string {
	switch {
	case current == printed:
		return printed
	case strings.HasPrefix(current, printed):
		fmt.Fprint(out, current[len(printed):])
		return current
	case final:
		if printed != "" {
			fmt.Fprintln(out, "\n--- final log ---")
		}
		fmt.Fprint(out, current)
		return current
	}
	return printed
}
