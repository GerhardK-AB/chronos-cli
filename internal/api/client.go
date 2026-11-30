package api

import (
	"bytes"
	"context"
	"crypto/rand"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strconv"
	"strings"
	"time"
)

var ErrAuth = errors.New("not signed in: run `chronos login`")

type Client struct {
	Base    string
	HTTP    *http.Client
	Cookies []*http.Cookie
	Refresh func(context.Context) ([]*http.Cookie, error)
	Sleep   func(time.Duration)
}

type Error struct {
	Status        int             `json:"status"`
	Title         string          `json:"title,omitempty"`
	Detail        string          `json:"detail,omitempty"`
	Errors        json.RawMessage `json:"errors,omitempty"`
	CorrelationID string          `json:"correlationId,omitempty"`
}

func (e *Error) Error() string {
	msg := fmt.Sprintf("HTTP %d", e.Status)
	if e.Title != "" {
		msg += ": " + e.Title
	}
	if e.Detail != "" {
		msg += " " + e.Detail
	}
	if len(e.Errors) > 0 {
		msg += " " + string(e.Errors)
	}
	if e.CorrelationID != "" {
		msg += " (correlation " + e.CorrelationID + ")"
	}
	return msg
}

func (c *Client) Do(ctx context.Context, method, path string, body any) ([]byte, error) {
	var payload []byte
	if body != nil {
		var err error
		if payload, err = json.Marshal(body); err != nil {
			return nil, err
		}
	}
	key := ""
	if method != http.MethodGet && method != http.MethodHead {
		key = newKey()
	}
	refreshed, throttled := false, false
	for {
		status, header, data, err := c.send(ctx, method, path, payload, key)
		if err != nil {
			return nil, err
		}
		switch {
		case status == http.StatusUnauthorized && !refreshed && c.Refresh != nil:
			refreshed = true
			cookies, err := c.Refresh(ctx)
			if err != nil {
				return nil, fmt.Errorf("%w (%v)", ErrAuth, err)
			}
			c.Cookies = cookies
			continue
		case status == http.StatusUnauthorized:
			return nil, ErrAuth
		case status == http.StatusTooManyRequests && !throttled:
			throttled = true
			c.sleep(retryAfter(header.Get("Retry-After")))
			continue
		case status >= 300:
			e := &Error{Status: status}
			if json.Unmarshal(data, e) != nil || e.Status == 0 {
				e.Status, e.Detail = status, strings.TrimSpace(string(data))
			}
			return nil, e
		}
		return data, nil
	}
}

func (c *Client) send(ctx context.Context, method, path string, payload []byte, key string) (int, http.Header, []byte, error) {
	var rd io.Reader
	if payload != nil {
		rd = bytes.NewReader(payload)
	}
	req, err := http.NewRequestWithContext(ctx, method, c.url(path), rd)
	if err != nil {
		return 0, nil, nil, err
	}
	req.Header.Set("Accept", "application/json")
	if payload != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	if key != "" {
		req.Header.Set("Idempotency-Key", key)
	}
	for _, ck := range c.Cookies {
		req.AddCookie(&http.Cookie{Name: ck.Name, Value: ck.Value})
	}
	hc := c.HTTP
	if hc == nil {
		hc = &http.Client{Timeout: 60 * time.Second, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
	}
	resp, err := hc.Do(req)
	if err != nil {
		return 0, nil, nil, err
	}
	defer resp.Body.Close()
	data, err := io.ReadAll(io.LimitReader(resp.Body, 64<<20))
	return resp.StatusCode, resp.Header, data, err
}

func (c *Client) url(path string) string {
	if !strings.HasPrefix(path, "/") {
		path = "/" + path
	}
	if !strings.HasPrefix(path, "/api/") {
		path = "/api/v1" + path
	}
	return strings.TrimRight(c.Base, "/") + path
}

func (c *Client) sleep(d time.Duration) {
	if c.Sleep != nil {
		c.Sleep(d)
		return
	}
	time.Sleep(d)
}

func retryAfter(v string) time.Duration {
	n, err := strconv.Atoi(strings.TrimSpace(v))
	if err != nil || n < 1 {
		return 2 * time.Second
	}
	return time.Duration(min(n, 30)) * time.Second
}

func newKey() string {
	b := make([]byte, 16)
	_, _ = rand.Read(b)
	b[6] = b[6]&0x0f | 0x40
	b[8] = b[8]&0x3f | 0x80
	return fmt.Sprintf("%x-%x-%x-%x-%x", b[0:4], b[4:6], b[6:8], b[8:10], b[10:])
}
