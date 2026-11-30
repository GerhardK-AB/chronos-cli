package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/GerhardK-AB/chronos-cli/internal/session"
)

func TestMonday(t *testing.T) {
	for in, want := range map[string]string{
		"2026-11-30": "2026-11-30",
		"2026-12-02": "2026-11-30",
		"2026-12-06": "2026-11-30",
		"2026-12-07": "2026-12-07",
	} {
		d, _ := time.Parse(time.DateOnly, in)
		if got := monday(d); got != want {
			t.Errorf("monday(%s) = %s, want %s", in, got, want)
		}
	}
}

func TestRangeFlagsWeek(t *testing.T) {
	from, to, err := rangeFlags("x", []string{"--week", "2026-12-03"})
	if err != nil || from != "2026-11-30" || to != "2026-12-06" {
		t.Fatalf("%s %s %v", from, to, err)
	}
	if _, _, err := rangeFlags("x", []string{"--from", "2026-12-01"}); err == nil {
		t.Fatal("want an error for --from without --to")
	}
}

func TestReadInputsRejectsUnknownFields(t *testing.T) {
	if _, err := readInputs(strings.NewReader(`{"projectId":"p","date":"2026-11-30","hours":1,"note":"typo"}`)); err == nil {
		t.Fatal("want an error for an unknown field")
	}
	list, err := readInputs(strings.NewReader(`{"projectId":"p","date":"2026-11-30","hours":1}`))
	if err != nil || len(list) != 1 {
		t.Fatalf("%v %v", list, err)
	}
}

func TestAddDryRunNeedsNoSession(t *testing.T) {
	var out, errOut bytes.Buffer
	in := strings.NewReader(`[{"projectId":"p","taskId":"t","date":"2026-11-30","hours":1.5,"notes":"n","workLocation":"Home Office"}]`)
	code := run(context.Background(), []string{"add", "--dry-run"}, in, &out, &errOut)
	if code != 0 || !strings.Contains(out.String(), `"durationSeconds": 5400`) {
		t.Fatalf("code %d out %s err %s", code, out.String(), errOut.String())
	}
}

func TestUnknownEnvIsUsageError(t *testing.T) {
	var out, errOut bytes.Buffer
	if code := run(context.Background(), []string{"--env", "prod", "status"}, nil, &out, &errOut); code != 2 {
		t.Fatalf("code %d", code)
	}
}

type memStore struct{ s *session.Session }

func (m *memStore) Load(string) (session.Session, error) {
	if m.s == nil {
		return session.Session{}, session.ErrNone
	}
	return *m.s, nil
}
func (m *memStore) Save(_ string, s session.Session) error { m.s = &s; return nil }
func (m *memStore) Delete(string) error                    { m.s = nil; return nil }

func TestAddSkipsEntriesAlreadyInChronos(t *testing.T) {
	var posted []string
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.Method == "GET" && r.URL.Path == "/api/v1/entries":
			if r.URL.Query().Get("from") != "2026-11-30" || r.URL.Query().Get("to") != "2026-12-01" {
				t.Errorf("range %s", r.URL.RawQuery)
			}
			w.Write([]byte(`{"items":[
				{"date":"2026-11-30","projectId":"p","taskId":"t","durationSeconds":900,"notes":"Stand-up "},
				{"date":"2026-11-30","projectId":"p","taskId":"t","durationSeconds":3600,"notes":"Gone","deletedAt":"2026-11-30T10:00:00Z"}
			],"nextCursor":null}`))
		case r.Method == "POST" && r.URL.Path == "/api/v1/entries":
			body, _ := io.ReadAll(r.Body)
			posted = append(posted, string(body))
			w.Write([]byte(`{"id":"new"}`))
		default:
			t.Errorf("unexpected %s %s", r.Method, r.URL)
		}
	}))
	defer srv.Close()

	in := `[
		{"projectId":"p","taskId":"t","date":"2026-11-30","hours":0.25,"notes":"Stand-up","workLocation":"Client Office"},
		{"projectId":"p","taskId":"t","date":"2026-11-30","hours":0.25,"notes":"Stand-up","workLocation":"Client Office"},
		{"projectId":"p","taskId":"t","date":"2026-11-30","hours":1,"notes":"Gone","workLocation":"Client Office"},
		{"projectId":"p","taskId":"t","date":"2026-12-01","hours":2,"notes":"New","workLocation":"AB Office"}
	]`
	var out bytes.Buffer
	a := &app{env: "test", base: srv.URL, store: &memStore{s: &session.Session{}}, stdin: strings.NewReader(in), stdout: &out}
	if err := a.add(context.Background(), nil); err != nil {
		t.Fatal(err)
	}
	if len(posted) != 3 {
		t.Fatalf("posted %d entries: %v", len(posted), posted)
	}
	if !strings.Contains(out.String(), `"skipped": "already in Chronos"`) || strings.Count(out.String(), "skipped") != 1 {
		t.Fatalf("output %s", out.String())
	}
}

func TestAddRejectsEmptyList(t *testing.T) {
	a := &app{stdin: strings.NewReader(`[]`), stdout: io.Discard}
	var ue usageError
	if err := a.add(context.Background(), nil); !errors.As(err, &ue) {
		t.Fatalf("got %v", err)
	}
}
