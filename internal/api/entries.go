package api

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"math"
	"net/url"
	"slices"
	"strings"
	"time"
)

type EntryInput struct {
	ProjectID       string   `json:"projectId"`
	TaskID          string   `json:"taskId,omitempty"`
	Date            string   `json:"date"`
	Hours           *float64 `json:"hours,omitempty"`
	DurationSeconds int      `json:"durationSeconds,omitempty"`
	Notes           string   `json:"notes,omitempty"`
	WorkLocation    string   `json:"workLocation,omitempty"`
}

type NewEntry struct {
	ProjectID       string `json:"projectId"`
	TaskID          string `json:"taskId,omitempty"`
	Date            string `json:"date"`
	DurationSeconds int    `json:"durationSeconds"`
	Notes           string `json:"notes"`
	WorkLocation    string `json:"workLocation,omitempty"`
}

var WorkLocations = []string{"AB Office", "Client Office", "Home Office"}

func (in EntryInput) Normalize() (NewEntry, error) {
	if in.ProjectID == "" {
		return NewEntry{}, errors.New("projectId is required")
	}
	if !slices.Contains(WorkLocations, in.WorkLocation) {
		return NewEntry{}, fmt.Errorf("workLocation %q must be one of %q", in.WorkLocation, WorkLocations)
	}
	if strings.TrimSpace(in.Notes) == "" {
		return NewEntry{}, errors.New("notes are required")
	}
	if _, err := time.Parse(time.DateOnly, in.Date); err != nil {
		return NewEntry{}, fmt.Errorf("date %q is not YYYY-MM-DD", in.Date)
	}
	secs := in.DurationSeconds
	if in.Hours != nil {
		if secs != 0 {
			return NewEntry{}, errors.New("give hours or durationSeconds, not both")
		}
		secs = int(math.Round(*in.Hours * 3600))
	}
	if secs <= 0 {
		return NewEntry{}, errors.New("hours must be more than 0")
	}
	return NewEntry{ProjectID: in.ProjectID, TaskID: in.TaskID, Date: in.Date, DurationSeconds: secs, Notes: in.Notes, WorkLocation: in.WorkLocation}, nil
}

func (c *Client) Entries(ctx context.Context, from, to string) ([]json.RawMessage, error) {
	var all []json.RawMessage
	seen := map[string]bool{}
	cursor := ""
	for {
		q := url.Values{"from": {from}, "to": {to}}
		if cursor != "" {
			q.Set("cursor", cursor)
		}
		data, err := c.Do(ctx, "GET", "/entries?"+q.Encode(), nil)
		if err != nil {
			return nil, err
		}
		var page struct {
			Items      []json.RawMessage `json:"items"`
			NextCursor *string           `json:"nextCursor"`
		}
		if err := json.Unmarshal(data, &page); err != nil {
			return nil, fmt.Errorf("read entries: %w", err)
		}
		all = append(all, page.Items...)
		if page.NextCursor == nil || *page.NextCursor == "" {
			return all, nil
		}
		cursor = *page.NextCursor
		if seen[cursor] || len(seen) >= 99 {
			return nil, errors.New("the entry list did not end")
		}
		seen[cursor] = true
	}
}
