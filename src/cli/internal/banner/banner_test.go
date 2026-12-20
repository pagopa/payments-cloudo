package banner

import (
	"bytes"
	"os"
	"strings"
	"testing"
)

func TestRenderPlainHasNoEscapesAndShowsVersion(t *testing.T) {
	out := Render("1.2.3", false)
	if strings.Contains(out, "\033") {
		t.Fatalf("plain banner must not contain escape codes: %q", out)
	}
	if !strings.Contains(out, "cloudo 1.2.3") || !strings.Contains(out, `.' ___  |[  |`) {
		t.Fatalf("unexpected banner:\n%s", out)
	}
}

func TestRenderColor(t *testing.T) {
	out := Render("dev", true)
	if !strings.HasPrefix(out, yellow) || !strings.Contains(out, reset) {
		t.Fatalf("color codes missing: %q", out)
	}
}

func TestPrintHonoursNoColor(t *testing.T) {
	t.Setenv("NO_COLOR", "1")
	var buf bytes.Buffer
	Print(&buf, "9.9.9")
	if strings.Contains(buf.String(), "\033") {
		t.Fatal("NO_COLOR ignored")
	}
}

func TestDevNullIsNotATerminal(t *testing.T) {
	f, err := os.Open(os.DevNull)
	if err != nil {
		t.Skip(err)
	}
	defer f.Close()
	if IsTerminal(f) || Enabled(f) {
		t.Fatal("/dev/null must not count as an interactive terminal")
	}
}
