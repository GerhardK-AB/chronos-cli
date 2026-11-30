package browser

import (
	"context"
	"errors"
	"fmt"
	"math"
	"net/url"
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

func Login(ctx context.Context, o Options) ([]session.Cookie, error) {
	opts := append(chromedp.DefaultExecAllocatorOptions[:],
		chromedp.UserDataDir(o.ProfileDir),
		chromedp.Flag("headless", o.Headless),
		chromedp.WindowSize(520, 720),
	)
	ctx, cancel := context.WithTimeout(ctx, o.Timeout)
	defer cancel()
	actx, acancel := chromedp.NewExecAllocator(ctx, opts...)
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
