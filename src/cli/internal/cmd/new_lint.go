package cmd

import (
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"

	"github.com/pagopa/payments-cloudo/src/cli/internal/lint"
	"github.com/pagopa/payments-cloudo/src/cli/internal/scaffold"
	"github.com/pagopa/payments-cloudo/src/cli/internal/ui"
	"github.com/spf13/cobra"
)

func newNewCmd() *cobra.Command {
	var o scaffold.Options
	c := &cobra.Command{
		Use:   "new <name>",
		Short: "Scaffold a runbook: script, schema YAML and a sample payload",
		Long: `Creates <name>.sh (or .py), <name>.schema.yaml and payloads/<name>.json from the
repository templates. Try it with:  cloudo run <name>.sh -p payloads/<name>.json`,
		Args: cobra.ExactArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			o.Name = args[0]
			files, err := scaffold.Create(o)
			if err != nil {
				return err
			}
			u := ui.New(cmd.OutOrStdout())
			u.Blank()
			for _, f := range files {
				u.OK("created %s", f)
			}
			script, schema, payload := files[0], files[1], files[2]
			u.Section("Next steps")
			u.KV("1. edit", script)
			u.KV("2. try it", fmt.Sprintf("cloudo run %s -p %s", script, payload))
			u.KV("3. validate", fmt.Sprintf("cloudo lint %s %s", schema, script))
			u.KV("4. ship it", "add the schema to your Terraform schemas file and merge the script")
			return nil
		},
	}
	c.Flags().StringVarP(&o.Type, "type", "t", "bash", "script type: bash | python")
	c.Flags().StringVarP(&o.Kind, "kind", "k", "alert", "alert (reacts to an alert) | manual (takes run_args)")
	c.Flags().StringVarP(&o.Dir, "dir", "d", ".", "output directory")
	c.Flags().BoolVar(&o.Force, "force", false, "overwrite existing files")
	return c
}

func newLintCmd() *cobra.Command {
	var kindFlag string
	c := &cobra.Command{
		Use:   "lint <file>...",
		Short: "Validate schema/schedule YAML files and, when installed, shellcheck/ruff",
		Long: `*.yaml / *.yml / *.json files are validated with the same rules as the Terraform module.
*.sh files go through shellcheck and *.py files through ruff, if they are installed
(otherwise they are skipped with a notice).`,
		Args: cobra.MinimumNArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			u := ui.New(cmd.OutOrStdout())
			errOut := cmd.ErrOrStderr()
			failed, checked := 0, 0
			for _, path := range args {
				switch strings.ToLower(filepath.Ext(path)) {
				case ".yaml", ".yml", ".json":
					checked++
					data, err := os.ReadFile(path)
					if err != nil {
						u.Fail("%s", path)
						u.Hint("%v", err)
						failed++
						continue
					}
					kind := lint.Detect(data)
					if kindFlag != "" {
						kind = lint.Kind(kindFlag)
					}
					problems := lint.Check(data, kind)
					if len(problems) == 0 {
						u.OK("%s %s", path, u.Dim("("+string(kind)+")"))
						continue
					}
					failed++
					u.Fail("%s %s", path, u.Dim(fmt.Sprintf("(%s, %d problem(s))", kind, len(problems))))
					for _, p := range problems {
						u.Hint("%s", p)
					}
				case ".sh":
					checked++
					failed += external(cmd, u, path, "shellcheck", path)
				case ".py":
					checked++
					failed += external(cmd, u, path, "ruff", "check", path)
				default:
					fmt.Fprintf(errOut, "%s: unsupported file type, skipped\n", path)
				}
			}
			u.Blank()
			if failed > 0 {
				u.Fail("%d of %d file(s) with problems", failed, checked)
				return &ExitError{Code: 1}
			}
			u.OK("%d file(s) checked, no problems", checked)
			return nil
		},
	}
	c.Flags().StringVar(&kindFlag, "kind", "", "force the document kind: schemas | schedules (default: auto-detect)")
	return c
}

// external runs an optional linter; a missing tool is a notice, not a failure.
func external(cmd *cobra.Command, u *ui.UI, path, tool string, args ...string) int {
	if _, err := exec.LookPath(tool); err != nil {
		u.Warn("%s %s", path, u.Dim(tool+" not installed, skipped"))
		return 0
	}
	run := exec.CommandContext(cmd.Context(), tool, args...)
	run.Stdout, run.Stderr = cmd.OutOrStdout(), cmd.ErrOrStderr()
	if err := run.Run(); err != nil {
		var ee *exec.ExitError
		if !errors.As(err, &ee) {
			u.Fail("%s: %s: %v", path, tool, err)
		} else {
			u.Fail("%s %s", path, u.Dim("("+tool+")"))
		}
		return 1
	}
	u.OK("%s %s", path, u.Dim("("+tool+")"))
	return 0
}
