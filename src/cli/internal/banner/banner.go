// Package banner prints the ClouDO logo, the same one the services show at startup.
package banner

import (
	"fmt"
	"io"
	"os"
	"strings"

	"golang.org/x/term"
)

const art = `
   ______  __                   ______      ___
 .' ___  |[  |                 |_   _ ` + "`" + `.  .'   ` + "`" + `.
/ .'   \_| | |  .--.   __   _    | | ` + "`" + `. \/  .-.  \
| |        | |/ .'` + "`" + `\ \[  | | |   | |  | || |   | |
\ ` + "`" + `.___.'\ | || \__. | | \_/ |, _| |_.' /\  ` + "`" + `-'  /
 ` + "`" + `.____ .'[___]'.__.'  '.__.'_/|______.'  ` + "`" + `.___.'
`

const (
	yellow = "\033[1;33m"
	reset  = "\033[0m"
)

// Render returns the banner text. color=false gives plain text.
func Render(version string, color bool) string {
	var b strings.Builder
	if color {
		b.WriteString(yellow)
	}
	b.WriteString(art)
	if color {
		b.WriteString(reset)
	}
	fmt.Fprintf(&b, "  cloudo %s - write, try and ship runbooks\n\n", version)
	return b.String()
}

// IsTerminal reports whether f is an interactive terminal.
func IsTerminal(f *os.File) bool {
	return term.IsTerminal(int(f.Fd()))
}

// Enabled reports whether the banner should be shown: only on an interactive stderr,
// never when CLOUDO_NO_BANNER is set. It goes to stderr so stdout stays clean for pipes.
func Enabled(stderr *os.File) bool {
	return os.Getenv("CLOUDO_NO_BANNER") == "" && IsTerminal(stderr)
}

// Print writes the banner to w, without colors when NO_COLOR is set.
func Print(w io.Writer, version string) {
	_, noColor := os.LookupEnv("NO_COLOR")
	fmt.Fprint(w, Render(version, !noColor))
}
