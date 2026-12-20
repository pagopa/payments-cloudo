package ui

import (
	"bytes"
	"strings"
	"testing"
	"time"
)

func TestPlainOutputHasNoEscapes(t *testing.T) {
	var buf bytes.Buffer
	u := Plain(&buf)
	u.Section("Checks")
	u.OK("docker %s", "27.0")
	u.Fail("login")
	u.Warn("slow")
	u.Info("note")
	u.Hint("try again")
	u.KV("orchestrator", "https://x")

	out := buf.String()
	if strings.Contains(out, "\033") {
		t.Fatalf("escape codes in plain output: %q", out)
	}
	for _, want := range []string{"[ok] docker 27.0", "[fail] login", "[warn] slow", "[i] note", "https://x"} {
		if !strings.Contains(out, want) {
			t.Errorf("missing %q in:\n%s", want, out)
		}
	}
}

func TestColorOutputPaints(t *testing.T) {
	var buf bytes.Buffer
	u := &UI{W: &buf, Color: true}
	u.OK("done")
	if !strings.Contains(buf.String(), "\033[32m✔") {
		t.Fatalf("expected a green check: %q", buf.String())
	}
}

func TestNewIsPlainForNonTerminals(t *testing.T) {
	if New(&bytes.Buffer{}).Color {
		t.Fatal("a buffer must not be styled")
	}
}

func TestDuration(t *testing.T) {
	cases := map[time.Duration]string{
		850 * time.Millisecond:  "850ms",
		3200 * time.Millisecond: "3.2s",
		125 * time.Second:       "2m05s",
	}
	for d, want := range cases {
		if got := Duration(d); got != want {
			t.Errorf("Duration(%v)=%q want %q", d, got, want)
		}
	}
}
