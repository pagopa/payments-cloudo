package api

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"

	"github.com/pagopa/payments-cloudo/src/cli/internal/config"
)

func newTestClient(t *testing.T, h http.HandlerFunc) *Client {
	t.Helper()
	srv := httptest.NewServer(h)
	t.Cleanup(srv.Close)
	c, err := New(&config.Config{URL: srv.URL, Token: "cloudo_test"})
	if err != nil {
		t.Fatal(err)
	}
	return c
}

func TestNewRequiresLogin(t *testing.T) {
	if _, err := New(&config.Config{URL: "https://x"}); !errors.Is(err, ErrNotLoggedIn) {
		t.Fatalf("got %v", err)
	}
}

func TestTestRunSendsAuthAndBody(t *testing.T) {
	var got TestRunRequest
	c := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost || r.URL.Path != "/api/dev/testrun" {
			t.Errorf("unexpected %s %s", r.Method, r.URL.Path)
		}
		if r.Header.Get("x-cloudo-key") != "cloudo_test" {
			t.Errorf("token header missing")
		}
		_ = json.NewDecoder(r.Body).Decode(&got)
		w.WriteHeader(http.StatusAccepted)
		_, _ = w.Write([]byte(`{"status":"accepted","exec_id":"abc","queue":"q1"}`))
	})

	resp, err := c.TestRun(context.Background(), TestRunRequest{
		Script: "echo hi", Capability: "generic", ScriptType: "bash", Body: json.RawMessage(`{"source":"x"}`),
	})
	if err != nil {
		t.Fatal(err)
	}
	if resp.ExecID != "abc" || resp.Queue != "q1" {
		t.Fatalf("resp: %+v", resp)
	}
	if got.Script != "echo hi" || got.Capability != "generic" || string(got.Body) != `{"source":"x"}` {
		t.Fatalf("body sent: %+v", got)
	}
}

func TestDevDisabledGivesAClearError(t *testing.T) {
	c := newTestClient(t, func(w http.ResponseWriter, _ *http.Request) {
		http.Error(w, "Not found", http.StatusNotFound)
	})
	_, err := c.TestRun(context.Background(), TestRunRequest{Script: "x", Capability: "g"})
	var ae *APIError
	if !errors.As(err, &ae) || ae.Status != 404 || ae.Message == "" {
		t.Fatalf("got %v", err)
	}
}

func TestServerErrorMessageIsSurfaced(t *testing.T) {
	c := newTestClient(t, func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(http.StatusForbidden)
		_, _ = w.Write([]byte(`{"error":"Unauthorized: Viewer cannot run scripts"}`))
	})
	_, err := c.TestRun(context.Background(), TestRunRequest{Script: "x", Capability: "g"})
	if err == nil || err.Error() != "Unauthorized: Viewer cannot run scripts (HTTP 403)" {
		t.Fatalf("got %v", err)
	}
}

func TestExecutionQueryAndEmpty(t *testing.T) {
	calls := 0
	c := newTestClient(t, func(w http.ResponseWriter, r *http.Request) {
		calls++
		q := r.URL.Query()
		if q.Get("partitionKey") != "20261220" || q.Get("execId") != "e1" || q.Get("includeLogContent") != "true" {
			t.Errorf("query: %v", q)
		}
		if calls == 1 {
			_, _ = w.Write([]byte(`{"items":[]}`))
			return
		}
		_, _ = w.Write([]byte(`{"items":[{"ExecId":"e1","Status":"running","Log":"hello"}]}`))
	})
	ex, err := c.Execution(context.Background(), "20261220", "e1")
	if err != nil || ex != nil {
		t.Fatalf("empty: %v %v", ex, err)
	}
	ex, err = c.Execution(context.Background(), "20261220", "e1")
	if err != nil || ex.Status != "running" || ex.Log != "hello" {
		t.Fatalf("got %+v %v", ex, err)
	}
}

func TestStatuses(t *testing.T) {
	for _, s := range []string{"accepted", "pending", "running", "", "Running"} {
		if IsTerminal(s) {
			t.Errorf("%q must not be terminal", s)
		}
	}
	for _, s := range []string{"succeeded", "failed", "error", "stopped", "skipped"} {
		if !IsTerminal(s) {
			t.Errorf("%q must be terminal", s)
		}
	}
	if !Succeeded("Succeeded") || Succeeded("failed") {
		t.Fatal("Succeeded misclassifies")
	}
}

func TestPartitionKeyUsesRomeTime(t *testing.T) {
	// 23:30 UTC on Dec 19 is already Dec 20 in Rome (UTC+1).
	got := PartitionKey(time.Date(2026, 12, 19, 23, 30, 0, 0, time.UTC))
	if got != "20261220" {
		t.Fatalf("got %s", got)
	}
}
