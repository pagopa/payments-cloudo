// Package ui renders the CLI's human-facing output: colors, symbols, sections, key/values.
// Everything degrades to plain ASCII when the destination is not a terminal or NO_COLOR is set.
package ui

import (
	"fmt"
	"io"
	"os"
	"strings"
	"time"

	"golang.org/x/term"
)

const keyWidth = 19

// UI writes styled lines to W.
type UI struct {
	W     io.Writer
	Color bool
}

// New styles the output only when w is an interactive terminal and NO_COLOR is unset.
func New(w io.Writer) *UI {
	_, noColor := os.LookupEnv("NO_COLOR")
	f, isFile := w.(*os.File)
	return &UI{W: w, Color: !noColor && isFile && term.IsTerminal(int(f.Fd()))}
}

// Plain never styles the output (tests, pipes).
func Plain(w io.Writer) *UI { return &UI{W: w} }

func (u *UI) paint(code, s string) string {
	if !u.Color {
		return s
	}
	return "\033[" + code + "m" + s + "\033[0m"
}

func (u *UI) Bold(s string) string   { return u.paint("1", s) }
func (u *UI) Dim(s string) string    { return u.paint("2", s) }
func (u *UI) Green(s string) string  { return u.paint("32", s) }
func (u *UI) Red(s string) string    { return u.paint("31", s) }
func (u *UI) Yellow(s string) string { return u.paint("33", s) }
func (u *UI) Cyan(s string) string   { return u.paint("36", s) }

func (u *UI) line(symbol, text string) {
	fmt.Fprintf(u.W, "  %s %s\n", symbol, text)
}

func (u *UI) symbol(color, fancy, plain string) string {
	if !u.Color {
		return plain
	}
	return u.paint(color, fancy)
}

// OK prints a success line.
func (u *UI) OK(format string, a ...any) {
	u.line(u.symbol("32", "✔", "[ok]"), fmt.Sprintf(format, a...))
}

// Fail prints a failure line.
func (u *UI) Fail(format string, a ...any) {
	u.line(u.symbol("31", "✖", "[fail]"), fmt.Sprintf(format, a...))
}

// Warn prints a warning line.
func (u *UI) Warn(format string, a ...any) {
	u.line(u.symbol("33", "!", "[warn]"), fmt.Sprintf(format, a...))
}

// Info prints a neutral line.
func (u *UI) Info(format string, a ...any) {
	u.line(u.symbol("36", "•", "[i]"), fmt.Sprintf(format, a...))
}

// Hint prints an indented, dimmed suggestion under the previous line.
func (u *UI) Hint(format string, a ...any) {
	fmt.Fprintf(u.W, "      %s\n", u.Dim(fmt.Sprintf(format, a...)))
}

// Section prints a heading preceded by a blank line.
func (u *UI) Section(title string) {
	fmt.Fprintf(u.W, "\n%s\n", u.Bold(u.Cyan(title)))
}

// KV prints an aligned "key  value" row.
func (u *UI) KV(key, value string) {
	pad := keyWidth - len(key)
	if pad < 1 {
		pad = 1
	}
	fmt.Fprintf(u.W, "  %s%s%s\n", u.Dim(key), strings.Repeat(" ", pad), value)
}

// Blank prints an empty line.
func (u *UI) Blank() { fmt.Fprintln(u.W) }

// Duration formats d compactly: 850ms, 3.2s, 2m05s.
func Duration(d time.Duration) string {
	switch {
	case d < time.Second:
		return fmt.Sprintf("%dms", d.Milliseconds())
	case d < time.Minute:
		return fmt.Sprintf("%.1fs", d.Seconds())
	default:
		m := int(d.Minutes())
		return fmt.Sprintf("%dm%02ds", m, int(d.Seconds())-m*60)
	}
}
