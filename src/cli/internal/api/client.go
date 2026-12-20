// Package api is the HTTP client for the ClouDO orchestrator.
package api

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/url"
	"strings"
	"time"
	_ "time/tzdata" // the partition key uses Rome time: don't depend on the host tz database (Windows)

	"github.com/pagopa/payments-cloudo/src/cli/internal/config"
)

// Client talks to one orchestrator with a personal API token (header x-cloudo-key).
type Client struct {
	BaseURL string
	Token   string
	HTTP    *http.Client
}

// ErrNotLoggedIn is returned when the profile has no URL or token.
var ErrNotLoggedIn = errors.New("not logged in: run `cloudo login --url <orchestrator> --token cloudo_...`")

// New builds a client from a resolved profile.
func New(cfg *config.Config) (*Client, error) {
	if cfg == nil || cfg.URL == "" || cfg.Token == "" {
		return nil, ErrNotLoggedIn
	}
	return &Client{BaseURL: cfg.URL, Token: cfg.Token, HTTP: &http.Client{Timeout: 30 * time.Second}}, nil
}

// APIError is a non-2xx answer; Message is the server's "error" field when present.
type APIError struct {
	Status  int
	Message string
}

func (e *APIError) Error() string {
	if e.Message != "" {
		return fmt.Sprintf("%s (HTTP %d)", e.Message, e.Status)
	}
	return fmt.Sprintf("HTTP %d", e.Status)
}

func (c *Client) do(ctx context.Context, method, path string, in, out any) error {
	var body io.Reader
	if in != nil {
		data, err := json.Marshal(in)
		if err != nil {
			return err
		}
		body = bytes.NewReader(data)
	}
	req, err := http.NewRequestWithContext(ctx, method, c.BaseURL+path, body)
	if err != nil {
		return err
	}
	req.Header.Set("x-cloudo-key", c.Token)
	req.Header.Set("Accept", "application/json")
	req.Header.Set("User-Agent", "cloudo-cli")
	if in != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := c.HTTP.Do(req)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	data, _ := io.ReadAll(io.LimitReader(resp.Body, 32<<20))
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		var e struct {
			Error   string `json:"error"`
			Message string `json:"message"`
		}
		_ = json.Unmarshal(data, &e)
		msg := e.Error
		if msg == "" {
			msg = e.Message
		}
		if msg == "" && resp.StatusCode == http.StatusNotFound && strings.Contains(path, "/dev/") {
			msg = "dev test runs are disabled on this orchestrator (FEATURE_DEV is not true)"
		}
		return &APIError{Status: resp.StatusCode, Message: msg}
	}
	if out == nil || len(data) == 0 {
		return nil
	}
	return json.Unmarshal(data, out)
}

// TestRunRequest is the body of POST /api/dev/testrun.
type TestRunRequest struct {
	Script     string          `json:"script,omitempty"`
	ScriptRef  string          `json:"scriptRef,omitempty"`
	Branch     string          `json:"branch,omitempty"`
	Label      string          `json:"label,omitempty"`
	Args       string          `json:"args,omitempty"`
	Capability string          `json:"capability"`
	ScriptType string          `json:"scriptType,omitempty"`
	Body       json.RawMessage `json:"body,omitempty"`
}

// TestRunResponse is what the orchestrator answers when it schedules the run.
type TestRunResponse struct {
	Status     string `json:"status"`
	ExecID     string `json:"exec_id"`
	Script     string `json:"script"`
	Capability string `json:"capability"`
	Queue      string `json:"queue"`
}

// TestRun schedules a dev test run on a worker with the given capability.
func (c *Client) TestRun(ctx context.Context, r TestRunRequest) (*TestRunResponse, error) {
	var out TestRunResponse
	if err := c.do(ctx, http.MethodPost, "/api/dev/testrun", r, &out); err != nil {
		return nil, err
	}
	return &out, nil
}

// Execution is the latest known state of an execution.
type Execution struct {
	ExecID      string `json:"ExecId"`
	Status      string `json:"Status"`
	Log         string `json:"Log"`
	Runbook     string `json:"Runbook"`
	Worker      string `json:"Worker"`
	RequestedAt string `json:"RequestedAt"`
}

// Execution returns the latest row of an execution, or nil if it is not (yet) there.
func (c *Client) Execution(ctx context.Context, partitionKey, execID string) (*Execution, error) {
	q := url.Values{}
	q.Set("partitionKey", partitionKey)
	q.Set("execId", execID)
	q.Set("latestOnly", "true")
	q.Set("includeLogContent", "true")
	q.Set("limit", "1")
	var out struct {
		Items []Execution `json:"items"`
	}
	if err := c.do(ctx, http.MethodGet, "/api/logs/query?"+q.Encode(), nil, &out); err != nil {
		return nil, err
	}
	if len(out.Items) == 0 {
		return nil, nil
	}
	return &out.Items[0], nil
}

// IsTerminal reports whether a status is final (the worker will not report anything else).
func IsTerminal(status string) bool {
	switch strings.ToLower(strings.TrimSpace(status)) {
	case "", "accepted", "pending", "running", "queued":
		return false
	}
	return true
}

// Succeeded reports whether a final status is a success.
func Succeeded(status string) bool {
	s := strings.ToLower(strings.TrimSpace(status))
	return s == "succeeded" || s == "completed"
}

// PartitionKey is the executions table partition for a day: YYYYMMDD in Rome time.
func PartitionKey(t time.Time) string {
	loc, err := time.LoadLocation("Europe/Rome")
	if err != nil {
		loc = time.UTC
	}
	return t.In(loc).Format("20060102")
}
