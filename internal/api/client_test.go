package api

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

func TestRefreshOn401KeepsIdempotencyKey(t *testing.T) {
	var keys []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		keys = append(keys, r.Header.Get("Idempotency-Key"))
		if c, err := r.Cookie("s"); err != nil || c.Value != "fresh" {
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		body, _ := io.ReadAll(r.Body)
		fmt.Fprintf(w, `{"echo":%s}`, body)
	}))
	defer srv.Close()

	refreshes := 0
	c := &Client{Base: srv.URL, Cookies: []*http.Cookie{{Name: "s", Value: "stale"}}, Refresh: func(context.Context) ([]*http.Cookie, error) {
		refreshes++
		return []*http.Cookie{{Name: "s", Value: "fresh"}}, nil
	}}
	got, err := c.Do(context.Background(), "POST", "/entries", map[string]int{"a": 1})
	if err != nil {
		t.Fatal(err)
	}
	if string(got) != `{"echo":{"a":1}}` {
		t.Fatalf("body %s", got)
	}
	if refreshes != 1 || len(keys) != 2 || keys[0] == "" || keys[0] != keys[1] {
		t.Fatalf("refreshes=%d keys=%v", refreshes, keys)
	}
}

func TestUnauthorizedWithoutRefreshIsErrAuth(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusUnauthorized)
	}))
	defer srv.Close()
	_, err := (&Client{Base: srv.URL}).Do(context.Background(), "GET", "/auth/me", nil)
	if !errors.Is(err, ErrAuth) {
		t.Fatalf("got %v", err)
	}
}

func TestRetriesOnceAfter429(t *testing.T) {
	calls := 0
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls++
		if calls == 1 {
			w.Header().Set("Retry-After", "7")
			w.WriteHeader(http.StatusTooManyRequests)
			return
		}
		w.Write([]byte(`{}`))
	}))
	defer srv.Close()
	var slept time.Duration
	c := &Client{Base: srv.URL, Sleep: func(d time.Duration) { slept = d }}
	if _, err := c.Do(context.Background(), "GET", "/x", nil); err != nil {
		t.Fatal(err)
	}
	if calls != 2 || slept != 7*time.Second {
		t.Fatalf("calls=%d slept=%v", calls, slept)
	}
}

func TestProblemDetailsBecomeError(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Type", "application/problem+json")
		w.WriteHeader(http.StatusBadRequest)
		w.Write([]byte(`{"title":"Validation failed.","status":400,"errors":{"date":["Week is locked."]},"correlationId":"C1"}`))
	}))
	defer srv.Close()
	_, err := (&Client{Base: srv.URL}).Do(context.Background(), "POST", "/entries", struct{}{})
	var e *Error
	if !errors.As(err, &e) || e.Status != 400 || e.CorrelationID != "C1" {
		t.Fatalf("got %v", err)
	}
	want := `HTTP 400: Validation failed. {"date":["Week is locked."]} (correlation C1)`
	if err.Error() != want {
		t.Fatalf("got %q", err.Error())
	}
}

func TestPathsGoBelowAPIv1(t *testing.T) {
	c := &Client{Base: "https://h/"}
	for in, want := range map[string]string{
		"/entries":        "https://h/api/v1/entries",
		"projects":        "https://h/api/v1/projects",
		"/api/v1/auth/me": "https://h/api/v1/auth/me",
	} {
		if got := c.url(in); got != want {
			t.Errorf("url(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestEntriesFollowsCursor(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Query().Get("cursor") {
		case "":
			w.Write([]byte(`{"items":[{"id":"a"}],"nextCursor":"c2"}`))
		case "c2":
			w.Write([]byte(`{"items":[{"id":"b"}],"nextCursor":null}`))
		}
	}))
	defer srv.Close()
	items, err := (&Client{Base: srv.URL}).Entries(context.Background(), "2026-11-30", "2026-12-06")
	if err != nil {
		t.Fatal(err)
	}
	if len(items) != 2 || string(items[1]) != `{"id":"b"}` {
		t.Fatalf("items %s", items)
	}
}

func TestEntriesStopsOnRepeatedCursor(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Write([]byte(`{"items":[],"nextCursor":"same"}`))
	}))
	defer srv.Close()
	if _, err := (&Client{Base: srv.URL}).Entries(context.Background(), "a", "b"); err == nil {
		t.Fatal("want an error")
	}
}

func TestNormalize(t *testing.T) {
	h := func(v float64) *float64 { return &v }
	ok := func(in EntryInput) EntryInput {
		in.ProjectID = "p"
		if in.Date == "" {
			in.Date = "2026-11-30"
		}
		if in.Notes == "" {
			in.Notes = "n"
		}
		if in.WorkLocation == "" {
			in.WorkLocation = "Home Office"
		}
		return in
	}
	cases := []struct {
		in      EntryInput
		secs    int
		wantErr bool
	}{
		{ok(EntryInput{Hours: h(0.25)}), 900, false},
		{ok(EntryInput{Hours: h(0.17)}), 612, false},
		{ok(EntryInput{DurationSeconds: 60}), 60, false},
		{ok(EntryInput{Hours: h(1), DurationSeconds: 60}), 0, true},
		{ok(EntryInput{Date: "30/11/2026", Hours: h(1)}), 0, true},
		{EntryInput{Date: "2026-11-30", Hours: h(1), Notes: "n", WorkLocation: "AB Office"}, 0, true},
		{ok(EntryInput{Hours: h(0)}), 0, true},
		{ok(EntryInput{Hours: h(1), WorkLocation: "Office"}), 0, true},
		{ok(EntryInput{Hours: h(1), Notes: "  "}), 0, true},
	}
	for i, tc := range cases {
		got, err := tc.in.Normalize()
		if (err != nil) != tc.wantErr || got.DurationSeconds != tc.secs {
			t.Errorf("case %d: got %+v, %v", i, got, err)
		}
	}
}
