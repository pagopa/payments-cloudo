// Package templates embeds the runbook templates from examples/runbooks/templates.
// A test keeps these copies identical to the originals.
package templates

import "embed"

//go:embed template-bash-alert-handler.sh template-bash-manual.sh template_python_alert_handler.py template_python_manual.py
var FS embed.FS

// Name returns the template file for a script type ("bash"|"python") and kind ("alert"|"manual").
func Name(scriptType, kind string) string {
	switch {
	case scriptType == "bash" && kind == "alert":
		return "template-bash-alert-handler.sh"
	case scriptType == "bash" && kind == "manual":
		return "template-bash-manual.sh"
	case scriptType == "python" && kind == "alert":
		return "template_python_alert_handler.py"
	case scriptType == "python" && kind == "manual":
		return "template_python_manual.py"
	}
	return ""
}
