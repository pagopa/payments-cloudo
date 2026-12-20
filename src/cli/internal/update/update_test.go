package update

import (
	"context"
	"net/http"
	"net/http/httptest"
	"testing"
)

func TestNewer(t *testing.T) {
	cases := []struct {
		cur, cand string
		want      bool
	}{
		{"1.0.0", "1.0.1", true},
		{"v1.2.0", "1.10.0", true},
		{"1.2.0", "1.2.0", false},
		{"1.3.0", "1.2.9", false},
		{"dev", "9.9.9", false},
		{"1.0.0-rc1", "1.0.0", false},
	}
	for _, c := range cases {
		if got := Newer(c.cur, c.cand); got != c.want {
			t.Errorf("Newer(%q,%q)=%v want %v", c.cur, c.cand, got, c.want)
		}
	}
}

func TestLatestPicksHighestCliRelease(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		_, _ = w.Write([]byte(`[
			{"tag_name":"worker-v9.0.0","html_url":"u0"},
			{"tag_name":"cli-v1.2.0","html_url":"u1"},
			{"tag_name":"cli-v1.10.0","html_url":"u2"},
			{"tag_name":"cli-v2.0.0","html_url":"u3","prerelease":true},
			{"tag_name":"cli-v3.0.0","html_url":"u4","draft":true}
		]`))
	}))
	defer srv.Close()

	rel, err := Latest(context.Background(), srv.Client(), srv.URL)
	if err != nil {
		t.Fatal(err)
	}
	if rel.Version != "1.10.0" || rel.URL != "u2" {
		t.Fatalf("unexpected release: %+v", rel)
	}
}
