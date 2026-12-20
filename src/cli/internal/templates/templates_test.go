package templates

import (
	"bytes"
	"os"
	"path/filepath"
	"testing"
)

// The embedded templates must match examples/runbooks/templates, the source of truth.
func TestEmbeddedTemplatesMatchRepoExamples(t *testing.T) {
	src := filepath.Join("..", "..", "..", "..", "examples", "runbooks", "templates")
	entries, err := os.ReadDir(src)
	if err != nil {
		t.Skipf("examples not available: %v", err)
	}
	for _, e := range entries {
		want, err := os.ReadFile(filepath.Join(src, e.Name()))
		if err != nil {
			t.Fatal(err)
		}
		got, err := FS.ReadFile(e.Name())
		if err != nil {
			t.Errorf("%s is not embedded: copy it into internal/templates", e.Name())
			continue
		}
		if !bytes.Equal(got, want) {
			t.Errorf("%s differs from examples/runbooks/templates: re-copy it", e.Name())
		}
	}
}

func TestName(t *testing.T) {
	for _, st := range []string{"bash", "python"} {
		for _, k := range []string{"alert", "manual"} {
			n := Name(st, k)
			if n == "" {
				t.Fatalf("no template for %s/%s", st, k)
			}
			if _, err := FS.ReadFile(n); err != nil {
				t.Fatalf("%s not embedded: %v", n, err)
			}
		}
	}
	if Name("ruby", "alert") != "" {
		t.Fatal("unknown type must not resolve")
	}
}
