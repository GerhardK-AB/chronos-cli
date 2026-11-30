package browser

import (
	"context"
	"errors"
	"fmt"
	"io/fs"
	"math"
	"net/url"
	"os"
	"path/filepath"
	"syscall"
	"time"

	"github.com/chromedp/cdproto/cdp"
	"github.com/chromedp/cdproto/network"
	"github.com/chromedp/chromedp"

	"github.com/GerhardK-AB/chronos-cli/internal/session"
)

var ErrTimeout = errors.New("sign-in did not finish in time")

type Options struct {
	Base       string
	ProfileDir string
	Headless   bool
	Timeout    time.Duration
	Valid      func(context.Context, []session.Cookie) bool
}

func Flags(o Options) []chromedp.ExecAllocatorOption {
	opts := []chromedp.ExecAllocatorOption{
		chromedp.NoFirstRun,
		chromedp.NoDefaultBrowserCheck,
		chromedp.UserDataDir(o.ProfileDir),
		chromedp.WindowSize(520, 720),
		chromedp.Flag("disable-sync", true),
		chromedp.Flag("disable-extensions", true),
		chromedp.Flag("disable-default-apps", true),
	}
	if o.Headless {
		opts = append(opts, chromedp.Headless)
	}
	return opts
}

func Login(ctx context.Context, o Options) ([]session.Cookie, error) {
	unlock, err := LockProfile(ctx, o.ProfileDir)
	if err != nil {
		return nil, err
	}
	defer unlock()

	ctx, cancel := context.WithTimeout(ctx, o.Timeout)
	defer cancel()
	actx, acancel := chromedp.NewExecAllocator(ctx, Flags(o)...)
	defer acancel()
	bctx, bcancel := chromedp.NewContext(actx)
	defer bcancel()

	start := o.Base + "/api/v1/auth/entra?returnUrl=" + url.QueryEscape("/")
	if err := chromedp.Do(bctx, chromedp.Navigate(start)); err != nil && ctx.Err() == nil {
		return nil, fmt.Errorf("open browser: %w", err)
	}

	tick := time.NewTicker(1500 * time.Millisecond)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return nil, ErrTimeout
		case <-bctx.Done():
			return nil, errors.New("the browser window was closed before sign-in finished")
		case <-tick.C:
		}
		raw, err := chromedp.Run(bctx, func(c context.Context, t *chromedp.Target) ([]*network.Cookie, error) {
			res, err := cdp.Call(c, t, network.GetCookies, network.GetCookiesParams{URLs: []string{o.Base}})
			return res.Cookies, err
		})
		if err != nil {
			if ctx.Err() != nil {
				return nil, ErrTimeout
			}
			continue
		}
		cookies := convert(raw)
		if len(cookies) > 0 && o.Valid(ctx, cookies) {
			return cookies, nil
		}
	}
}

func LockProfile(ctx context.Context, dir string) (func(), error) {
	if err := os.MkdirAll(dir, 0o700); err != nil {
		return nil, err
	}
	f, err := os.OpenFile(dir+".lock", os.O_CREATE|os.O_RDWR, 0o600)
	if err != nil {
		return nil, err
	}
	for {
		err := syscall.Flock(int(f.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
		if err == nil {
			return func() { _ = syscall.Flock(int(f.Fd()), syscall.LOCK_UN); f.Close() }, nil
		}
		if !errors.Is(err, syscall.EWOULDBLOCK) {
			f.Close()
			return nil, fmt.Errorf("lock browser profile: %w", err)
		}
		select {
		case <-ctx.Done():
			f.Close()
			return nil, errors.New("another chronos sign-in is still running")
		case <-time.After(250 * time.Millisecond):
		}
	}
}

func RemoveProfile(dir string) error {
	if err := os.RemoveAll(dir); err != nil {
		return err
	}
	if err := os.Remove(dir + ".lock"); err != nil && !errors.Is(err, fs.ErrNotExist) {
		return err
	}
	return nil
}

func ProfileRoot() string {
	dir, err := os.UserConfigDir()
	if err != nil {
		dir = os.TempDir()
	}
	return filepath.Join(dir, "chronos-cli")
}

func convert(raw []*network.Cookie) []session.Cookie {
	out := make([]session.Cookie, 0, len(raw))
	for _, c := range raw {
		sc := session.Cookie{Name: c.Name, Value: c.Value, Domain: c.Domain, Path: c.Path, Secure: c.Secure, HTTPOnly: c.HTTPOnly}
		if !c.Session && c.Expires > 0 {
			sec, frac := math.Modf(c.Expires)
			sc.Expires = time.Unix(int64(sec), int64(frac*1e9)).UTC()
		}
		out = append(out, sc)
	}
	return out
}
