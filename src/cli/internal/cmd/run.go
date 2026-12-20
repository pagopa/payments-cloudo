package cmd

import (
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"

	"github.com/pagopa/payments-cloudo/src/cli/internal/ui"
	"github.com/spf13/cobra"
)

// DefaultWorkerImage is the worker image used for local runs (override with --image
// or CLOUDO_WORKER_IMAGE). Pin a tag to reproduce a specific worker version.
const DefaultWorkerImage = "ghcr.io/pagopa/cloudo-worker:0.0.0"

// ExitError carries the exit code of the process we ran so the CLI can mirror it.
type ExitError struct{ Code int }

func (e *ExitError) Error() string { return fmt.Sprintf("exit status %d", e.Code) }

type runOptions struct {
	Image      string
	Script     string // absolute host path
	Payload    string // absolute host path, optional
	Args       string
	HasArgs    bool
	Env        []string
	Azure      bool
	Kubeconfig string // absolute host path, optional
	DryRun     bool
	Home       string
}

const (
	containerScript     = "/runbook/script/"
	containerPayload    = "/runbook/payload.json"
	containerKubeconfig = "/runbook/kubeconfig"
)

// buildDockerArgs returns the `docker run` arguments (without the leading "docker").
// --mount is used instead of -v so Windows paths (C:\...) need no escaping.
func buildDockerArgs(o runOptions) []string {
	args := []string{"run", "--rm", "-i"}
	mount := func(src, dst string, readonly bool) {
		m := fmt.Sprintf("type=bind,source=%s,target=%s", src, dst)
		if readonly {
			m += ",readonly"
		}
		args = append(args, "--mount", m)
	}

	script := containerScript + filepath.Base(o.Script)
	mount(filepath.Dir(o.Script), strings.TrimSuffix(containerScript, "/"), true)
	if o.Payload != "" {
		mount(o.Payload, containerPayload, true)
	}
	if o.Azure && o.Home != "" {
		// az writes its token cache here, so this one is read-write.
		mount(filepath.Join(o.Home, ".azure"), "/root/.azure", false)
	}
	if o.Kubeconfig != "" {
		mount(o.Kubeconfig, containerKubeconfig, true)
		args = append(args, "-e", "KUBECONFIG="+containerKubeconfig)
	}
	if o.DryRun {
		args = append(args, "-e", "CLOUDO_DRY_RUN=1")
	}
	for _, kv := range o.Env {
		args = append(args, "-e", kv)
	}

	args = append(args, "--entrypoint", "python", o.Image, "-m", "core.localrun", "--script", script)
	if o.Payload != "" {
		args = append(args, "--payload", containerPayload)
	}
	if o.HasArgs {
		args = append(args, "--args", o.Args)
	}
	return args
}

// workerImage resolves the image: flag, then CLOUDO_WORKER_IMAGE, then the default.
func workerImage(flag string) string {
	if flag != "" {
		return flag
	}
	if v := os.Getenv("CLOUDO_WORKER_IMAGE"); v != "" {
		return v
	}
	return DefaultWorkerImage
}

// envPreview lists the variables the script will see for this payload. It mirrors the
// mapping in worker core/executor.py (display only: the real values are computed by
// core.localrun inside the container).
func envPreview(payloadPath string) [][2]string {
	if payloadPath == "" {
		return nil
	}
	data, err := os.ReadFile(payloadPath)
	if err != nil {
		return nil
	}
	var p struct {
		MonitorCondition string         `json:"monitor_condition"`
		ResourceInfo     map[string]any `json:"resource_info"`
	}
	if json.Unmarshal(data, &p) != nil {
		return nil
	}
	mapping := [][2]string{
		{"resource_name", "RESOURCE_NAME"}, {"resource_rg", "RESOURCE_RG"}, {"resource_id", "RESOURCE_ID"},
		{"aks_namespace", "AKS_NAMESPACE"}, {"aks_pod", "AKS_POD"}, {"aks_deployment", "AKS_DEPLOYMENT"},
		{"aks_job", "AKS_JOB"}, {"aks_horizontalpodautoscaler", "AKS_HPA"},
	}
	var out [][2]string
	if p.MonitorCondition != "" {
		out = append(out, [2]string{"MONITOR_CONDITION", p.MonitorCondition})
	}
	for _, m := range mapping {
		if v, ok := p.ResourceInfo[m[0]]; ok && fmt.Sprint(v) != "" {
			out = append(out, [2]string{m[1], fmt.Sprint(v)})
		}
	}
	return out
}

func absExisting(path, what string) (string, error) {
	abs, err := filepath.Abs(path)
	if err != nil {
		return "", err
	}
	info, err := os.Stat(abs)
	if err != nil {
		return "", fmt.Errorf("%s not found: %s", what, path)
	}
	if info.IsDir() {
		return "", fmt.Errorf("%s must be a file: %s", what, path)
	}
	return abs, nil
}

func newRunCmd() *cobra.Command {
	var (
		payload, kubeconfig, image string
		env                        []string
		azure, dryRun, printOnly   bool
	)
	c := &cobra.Command{
		Use:   "run <script> [-- <runbook args>]",
		Short: "Run a runbook locally in the worker image, with the worker's environment",
		Long: `Runs the script inside the published worker image through core.localrun, so it sees the
same variables as in production (RESOURCE_*, AKS_*, CLOUDO_*, MONITOR_CONDITION) and the
same tools (az, kubectl, terraform...). No queue, storage or login is involved.

Use --azure to share your ~/.azure login and --kubeconfig to give kubectl a cluster.`,
		Args: cobra.MinimumNArgs(1),
		RunE: func(cmd *cobra.Command, args []string) error {
			o := runOptions{Image: image, Env: env, Azure: azure, DryRun: dryRun}
			var err error
			if o.Script, err = absExisting(args[0], "script"); err != nil {
				return err
			}
			if payload != "" {
				if o.Payload, err = absExisting(payload, "payload"); err != nil {
					return err
				}
			}
			if kubeconfig != "" {
				if o.Kubeconfig, err = absExisting(kubeconfig, "kubeconfig"); err != nil {
					return err
				}
			}
			if rest := args[1:]; len(rest) > 0 {
				o.Args, o.HasArgs = strings.Join(rest, " "), true
			}
			if azure {
				if o.Home, err = os.UserHomeDir(); err != nil {
					return err
				}
			}
			o.Image = workerImage(o.Image)

			dockerArgs := buildDockerArgs(o)
			if printOnly {
				fmt.Fprintln(cmd.OutOrStdout(), "docker "+strings.Join(dockerArgs, " "))
				return nil
			}
			if _, err := exec.LookPath("docker"); err != nil {
				return errors.New("docker not found in PATH: install Docker (see `cloudo doctor`)")
			}
			printRunSummary(ui.New(cmd.ErrOrStderr()), o)
			run := exec.CommandContext(cmd.Context(), "docker", dockerArgs...)
			run.Stdin, run.Stdout, run.Stderr = os.Stdin, cmd.OutOrStdout(), cmd.ErrOrStderr()
			start := time.Now()
			runErr := run.Run()
			took := time.Since(start)

			u := ui.New(cmd.ErrOrStderr())
			u.Blank()
			if runErr == nil {
				u.OK("%s succeeded in %s", filepath.Base(o.Script), ui.Duration(took))
				return nil
			}
			var ee *exec.ExitError
			if !errors.As(runErr, &ee) {
				return runErr
			}
			code := ee.ExitCode()
			u.Fail("%s failed with exit code %d in %s", filepath.Base(o.Script), code, ui.Duration(took))
			switch code {
			case 125:
				u.Hint("docker could not start the container: private image? `docker login ghcr.io`, or pass --image")
			case 126, 127:
				u.Hint("the script is not executable or an interpreter is missing (check the shebang)")
			}
			return &ExitError{Code: code}
		},
	}
	c.Flags().StringVarP(&payload, "payload", "p", "", "JSON payload like the one the worker receives (resource_info, monitor_condition...)")
	c.Flags().StringVar(&kubeconfig, "kubeconfig", "", "kubeconfig to expose to the script as KUBECONFIG")
	c.Flags().StringVar(&image, "image", "", "worker image (default "+DefaultWorkerImage+", or CLOUDO_WORKER_IMAGE)")
	c.Flags().StringArrayVarP(&env, "env", "e", nil, "extra environment variable KEY=VALUE (repeatable)")
	c.Flags().BoolVar(&azure, "azure", false, "mount ~/.azure so az uses your login")
	c.Flags().BoolVar(&dryRun, "dry-run", false, "set CLOUDO_DRY_RUN=1 (scripts decide what to skip)")
	c.Flags().BoolVar(&printOnly, "print-command", false, "print the docker command instead of running it")
	return c
}

// printRunSummary tells the user what is about to run and with which environment.
func printRunSummary(u *ui.UI, o runOptions) {
	u.Section("Local run")
	u.KV("script", o.Script)
	u.KV("image", o.Image)
	if o.Payload != "" {
		u.KV("payload", o.Payload)
	}
	if o.HasArgs {
		u.KV("args", o.Args)
	}
	var flags []string
	if o.Azure {
		flags = append(flags, "azure login shared (~/.azure)")
	}
	if o.Kubeconfig != "" {
		flags = append(flags, "kubeconfig "+o.Kubeconfig)
	}
	if o.DryRun {
		flags = append(flags, "CLOUDO_DRY_RUN=1")
	}
	if len(flags) > 0 {
		u.KV("options", strings.Join(flags, ", "))
	}
	if vars := envPreview(o.Payload); len(vars) > 0 {
		u.Section("Environment seen by the script")
		for _, kv := range vars {
			u.KV(kv[0], kv[1])
		}
	}
	u.Section("Output")
}
