package main

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"maps"
	"net/http"
	"net/url"
	"os"
	"os/signal"
	"path/filepath"
	"runtime/debug"
	"slices"
	"strings"
	"time"

	"github.com/GerhardK-AB/chronos-cli/internal/api"
	"github.com/GerhardK-AB/chronos-cli/internal/browser"
	"github.com/GerhardK-AB/chronos-cli/internal/session"
)

var version = ""

func buildVersion() string {
	if version != "" {
		return version
	}
	if bi, ok := debug.ReadBuildInfo(); ok && bi.Main.Version != "" && bi.Main.Version != "(devel)" {
		return bi.Main.Version
	}
	return "dev"
}

var envs = map[string]string{
	"live": "https://chronos.agilebridge.co.za",
	"uat":  "https://chronos.uat.agilebridge.co.za",
}

const usage = `chronos — command-line client for Chronos timesheets

Usage: chronos [--env live|uat] <command> [flags]

  login [--timeout 5m] [--silent]
                                sign in with Microsoft in a browser window
                                (--silent: no window, reuse the saved Microsoft session)
  logout                        end the session on the server and delete the saved
                                cookie and the browser profile (Microsoft sign-in)
  status                        show the signed-in user (GET /auth/me)
  projects | tasks              list projects or tasks you can book to
  entries [--from D --to D | --week D]
                                list entries (default: this week)
  add [--dry-run] [--allow-duplicates] [--allow-future] [--allow-long-day]
                                create entries from JSON on stdin (object or array);
                                skips an entry that already exists with the same date,
                                project, task, duration and notes; refuses dates after
                                today and days over 16 hours unless allowed:
                                {"projectId","taskId","date","hours"|"durationSeconds","notes","workLocation"}
                                workLocation: "AB Office" | "Client Office" | "Home Office"
  update <id>                   PATCH an entry with JSON on stdin
  rm <id>                       delete an entry
  week [D]                      show the week that holds date D (default: today)
  submit --confirm [D]          submit the week that holds date D for approval
  ghosts [--from D --to D | --week D]
                                list calendar meeting suggestions
  api <METHOD> <path> [--data JSON|-] [--write]
                                send any request below /api/v1 (all methods
                                except GET and HEAD need --write)

Output is JSON on stdout. Exit codes: 0 ok, 1 error, 2 usage, 3 sign-in needed.
CHRONOS_ENV sets the default environment (live).
`

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt)
	defer stop()
	os.Exit(run(ctx, os.Args[1:], os.Stdin, os.Stdout, os.Stderr))
}

func run(ctx context.Context, args []string, stdin io.Reader, stdout, stderr io.Writer) int {
	global := flag.NewFlagSet("chronos", flag.ContinueOnError)
	global.SetOutput(stderr)
	global.Usage = func() { fmt.Fprint(stderr, usage) }
	env := global.String("env", envOr("CHRONOS_ENV", "live"), "")
	showVersion := global.Bool("version", false, "")
	if err := global.Parse(args); err != nil {
		return 2
	}
	if *showVersion {
		fmt.Fprintln(stdout, buildVersion())
		return 0
	}
	base, ok := envs[*env]
	if !ok {
		fmt.Fprintf(stderr, "unknown --env %q (live or uat)\n", *env)
		return 2
	}
	rest := global.Args()
	if len(rest) == 0 || rest[0] == "help" || rest[0] == "-h" {
		fmt.Fprint(stdout, usage)
		return 0
	}
	a := &app{env: *env, base: base, store: session.Keychain{}, stdin: stdin, stdout: stdout}
	err := a.dispatch(ctx, rest[0], rest[1:])
	var ue usageError
	switch {
	case err == nil:
		return 0
	case errors.As(err, &ue):
		fmt.Fprintln(stderr, err)
		return 2
	case errors.Is(err, api.ErrAuth):
		writeErr(stderr, err)
		return 3
	default:
		writeErr(stderr, err)
		return 1
	}
}

type usageError string

func (u usageError) Error() string { return string(u) + "\n\nRun `chronos help` for usage." }

type app struct {
	env, base string
	store     session.Store
	stdin     io.Reader
	stdout    io.Writer
	now       func() time.Time
}

const maxDaySeconds = 16 * 3600

func (a *app) today() string {
	if a.now != nil {
		return a.now().Format(time.DateOnly)
	}
	return time.Now().Format(time.DateOnly)
}

func (a *app) dispatch(ctx context.Context, cmd string, args []string) error {
	switch cmd {
	case "login":
		return a.login(ctx, args)
	case "logout":
		return a.logout(ctx)
	case "status":
		return a.get(ctx, "/auth/me")
	case "projects":
		return a.get(ctx, "/projects")
	case "tasks":
		return a.get(ctx, "/tasks")
	case "entries":
		return a.entries(ctx, args)
	case "add":
		return a.add(ctx, args)
	case "update":
		return a.update(ctx, args)
	case "rm":
		if len(args) != 1 || args[0] == "" {
			return usageError("rm needs one entry id")
		}
		return a.send(ctx, "DELETE", "/entries/"+url.PathEscape(args[0]), nil)
	case "week":
		d, err := dayArg(args)
		if err != nil {
			return err
		}
		return a.get(ctx, "/weeks/"+monday(d))
	case "submit":
		return a.submit(ctx, args)
	case "ghosts":
		from, to, err := rangeFlags("ghosts", args)
		if err != nil {
			return err
		}
		return a.get(ctx, "/calendar/ghosts?"+url.Values{"from": {from}, "to": {to}}.Encode())
	case "api":
		return a.raw(ctx, args)
	}
	return usageError("unknown command " + cmd)
}

func (a *app) profileDir() string {
	return filepath.Join(browser.ProfileRoot(), "browser-"+a.env)
}

func (a *app) legacyProfileDir() string {
	return filepath.Join(browser.ProfileRoot(), "profile-"+a.env)
}

func (a *app) logout(ctx context.Context) error {
	result := map[string]any{"serverSession": "not signed in"}
	if s, err := a.store.Load(a.env); err == nil {
		c := &api.Client{Base: a.base, Cookies: s.HTTPCookies()}
		if _, err := c.Do(ctx, "POST", "/auth/logout", nil); err != nil {
			result["serverSession"] = "not ended: " + err.Error()
		} else {
			result["serverSession"] = "ended"
		}
	}
	if err := a.store.Delete(a.env); err != nil {
		return fmt.Errorf("delete keychain item: %w", err)
	}
	result["keychain"] = "deleted"
	unlock, err := browser.LockProfile(ctx, a.profileDir())
	if err != nil {
		return err
	}
	defer unlock()
	for _, dir := range []string{a.profileDir(), a.legacyProfileDir()} {
		if err := browser.RemoveProfile(dir); err != nil {
			return fmt.Errorf("delete browser profile: %w", err)
		}
	}
	result["browserProfile"] = "deleted"
	return a.printValue(result)
}

func (a *app) login(ctx context.Context, args []string) error {
	fs := flag.NewFlagSet("login", flag.ContinueOnError)
	timeout := fs.Duration("timeout", 5*time.Minute, "")
	silent := fs.Bool("silent", false, "")
	if err := fs.Parse(args); err != nil {
		return usageError(err.Error())
	}
	if *silent && *timeout == 5*time.Minute {
		*timeout = 45 * time.Second
	}
	cookies, err := a.browserLogin(ctx, *silent, *timeout)
	if *silent && err != nil {
		return fmt.Errorf("%w (%v)", api.ErrAuth, err)
	}
	if err != nil {
		return err
	}
	c := &api.Client{Base: a.base, Cookies: cookies}
	return a.print(c.Do(ctx, "GET", "/auth/me", nil))
}

func (a *app) browserLogin(ctx context.Context, headless bool, timeout time.Duration) ([]*http.Cookie, error) {
	if err := browser.RemoveProfile(a.legacyProfileDir()); err != nil {
		return nil, fmt.Errorf("delete old browser profile: %w", err)
	}
	cookies, err := browser.Login(ctx, browser.Options{
		Base: a.base, ProfileDir: a.profileDir(), Headless: headless, Timeout: timeout,
		Valid: func(ctx context.Context, cs []session.Cookie) bool {
			c := &api.Client{Base: a.base, Cookies: session.Session{Cookies: cs}.HTTPCookies()}
			_, err := c.Do(ctx, "GET", "/auth/me", nil)
			return err == nil
		},
	})
	if err != nil {
		return nil, err
	}
	s := session.Session{Cookies: cookies, Saved: time.Now().UTC()}
	if err := a.store.Save(a.env, s); err != nil {
		return nil, fmt.Errorf("save session to keychain: %w", err)
	}
	return s.HTTPCookies(), nil
}

func (a *app) client() *api.Client {
	s, err := a.store.Load(a.env)
	c := &api.Client{Base: a.base, Cookies: s.HTTPCookies()}
	if err == nil {
		c.Refresh = func(ctx context.Context) ([]*http.Cookie, error) {
			return a.browserLogin(ctx, true, 45*time.Second)
		}
	}
	return c
}

func (a *app) get(ctx context.Context, path string) error {
	return a.print(a.client().Do(ctx, "GET", path, nil))
}

func (a *app) send(ctx context.Context, method, path string, body any) error {
	return a.print(a.client().Do(ctx, method, path, body))
}

func (a *app) entries(ctx context.Context, args []string) error {
	from, to, err := rangeFlags("entries", args)
	if err != nil {
		return err
	}
	items, err := a.client().Entries(ctx, from, to)
	if err != nil {
		return err
	}
	if items == nil {
		items = []json.RawMessage{}
	}
	return a.printValue(items)
}

type addResult struct {
	Index   int             `json:"index"`
	OK      bool            `json:"ok"`
	Skipped string          `json:"skipped,omitempty"`
	Entry   json.RawMessage `json:"entry,omitempty"`
	Sent    *api.NewEntry   `json:"sent,omitempty"`
	Error   string          `json:"error,omitempty"`
}

func (a *app) submit(ctx context.Context, args []string) error {
	fs := flag.NewFlagSet("submit", flag.ContinueOnError)
	confirm := fs.Bool("confirm", false, "")
	if err := fs.Parse(args); err != nil {
		return usageError(err.Error())
	}
	d, err := dayArg(fs.Args())
	if err != nil {
		return err
	}
	if !*confirm {
		return usageError("submit sends the week of " + monday(d) + " for approval, and only an approver can send it back; add --confirm when the person has approved this")
	}
	return a.send(ctx, "POST", "/weeks/"+monday(d)+"/submit", nil)
}

func (a *app) add(ctx context.Context, args []string) error {
	fs := flag.NewFlagSet("add", flag.ContinueOnError)
	dry := fs.Bool("dry-run", false, "")
	allowDup := fs.Bool("allow-duplicates", false, "")
	allowFuture := fs.Bool("allow-future", false, "")
	allowLong := fs.Bool("allow-long-day", false, "")
	if err := fs.Parse(args); err != nil {
		return usageError(err.Error())
	}
	inputs, err := readInputs(a.stdin)
	if err != nil {
		return err
	}
	if len(inputs) == 0 {
		return usageError("add got an empty list")
	}
	entries := make([]api.NewEntry, len(inputs))
	for i, in := range inputs {
		if entries[i], err = in.Normalize(); err != nil {
			return fmt.Errorf("entry %d: %w", i, err)
		}
	}
	if !*allowFuture {
		today := a.today()
		for i, e := range entries {
			if e.Date > today {
				return usageError(fmt.Sprintf("entry %d is dated %s, after today (%s); add --allow-future to book ahead", i, e.Date, today))
			}
		}
	}
	results := make([]addResult, 0, len(entries))
	if *dry {
		if !*allowLong {
			if err := checkDayTotals(entries, nil, nil); err != nil {
				return err
			}
		}
		for i := range entries {
			results = append(results, addResult{Index: i, OK: true, Sent: &entries[i]})
		}
		return a.printValue(results)
	}
	c := a.client()
	from, to := dateRange(entries)
	items, err := c.Entries(ctx, from, to)
	if err != nil {
		return fmt.Errorf("read existing entries: %w", err)
	}
	existing, booked := entryKeys(items)
	skip := make([]bool, len(entries))
	if !*allowDup {
		left := maps.Clone(existing)
		for i := range entries {
			if k := entryKey(entries[i]); left[k] > 0 {
				left[k]--
				skip[i] = true
			}
		}
	}
	if !*allowLong {
		if err := checkDayTotals(entries, skip, booked); err != nil {
			return err
		}
	}
	var failed error
	for i := range entries {
		if skip[i] {
			results = append(results, addResult{Index: i, OK: true, Skipped: "already in Chronos", Sent: &entries[i]})
			continue
		}
		data, err := c.Do(ctx, "POST", "/entries", entries[i])
		if err != nil {
			results = append(results, addResult{Index: i, Sent: &entries[i], Error: err.Error()})
			failed = fmt.Errorf("entry %d failed, %d not sent: %w", i, len(entries)-i-1, err)
			break
		}
		results = append(results, addResult{Index: i, OK: true, Entry: data})
	}
	if err := a.printValue(results); err != nil {
		return err
	}
	return failed
}

func entryKey(e api.NewEntry) string {
	return strings.Join([]string{e.Date, e.ProjectID, e.TaskID, fmt.Sprint(e.DurationSeconds), strings.TrimSpace(e.Notes)}, "\x00")
}

func entryKeys(items []json.RawMessage) (keys map[string]int, booked map[string]int) {
	keys, booked = map[string]int{}, map[string]int{}
	for _, raw := range items {
		var e struct {
			api.NewEntry
			DeletedAt *string `json:"deletedAt"`
		}
		if json.Unmarshal(raw, &e) != nil || e.DeletedAt != nil {
			continue
		}
		keys[entryKey(e.NewEntry)]++
		booked[e.Date] += e.DurationSeconds
	}
	return keys, booked
}

func checkDayTotals(entries []api.NewEntry, skip []bool, booked map[string]int) error {
	total := maps.Clone(booked)
	if total == nil {
		total = map[string]int{}
	}
	for i, e := range entries {
		if skip == nil || !skip[i] {
			total[e.Date] += e.DurationSeconds
		}
	}
	for _, d := range slices.Sorted(maps.Keys(total)) {
		if total[d] > maxDaySeconds {
			return usageError(fmt.Sprintf("%s would have %.2f hours, more than %d; check for a double booking, or add --allow-long-day", d, float64(total[d])/3600, maxDaySeconds/3600))
		}
	}
	return nil
}

func dateRange(entries []api.NewEntry) (string, string) {
	from, to := entries[0].Date, entries[0].Date
	for _, e := range entries[1:] {
		from, to = min(from, e.Date), max(to, e.Date)
	}
	return from, to
}

func (a *app) update(ctx context.Context, args []string) error {
	if len(args) != 1 {
		return usageError("update needs one entry id")
	}
	var patch map[string]any
	if err := json.NewDecoder(a.stdin).Decode(&patch); err != nil {
		return fmt.Errorf("read JSON from stdin: %w", err)
	}
	if h, ok := patch["hours"].(float64); ok {
		delete(patch, "hours")
		patch["durationSeconds"] = int(h*3600 + 0.5)
	}
	return a.send(ctx, "PATCH", "/entries/"+url.PathEscape(args[0]), patch)
}

func (a *app) raw(ctx context.Context, args []string) error {
	if len(args) < 2 {
		return usageError("api needs a method and a path")
	}
	method, path := strings.ToUpper(args[0]), args[1]
	fs := flag.NewFlagSet("api", flag.ContinueOnError)
	data := fs.String("data", "", "")
	write := fs.Bool("write", false, "")
	if err := fs.Parse(args[2:]); err != nil {
		return usageError(err.Error())
	}
	if method != "GET" && method != "HEAD" && !*write {
		return usageError("api " + method + " changes data in Chronos; add --write when the person has approved this")
	}
	var body any
	if *data != "" {
		src := []byte(*data)
		if *data == "-" {
			var err error
			if src, err = io.ReadAll(a.stdin); err != nil {
				return err
			}
		}
		var v any
		if err := json.Unmarshal(src, &v); err != nil {
			return fmt.Errorf("--data is not JSON: %w", err)
		}
		body = v
	}
	return a.send(ctx, method, path, body)
}

func readInputs(r io.Reader) ([]api.EntryInput, error) {
	src, err := io.ReadAll(r)
	if err != nil {
		return nil, err
	}
	src = bytes.TrimSpace(src)
	if len(src) == 0 {
		return nil, usageError("add reads JSON entries from stdin")
	}
	dec := func(v any) error {
		d := json.NewDecoder(bytes.NewReader(src))
		d.DisallowUnknownFields()
		return d.Decode(v)
	}
	var list []api.EntryInput
	if src[0] == '[' {
		err = dec(&list)
	} else {
		var one api.EntryInput
		err = dec(&one)
		list = []api.EntryInput{one}
	}
	if err != nil {
		return nil, fmt.Errorf("read JSON from stdin: %w", err)
	}
	return list, nil
}

func rangeFlags(name string, args []string) (string, string, error) {
	fs := flag.NewFlagSet(name, flag.ContinueOnError)
	from := fs.String("from", "", "")
	to := fs.String("to", "", "")
	week := fs.String("week", "", "")
	if err := fs.Parse(args); err != nil {
		return "", "", usageError(err.Error())
	}
	if (*from == "") != (*to == "") {
		return "", "", usageError("give --from and --to together")
	}
	if *from != "" {
		for _, d := range []string{*from, *to} {
			if _, err := time.Parse(time.DateOnly, d); err != nil {
				return "", "", usageError(fmt.Sprintf("%q is not YYYY-MM-DD", d))
			}
		}
		return *from, *to, nil
	}
	d := time.Now()
	if *week != "" {
		var err error
		if d, err = time.Parse(time.DateOnly, *week); err != nil {
			return "", "", usageError(fmt.Sprintf("%q is not YYYY-MM-DD", *week))
		}
	}
	start, _ := time.Parse(time.DateOnly, monday(d))
	return start.Format(time.DateOnly), start.AddDate(0, 0, 6).Format(time.DateOnly), nil
}

func dayArg(args []string) (time.Time, error) {
	switch len(args) {
	case 0:
		return time.Now(), nil
	case 1:
		d, err := time.Parse(time.DateOnly, args[0])
		if err != nil {
			return time.Time{}, usageError(fmt.Sprintf("%q is not YYYY-MM-DD", args[0]))
		}
		return d, nil
	}
	return time.Time{}, usageError("give at most one date")
}

func monday(d time.Time) string {
	offset := (int(d.Weekday()) + 6) % 7
	return d.AddDate(0, 0, -offset).Format(time.DateOnly)
}

func (a *app) print(data []byte, err error) error {
	if err != nil {
		return err
	}
	if len(bytes.TrimSpace(data)) == 0 {
		return a.printValue(map[string]bool{"ok": true})
	}
	var buf bytes.Buffer
	if json.Indent(&buf, data, "", "  ") != nil {
		_, err = a.stdout.Write(append(data, '\n'))
		return err
	}
	buf.WriteByte('\n')
	_, err = buf.WriteTo(a.stdout)
	return err
}

func (a *app) printValue(v any) error {
	enc := json.NewEncoder(a.stdout)
	enc.SetIndent("", "  ")
	return enc.Encode(v)
}

func writeErr(w io.Writer, err error) {
	out := map[string]any{"error": err.Error()}
	var ae *api.Error
	if errors.As(err, &ae) {
		out["status"] = ae.Status
	}
	_ = json.NewEncoder(w).Encode(out)
}

func envOr(k, def string) string {
	if v := os.Getenv(k); v != "" {
		return v
	}
	return def
}
