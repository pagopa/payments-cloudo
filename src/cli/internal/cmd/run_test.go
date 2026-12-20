package cmd

import (
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestBuildDockerArgsMinimal(t *testing.T) {
	got := strings.Join(buildDockerArgs(runOptions{
		Image:  "img:1",
		Script: "/work/rb/check.sh",
	}), " ")

	want := "run --rm -i --mount type=bind,source=/work/rb,target=/runbook/script,readonly " +
		"--entrypoint python img:1 -m core.localrun --script /runbook/script/check.sh"
	if got != want {
		t.Fatalf("\n got: %s\nwant: %s", got, want)
	}
}

func TestBuildDockerArgsFull(t *testing.T) {
	got := strings.Join(buildDockerArgs(runOptions{
		Image:      "img:1",
		Script:     "/work/rb/check.py",
		Payload:    "/work/p.json",
		Args:       "--ns pay",
		HasArgs:    true,
		Env:        []string{"A=1"},
		Azure:      true,
		Home:       "/home/me",
		Kubeconfig: "/home/me/.kube/config",
		DryRun:     true,
	}), " ")

	for _, part := range []string{
		"source=/work/p.json,target=/runbook/payload.json,readonly",
		"source=/home/me/.azure,target=/root/.azure ",
		"source=/home/me/.kube/config,target=/runbook/kubeconfig,readonly",
		"-e KUBECONFIG=/runbook/kubeconfig",
		"-e CLOUDO_DRY_RUN=1",
		"-e A=1",
		"--payload /runbook/payload.json",
		"--args --ns pay",
	} {
		if !strings.Contains(got, part) {
			t.Errorf("missing %q in:\n%s", part, got)
		}
	}
	if strings.Contains(got, "target=/root/.azure,readonly") {
		t.Errorf("~/.azure must be read-write:\n%s", got)
	}
}

func TestEnvPreviewMirrorsWorkerMapping(t *testing.T) {
	p := filepath.Join(t.TempDir(), "p.json")
	body := `{"monitor_condition":"Fired","resource_info":{"resource_rg":"rg","aks_namespace":"pay","aks_horizontalpodautoscaler":"h","ignored":"x"}}`
	if err := os.WriteFile(p, []byte(body), 0o600); err != nil {
		t.Fatal(err)
	}
	got := map[string]string{}
	for _, kv := range envPreview(p) {
		got[kv[0]] = kv[1]
	}
	want := map[string]string{"MONITOR_CONDITION": "Fired", "RESOURCE_RG": "rg", "AKS_NAMESPACE": "pay", "AKS_HPA": "h"}
	if len(got) != len(want) {
		t.Fatalf("got %v want %v", got, want)
	}
	for k, v := range want {
		if got[k] != v {
			t.Errorf("%s=%q want %q", k, got[k], v)
		}
	}
	if envPreview("") != nil || envPreview(filepath.Join(t.TempDir(), "missing.json")) != nil {
		t.Fatal("missing payloads must yield no preview")
	}
}
