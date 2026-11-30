package main

import (
	"bytes"
	"context"
	"strings"
	"testing"
	"time"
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
