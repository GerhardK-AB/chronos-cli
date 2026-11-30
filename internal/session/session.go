package session

import (
	"encoding/json"
	"errors"
	"fmt"
	"net/http"
	"time"

	"github.com/zalando/go-keyring"
)

const service = "chronos-cli"

type Cookie struct {
	Name     string    `json:"name"`
	Value    string    `json:"value"`
	Domain   string    `json:"domain"`
	Path     string    `json:"path"`
	Expires  time.Time `json:"expires,omitzero"`
	Secure   bool      `json:"secure"`
	HTTPOnly bool      `json:"httpOnly"`
}

type Session struct {
	Cookies []Cookie  `json:"cookies"`
	Saved   time.Time `json:"saved"`
}

func (s Session) HTTPCookies() []*http.Cookie {
	out := make([]*http.Cookie, 0, len(s.Cookies))
	for _, c := range s.Cookies {
		out = append(out, &http.Cookie{Name: c.Name, Value: c.Value, Path: c.Path, Domain: c.Domain, Expires: c.Expires, Secure: c.Secure, HttpOnly: c.HTTPOnly})
	}
	return out
}

type Store interface {
	Load(env string) (Session, error)
	Save(env string, s Session) error
	Delete(env string) error
}

var ErrNone = errors.New("no saved session")

type Keychain struct{}

func (Keychain) Load(env string) (Session, error) {
	raw, err := keyring.Get(service, env)
	if errors.Is(err, keyring.ErrNotFound) {
		return Session{}, ErrNone
	}
	if err != nil {
		return Session{}, err
	}
	var s Session
	if err := json.Unmarshal([]byte(raw), &s); err != nil {
		return Session{}, ErrNone
	}
	return s, nil
}

func (Keychain) Save(env string, s Session) error {
	raw, err := json.Marshal(s)
	if err != nil {
		return err
	}
	err = keyring.Set(service, env, string(raw))
	if errors.Is(err, keyring.ErrSetDataTooBig) {
		return fmt.Errorf("the Chronos session (%d bytes) is too large for the keychain helper; please open an issue", len(raw))
	}
	return err
}

func (Keychain) Delete(env string) error {
	err := keyring.Delete(service, env)
	if errors.Is(err, keyring.ErrNotFound) {
		return nil
	}
	return err
}
