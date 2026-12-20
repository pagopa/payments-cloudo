package cmd

import (
	"bytes"
	"context"
	"fmt"
	"net/http"
	"net/http/httptest"
	"strings"
	"sync/atomic"
	"testing"
	"time"

	"github.com/pagopa/payments-cloudo/src/cli/internal/api"
	"github.com/pagopa/payments-cloudo/src/cli/internal/config"
	"github.com/pagopa/payments-cloudo/src/cli/internal/ui"
)

func testClient(t *testing.T, h http.HandlerFunc) *api.Client {
	t.Helper()
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	c, err := api.New(&config.Config{URL: srv.URL, Token: "t"})
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func fastPoll(t *testing.T) {
	t.Helper()
	old := pollInterval
	pollInterval = 5 * time.Millisecond
	t.Cleanup(func() { pollInterval = old })
}

func TestFollowStreamsGrowingLogUntilFinal(t *testing.T) {
	fastPoll(t)
	var n int32
	steps := []string{
		`{"items":[]}`, // not there yet
		`{"items":[{"Status":"running","Log":"line1\n"}]}`,
		`{"items":[{"Status":"running","Log":"line1\nline2\n"}]}`,
		`{"items":[{"Status":"succeeded","Log":"line1\nline2\nline3\n"}]}`,
	}
	c := testClient(t, func(w http.ResponseWriter, _ *http.Request) {
		i := int(atomic.AddInt32(&n, 1)) - 1
		if i >= len(steps) {
			i = len(steps) - 1
		}
		fmt.Fprint(w, steps[i])
	})

	var out, errOut bytes.Buffer
	status, err := follow(context.Background(), c, ui.Plain(&errOut), &out, "e1", []string{"20261220"}, true)
	if err != nil {
		t.Fatal(err)
	}
	if status != "succeeded" {
		t.Fatalf("status %q", status)
	}
	if out.String() != "line1\nline2\nline3\n" {
		t.Fatalf("each line must be printed once, in order: %q", out.String())
	}
	if !strings.Contains(errOut.String(), "waiting for the execution") || !strings.Contains(errOut.String(), "status: succeeded") {
		t.Fatalf("progress messages missing: %s", errOut.String())
	}
}

func TestFollowSkipsInternalNoteOfAcceptedRows(t *testing.T) {
	fastPoll(t)
	var n int32
	steps := []string{
		`{"items":[{"Status":"accepted","Log":"{\"status\": \"accepted\"}"}]}`,
		`{"items":[{"Status":"succeeded","Log":"real output\n"}]}`,
	}
	c := testClient(t, func(w http.ResponseWriter, _ *http.Request) {
		i := int(atomic.AddInt32(&n, 1)) - 1
		if i >= len(steps) {
			i = len(steps) - 1
		}
		fmt.Fprint(w, steps[i])
	})
	var out bytes.Buffer
	if _, err := follow(context.Background(), c, ui.Plain(&bytes.Buffer{}), &out, "e1", []string{"20261220"}, true); err != nil {
		t.Fatal(err)
	}
	if out.String() != "real output\n" {
		t.Fatalf("got %q", out.String())
	}
}

func TestFollowSearchesNextPartition(t *testing.T) {
	fastPoll(t)
	c := testClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Query().Get("partitionKey") == "20261219" {
			fmt.Fprint(w, `{"items":[{"Status":"failed","Log":"boom"}]}`)
			return
		}
		fmt.Fprint(w, `{"items":[]}`)
	})
	var out bytes.Buffer
	status, err := follow(context.Background(), c, ui.Plain(&bytes.Buffer{}), &out, "e1", []string{"20261220", "20261219"}, false)
	if err != nil || status != "failed" || out.String() != "boom\n" {
		t.Fatalf("status=%q out=%q err=%v", status, out.String(), err)
	}
}

func TestFollowOnceReportsMissingExecution(t *testing.T) {
	c := testClient(t, func(w http.ResponseWriter, _ *http.Request) { fmt.Fprint(w, `{"items":[]}`) })
	_, err := follow(context.Background(), c, ui.Plain(&bytes.Buffer{}), &bytes.Buffer{}, "nope", []string{"20261220"}, false)
	if err == nil || !strings.Contains(err.Error(), "not found") {
		t.Fatalf("got %v", err)
	}
}

func TestFollowStopsWhenContextEnds(t *testing.T) {
	fastPoll(t)
	c := testClient(t, func(w http.ResponseWriter, _ *http.Request) {
		fmt.Fprint(w, `{"items":[{"Status":"running","Log":"x"}]}`)
	})
	ctx, cancel := context.WithTimeout(context.Background(), 40*time.Millisecond)
	defer cancel()
	_, err := follow(ctx, c, ui.Plain(&bytes.Buffer{}), &bytes.Buffer{}, "e1", []string{"20261220"}, true)
	if err == nil {
		t.Fatal("expected the context error")
	}
}

func TestEmitNewLogReplacedFinalLogIsPrintedInFull(t *testing.T) {
	var out bytes.Buffer
	got := emitNewLog(&out, "partial", "completely different final", true)
	if got != "completely different final" || !strings.Contains(out.String(), "--- final log ---") {
		t.Fatalf("got %q / %q", got, out.String())
	}
}

func TestScriptTypeFor(t *testing.T) {
	cases := map[string]string{"a.py": "python", "a.PY": "python", "a.sh": "bash", "a": "bash"}
	for path, want := range cases {
		if got := scriptTypeFor(path, ""); got != want {
			t.Errorf("%s: %s want %s", path, got, want)
		}
	}
	if scriptTypeFor("a.sh", "Python") != "python" {
		t.Error("explicit --type wins")
	}
}
