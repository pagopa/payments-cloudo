// Package scaffold creates a new runbook: script, schema YAML and a sample payload.
package scaffold

import (
	"crypto/rand"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"

	"github.com/pagopa/payments-cloudo/src/cli/internal/templates"
)

// Options of a new runbook.
type Options struct {
	Name  string // kebab-case name, also the file name
	Type  string // bash | python
	Kind  string // alert | manual
	Dir   string // output directory
	Force bool
}

var nameRe = regexp.MustCompile(`^[a-z0-9][a-z0-9_-]*$`)

// NewUUID returns a random RFC 4122 v4 UUID (schemas need a stable id).
func NewUUID() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	b[6] = (b[6] & 0x0f) | 0x40
	b[8] = (b[8] & 0x3f) | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:])
}

func extension(scriptType string) string {
	if scriptType == "python" {
		return ".py"
	}
	return ".sh"
}

// Create writes the three files and returns their paths.
func Create(o Options) ([]string, error) {
	if !nameRe.MatchString(o.Name) {
		return nil, fmt.Errorf("invalid name %q: use lowercase letters, digits, - and _", o.Name)
	}
	tpl := templates.Name(o.Type, o.Kind)
	if tpl == "" {
		return nil, fmt.Errorf("unsupported combination type=%q kind=%q (type: bash|python, kind: alert|manual)", o.Type, o.Kind)
	}
	body, err := templates.FS.ReadFile(tpl)
	if err != nil {
		return nil, err
	}

	script := filepath.Join(o.Dir, o.Name+extension(o.Type))
	schema := filepath.Join(o.Dir, o.Name+".schema.yaml")
	payload := filepath.Join(o.Dir, "payloads", o.Name+".json")

	files := []struct {
		path string
		data []byte
		mode os.FileMode
	}{
		{script, body, 0o755},
		{schema, []byte(schemaYAML(o)), 0o644},
		{payload, []byte(payloadJSON(o)), 0o644},
	}

	if !o.Force {
		for _, f := range files {
			if _, err := os.Stat(f.path); err == nil {
				return nil, fmt.Errorf("%s already exists (use --force to overwrite)", f.path)
			} else if !errors.Is(err, os.ErrNotExist) {
				return nil, err
			}
		}
	}
	var written []string
	for _, f := range files {
		if err := os.MkdirAll(filepath.Dir(f.path), 0o755); err != nil {
			return written, err
		}
		if err := os.WriteFile(f.path, f.data, f.mode); err != nil {
			return written, err
		}
		written = append(written, f.path)
	}
	return written, nil
}

func schemaYAML(o Options) string {
	var b strings.Builder
	b.WriteString("# Runbook schema. Seed it with Terraform (schemas = file(\"...\")) or create it from the UI.\n")
	b.WriteString("- partition_key: generic\n  entity:\n")
	fmt.Fprintf(&b, "    - id: %s\n", NewUUID())
	fmt.Fprintf(&b, "      name: %s\n", o.Name)
	b.WriteString("      description: TODO describe what this runbook does\n")
	fmt.Fprintf(&b, "      runbook: %s%s\n", o.Name, extension(o.Type))
	b.WriteString("      worker: generic # capability (pool) of the worker that runs it\n")
	if o.Kind == "alert" {
		b.WriteString("      oncall: true\n")
		b.WriteString("      aks_login_required: false # true if the script calls kubectl\n")
	} else {
		b.WriteString("      oncall: false\n")
		b.WriteString("      run_args: \"\" # arguments passed to the script\n")
		b.WriteString("      require_approval: true # recommended when the runbook changes anything\n")
	}
	return b.String()
}

func payloadJSON(o Options) string {
	if o.Kind == "alert" {
		return `{
  "monitor_condition": "Fired",
  "resource_info": {
    "resource_name": "my-aks",
    "resource_rg": "my-rg",
    "resource_id": "/subscriptions/00000000-0000-0000-0000-000000000000/resourceGroups/my-rg/providers/Microsoft.ContainerService/managedClusters/my-aks",
    "aks_namespace": "default",
    "aks_deployment": "my-deployment"
  }
}
`
	}
	return "{}\n"
}
