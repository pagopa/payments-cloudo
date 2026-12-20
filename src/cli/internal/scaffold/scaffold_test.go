package scaffold

import (
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"
)

func TestCreateWritesThreeFiles(t *testing.T) {
	dir := t.TempDir()
	files, err := Create(Options{Name: "restart-api", Type: "bash", Kind: "alert", Dir: dir})
	if err != nil {
		t.Fatal(err)
	}
	if len(files) != 3 {
		t.Fatalf("files: %v", files)
	}
	schema, _ := os.ReadFile(filepath.Join(dir, "restart-api.schema.yaml"))
	if !strings.Contains(string(schema), "runbook: restart-api.sh") {
		t.Fatalf("schema missing runbook: %s", schema)
	}
	if !regexp.MustCompile(`id: [0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}`).Match(schema) {
		t.Fatalf("schema id is not a v4 uuid: %s", schema)
	}
	info, err := os.Stat(filepath.Join(dir, "restart-api.sh"))
	if err != nil || info.Mode().Perm()&0o100 == 0 {
		t.Fatalf("script must be executable: %v %v", info, err)
	}
}

func TestCreateRefusesToOverwrite(t *testing.T) {
	dir := t.TempDir()
	o := Options{Name: "x", Type: "python", Kind: "manual", Dir: dir}
	if _, err := Create(o); err != nil {
		t.Fatal(err)
	}
	if _, err := Create(o); err == nil {
		t.Fatal("expected an error on existing files")
	}
	o.Force = true
	if _, err := Create(o); err != nil {
		t.Fatalf("--force must overwrite: %v", err)
	}
}

func TestCreateValidatesInput(t *testing.T) {
	if _, err := Create(Options{Name: "Bad Name", Type: "bash", Kind: "alert", Dir: t.TempDir()}); err == nil {
		t.Fatal("invalid name accepted")
	}
	if _, err := Create(Options{Name: "ok", Type: "ruby", Kind: "alert", Dir: t.TempDir()}); err == nil {
		t.Fatal("invalid type accepted")
	}
}
