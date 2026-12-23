package main

import (
	"bytes"
	"context"
	"crypto"
	"crypto/rand"
	"crypto/rsa"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"

	"github.com/coreos/go-oidc/v3/oidc"
	jose "github.com/go-jose/go-jose/v4"
)

const testIssuer = "https://dex.test"

type testSigner struct {
	key *rsa.PrivateKey
	s   jose.Signer
}

func newTestSigner(t *testing.T) *testSigner {
	t.Helper()
	k, err := rsa.GenerateKey(rand.Reader, 2048)
	if err != nil {
		t.Fatal(err)
	}
	s, err := jose.NewSigner(jose.SigningKey{Algorithm: jose.RS256, Key: k}, (&jose.SignerOptions{}).WithType("JWT"))
	if err != nil {
		t.Fatal(err)
	}
	return &testSigner{key: k, s: s}
}

func (s *testSigner) sign(t *testing.T, claims map[string]any) string {
	t.Helper()
	payload, err := json.Marshal(claims)
	if err != nil {
		t.Fatal(err)
	}
	jws, err := s.s.Sign(payload)
	if err != nil {
		t.Fatal(err)
	}
	out, err := jws.CompactSerialize()
	if err != nil {
		t.Fatal(err)
	}
	return out
}

func verifierFor(pub *rsa.PublicKey) *oidc.IDTokenVerifier {
	return oidc.NewVerifier(testIssuer, &oidc.StaticKeySet{PublicKeys: []crypto.PublicKey{pub}}, &oidc.Config{SkipClientIDCheck: true})
}

// claimsWith returns a valid Dex-shaped ID token body for aud; a nil value in
// over deletes that claim.
func claimsWith(aud any, over map[string]any) map[string]any {
	now := time.Now()
	c := map[string]any{
		"iss": testIssuer, "sub": "CgJzMRIGZ29vZ2xl", "aud": aud,
		"exp": now.Add(time.Hour).Unix(), "iat": now.Unix(),
		"email": "a@x.test", "email_verified": true,
	}
	for k, v := range over {
		if v == nil {
			delete(c, k)
		} else {
			c[k] = v
		}
	}
	return c
}

var testGrandfathered = map[string]struct{}{
	"7QITXD4SBM2ZFXDP5TLPRJGZZ3": {},
	"M4HNWEXI6EFRW7EXBJFYENJVL2": {},
}

func testConfig() config {
	return config{
		Issuer: testIssuer, PublicBaseURL: "https://mcp.chrismiller.xyz", ClientPrefix: "mcp-",
		Resources: []string{"/gramps/mcp"}, Grandfathered: testGrandfathered,
	}
}

func TestClientIDOf(t *testing.T) {
	cases := []struct {
		aud    []string
		azp    string
		want   string
		wantOK bool
	}{
		{[]string{"mcp-a"}, "", "mcp-a", true},
		{[]string{"immich"}, "", "immich", true},
		{[]string{"immich", "mcp-x"}, "immich", "immich", true},
		{nil, "", "", false},
		{[]string{"a", "b"}, "", "", false},
	}
	for _, c := range cases {
		got, ok := clientIDOf(c.aud, c.azp)
		if got != c.want || ok != c.wantOK {
			t.Errorf("clientIDOf(%q, %q) = %q, %v; want %q, %v", c.aud, c.azp, got, ok, c.want, c.wantOK)
		}
	}
}

func TestPrefixChecker(t *testing.T) {
	check := prefixChecker(testConfig())
	cases := map[string]bool{
		"mcp-ABC":                    true,
		"M4HNWEXI6EFRW7EXBJFYENJVL2": true,
		"7QITXD4SBM2ZFXDP5TLPRJGZZ3": true,
		"m4hnwexi6efrw7exbjfyenjvl2": false,
		"immich":                     false,
		"oauth2-proxy-family":        false,
		"MCP-abc":                    false,
		"mcp-":                       false,
		"":                           false,
	}
	for id, want := range cases {
		if got, _ := check(context.Background(), id); got != want {
			t.Errorf("prefixChecker(%q) = %v, want %v", id, got, want)
		}
	}
}

func TestAuthorizeBearer(t *testing.T) {
	dex := newTestSigner(t)
	other := newTestSigner(t)
	v := verifierFor(&dex.key.PublicKey)
	check := prefixChecker(testConfig())
	family := &allowlist{entries: parseList("a@x.test\n", true)}
	empty := &allowlist{entries: parseList("", true)}
	past := time.Now().Add(-time.Hour).Unix()

	cases := []struct {
		name    string
		header  string
		list    *allowlist
		want    identity
		wantErr error
	}{
		{"facade-allowlisted", "Bearer " + dex.sign(t, claimsWith("mcp-a", nil)), family, identity{"a@x.test", "mcp-a"}, nil},
		{"grandfathered", "Bearer " + dex.sign(t, claimsWith("M4HNWEXI6EFRW7EXBJFYENJVL2", nil)), family, identity{"a@x.test", "M4HNWEXI6EFRW7EXBJFYENJVL2"}, nil},
		{"aud-list-of-one", "Bearer " + dex.sign(t, claimsWith([]string{"mcp-a"}, nil)), family, identity{"a@x.test", "mcp-a"}, nil},
		{"multi-aud-facade-azp", "Bearer " + dex.sign(t, claimsWith([]string{"immich", "mcp-x"}, map[string]any{"azp": "mcp-x"})), family, identity{"a@x.test", "mcp-x"}, nil},
		{"scheme-case", "bearer " + dex.sign(t, claimsWith("mcp-a", nil)), family, identity{"a@x.test", "mcp-a"}, nil},
		{"aud-immich", "Bearer " + dex.sign(t, claimsWith("immich", nil)), family, identity{}, errWrongAudience},
		{"multi-aud-hides-facade", "Bearer " + dex.sign(t, claimsWith([]string{"immich", "mcp-x"}, map[string]any{"azp": "immich"})), family, identity{}, errWrongAudience},
		{"multi-aud-no-azp", "Bearer " + dex.sign(t, claimsWith([]string{"mcp-a", "mcp-x"}, nil)), family, identity{}, errWrongAudience},
		{"grandfathered-wrong-case", "Bearer " + dex.sign(t, claimsWith("m4hnwexi6efrw7exbjfyenjvl2", nil)), family, identity{}, errWrongAudience},
		{"expired", "Bearer " + dex.sign(t, claimsWith("mcp-a", map[string]any{"exp": past})), family, identity{}, errInvalidToken},
		{"wrong-issuer", "Bearer " + dex.sign(t, claimsWith("mcp-a", map[string]any{"iss": "https://evil.test"})), family, identity{}, errInvalidToken},
		{"bad-signature", "Bearer " + other.sign(t, claimsWith("mcp-a", nil)), family, identity{}, errInvalidToken},
		{"garbage", "Bearer not.a.jwt", family, identity{}, errInvalidToken},
		{"not-allowlisted", "Bearer " + dex.sign(t, claimsWith("mcp-a", map[string]any{"email": "b@x.test"})), family, identity{}, errNotAllowlisted},
		{"email-unverified", "Bearer " + dex.sign(t, claimsWith("mcp-a", map[string]any{"email_verified": false})), family, identity{}, errNotAllowlisted},
		{"no-email", "Bearer " + dex.sign(t, claimsWith("mcp-a", map[string]any{"email": nil})), family, identity{}, errNotAllowlisted},
		{"empty-allowlist", "Bearer " + dex.sign(t, claimsWith("mcp-a", nil)), empty, identity{}, errNotAllowlisted},
		{"no-header", "", family, identity{}, errNoToken},
		{"bearer-empty", "Bearer ", family, identity{}, errNoToken},
		{"basic-scheme", "Basic YTpi", family, identity{}, errNoToken},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			got, err := authorizeBearer(context.Background(), v, check, c.list, c.header)
			if c.wantErr == nil {
				if err != nil || got != c.want {
					t.Fatalf("got %+v, %v; want %+v, nil", got, err, c.want)
				}
				return
			}
			if !errors.Is(err, c.wantErr) {
				t.Fatalf("err = %v, want %v", err, c.wantErr)
			}
			if got.Email != "" {
				t.Fatalf("a denial returned an email: %+v", got)
			}
		})
	}
}

func TestChallenge(t *testing.T) {
	cfg := testConfig()
	rm := `resource_metadata="https://mcp.chrismiller.xyz/.well-known/oauth-protected-resource/gramps/mcp"`
	cases := []struct {
		name       string
		err        error
		uri        string
		wantStatus int
		wantHeader string
	}{
		{"no-token", errNoToken, "/gramps/mcp?x=1", 401, `Bearer scope="openid email profile offline_access", ` + rm},
		{"wrong-audience", fmtErr(errWrongAudience), "/gramps/mcp", 401, `Bearer error="invalid_token", ` + rm},
		{"invalid-on-resource", fmtErr(errInvalidToken), "/gramps/mcp", 401, `Bearer error="invalid_token", ` + rm},
		{"not-allowlisted", fmtErr(errNotAllowlisted), "/gramps/mcp", 403, ""},
		{"invalid-elsewhere", errInvalidToken, "/other", 401, `Bearer error="invalid_token"`},
		{"no-token-elsewhere", errNoToken, "/other", 401, `Bearer scope="openid email profile offline_access"`},
		{"lookalike-path", errNoToken, "/gramps/mcpx", 401, `Bearer scope="openid email profile offline_access"`},
	}
	for _, c := range cases {
		t.Run(c.name, func(t *testing.T) {
			status, h := challenge(cfg, c.uri, c.err)
			if status != c.wantStatus || h != c.wantHeader {
				t.Fatalf("challenge = %d %q; want %d %q", status, h, c.wantStatus, c.wantHeader)
			}
		})
	}
}

func fmtErr(e error) error { return errors.Join(e, errors.New("detail")) }

func TestResourceMetadataURL(t *testing.T) {
	if got := testConfig().resourceMetadataURL("/gramps/mcp"); got != "https://mcp.chrismiller.xyz/.well-known/oauth-protected-resource/gramps/mcp" {
		t.Fatal(got)
	}
}

// The handler is the only place that logs: it must log the decision and the
// client id, and never the token or the email.
func TestAuthHandlerLogsNoTokenOrEmail(t *testing.T) {
	dex := newTestSigner(t)
	var logs bytes.Buffer
	log := slog.New(slog.NewTextHandler(&logs, nil))
	family := &allowlist{entries: parseList("a@x.test\n", true)}
	h := newAuthHandler(testConfig(), verifierFor(&dex.key.PublicKey), prefixChecker(testConfig()), family, log)

	ok := dex.sign(t, claimsWith("mcp-a", nil))
	stranger := dex.sign(t, claimsWith("mcp-a", map[string]any{"email": "b@x.test"}))
	for _, tc := range []struct {
		tok        string
		wantStatus int
		wantEmail  string
		wantChal   string
	}{
		{ok, http.StatusAccepted, "a@x.test", ""},
		{stranger, http.StatusForbidden, "", ""},
		{"", http.StatusUnauthorized, "", `Bearer scope="openid email profile offline_access", resource_metadata="https://mcp.chrismiller.xyz/.well-known/oauth-protected-resource/gramps/mcp"`},
	} {
		req := httptest.NewRequest(http.MethodGet, "/auth", nil)
		req.Header.Set("X-Forwarded-Uri", "/gramps/mcp")
		if tc.tok != "" {
			req.Header.Set("Authorization", "Bearer "+tc.tok)
		}
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		if rec.Code != tc.wantStatus {
			t.Fatalf("status %d, want %d", rec.Code, tc.wantStatus)
		}
		if got := rec.Header().Get("X-Auth-Request-Email"); got != tc.wantEmail {
			t.Fatalf("X-Auth-Request-Email %q, want %q", got, tc.wantEmail)
		}
		if got := rec.Header().Get("WWW-Authenticate"); got != tc.wantChal {
			t.Fatalf("WWW-Authenticate %q, want %q", got, tc.wantChal)
		}
		if tc.wantStatus != http.StatusAccepted {
			var body map[string]string
			if err := json.Unmarshal(rec.Body.Bytes(), &body); err != nil || body["error"] == "" {
				t.Fatalf("body %q is not {\"error\": …}", rec.Body.String())
			}
		}
	}
	out := logs.String()
	for _, secret := range []string{ok, stranger, "a@x.test", "b@x.test"} {
		if strings.Contains(out, secret) {
			t.Fatalf("logs contain %q:\n%s", secret[:min(len(secret), 12)], out)
		}
	}
	if !strings.Contains(out, "msg=allowed") || !strings.Contains(out, "client_id=mcp-a") || !strings.Contains(out, "msg=denied") {
		t.Fatalf("logs lack the decision or the client id:\n%s", out)
	}
}
