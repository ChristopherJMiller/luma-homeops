package main

import (
	"bytes"
	"context"
	"log/slog"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

// The admin gate's shape: two resources, one client each.
func adminConfig() config {
	return config{
		Issuer: testIssuer, PublicBaseURL: "https://mcp.chrismiller.xyz",
		Resources: []string{"/fastmail/mcp", "/vault/mcp"},
		ResourceClients: map[string]string{
			"/fastmail/mcp": "chatgpt-files",
			"/vault/mcp":    "chatgpt-vault",
		},
		Grandfathered: map[string]struct{}{},
	}
}

func adminEnv() map[string]string {
	env := baseEnv()
	env["MCP_RESOURCES"] = "/fastmail/mcp,/vault/mcp"
	env["RESOURCE_CLIENTS"] = " /fastmail/mcp=chatgpt-files , /vault/mcp=chatgpt-vault "
	return env
}

func TestLoadConfigResourceClients(t *testing.T) {
	readCalled := false
	c, err := loadConfig(envOf(adminEnv()), func(string) ([]byte, error) { readCalled = true; return nil, nil })
	if err != nil {
		t.Fatal(err)
	}
	if c.ResourceClients["/fastmail/mcp"] != "chatgpt-files" || c.ResourceClients["/vault/mcp"] != "chatgpt-vault" || len(c.ResourceClients) != 2 {
		t.Fatalf("ResourceClients = %v", c.ResourceClients)
	}
	if readCalled || len(c.Grandfathered) != 0 {
		t.Fatalf("resource-client mode read or kept grandfathered ids: read=%v %v", readCalled, c.Grandfathered)
	}
}

func TestLoadConfigResourceClientsErrors(t *testing.T) {
	for name, v := range map[string]string{
		"set but empty":      "",
		"only commas":        " , ",
		"no equals":          "/fastmail/mcp",
		"empty client":       "/fastmail/mcp=,/vault/mcp=chatgpt-vault",
		"empty path":         "=chatgpt-files,/vault/mcp=chatgpt-vault",
		"unknown resource":   "/fastmail/mcp=a,/vault/mcp=b,/gramps/mcp=c",
		"duplicate resource": "/fastmail/mcp=a,/fastmail/mcp=b,/vault/mcp=c",
		"resource left out":  "/fastmail/mcp=chatgpt-files",
	} {
		env := adminEnv()
		env["RESOURCE_CLIENTS"] = v
		if _, err := loadConfig(envOf(env), filesOf(nil)); err == nil {
			t.Errorf("%s: RESOURCE_CLIENTS=%q was accepted", name, v)
		}
	}
}

// Unset keeps the family gate exactly as it was.
func TestCheckerForUnsetIsPrefixRule(t *testing.T) {
	c, err := loadConfig(envOf(baseEnv()), filesOf(nil))
	if err != nil {
		t.Fatal(err)
	}
	if c.ResourceClients != nil {
		t.Fatalf("ResourceClients = %v with RESOURCE_CLIENTS unset", c.ResourceClients)
	}
	check := checkerFor(c)
	if ok, _ := check(context.Background(), "mcp-anything"); !ok {
		t.Error("unset RESOURCE_CLIENTS no longer admits facade-prefixed ids")
	}
}

func TestResourceClientChecker(t *testing.T) {
	check := checkerFor(adminConfig())
	cases := []struct {
		uri, client string
		want        bool
	}{
		{"/fastmail/mcp", "chatgpt-files", true},
		{"/vault/mcp", "chatgpt-vault", true},
		{"/vault/mcp?session=1", "chatgpt-vault", true},
		{"/vault/mcp/sub", "chatgpt-vault", true},
		// Each resource's client is refused on the other resource.
		{"/fastmail/mcp", "chatgpt-vault", false},
		{"/vault/mcp", "chatgpt-files", false},
		// The family gate's rules do not apply here.
		{"/vault/mcp", "mcp-ABC", false},
		{"/vault/mcp", "7QITXD4SBM2ZFXDP5TLPRJGZZ3", false},
		{"/vault/mcp", "oauth2-proxy-admin", false},
		{"/vault/mcp", "", false},
		// Case matters, as Dex ids are case-sensitive.
		{"/vault/mcp", "ChatGPT-Vault", false},
		// Not a configured resource.
		{"/vault/mcpx", "chatgpt-vault", false},
		{"/gramps/mcp", "chatgpt-vault", false},
		{"/", "chatgpt-vault", false},
		{"", "chatgpt-vault", false},
		// Unclean spellings are refused outright.
		{"/vault/mcp/../../fastmail/mcp", "chatgpt-vault", false},
		{"/vault/mcp/./x", "chatgpt-vault", false},
		{"/vault//mcp", "chatgpt-vault", false},
		{"//vault/mcp", "chatgpt-vault", false},
		{"/vault%2Fmcp", "chatgpt-vault", false},
		{"/vault/mcp/%2e%2e/x", "chatgpt-vault", false},
		{"/vault/mcp/%2E%2E/x", "chatgpt-vault", false},
		{`/vault/mcp\..\x`, "chatgpt-vault", false},
		{"vault/mcp", "chatgpt-vault", false},
	}
	for _, c := range cases {
		ctx := context.WithValue(context.Background(), forwardedURIKey{}, c.uri)
		if got, reason := check(ctx, c.client); got != c.want {
			t.Errorf("uri %q client %q: got %v (%s), want %v", c.uri, c.client, got, reason, c.want)
		}
	}
	// No forwarded URI in the context at all.
	if ok, _ := check(context.Background(), "chatgpt-vault"); ok {
		t.Error("a request with no forwarded URI was admitted")
	}
}

// End to end through the handler: the forwarded URI picks the resource, and a
// multi-audience token is judged by azp, as Dex does.
func TestAuthHandlerResourceClients(t *testing.T) {
	dex := newTestSigner(t)
	cfg := adminConfig()
	admin := &allowlist{entries: parseList("a@x.test\n", true)}
	h := newAuthHandler(cfg, verifierFor(&dex.key.PublicKey), checkerFor(cfg), admin, slog.New(slog.NewTextHandler(&bytes.Buffer{}, nil)))

	vault := dex.sign(t, claimsWith("chatgpt-vault", nil))
	files := dex.sign(t, claimsWith("chatgpt-files", nil))
	multiVault := dex.sign(t, claimsWith([]string{"chatgpt-vault", "oauth2-proxy-admin"}, map[string]any{"azp": "chatgpt-vault"}))
	multiNoAzp := dex.sign(t, claimsWith([]string{"chatgpt-vault", "oauth2-proxy-admin"}, nil))
	stranger := dex.sign(t, claimsWith("chatgpt-vault", map[string]any{"email": "b@x.test"}))

	for _, tc := range []struct {
		name, tok, uri string
		wantStatus     int
	}{
		{"vault client on vault", vault, "/vault/mcp", http.StatusAccepted},
		{"files client on files", files, "/fastmail/mcp", http.StatusAccepted},
		{"vault client on files", vault, "/fastmail/mcp", http.StatusUnauthorized},
		{"files client on vault", files, "/vault/mcp", http.StatusUnauthorized},
		{"azp picks the client", multiVault, "/vault/mcp", http.StatusAccepted},
		{"several aud, no azp", multiNoAzp, "/vault/mcp", http.StatusUnauthorized},
		{"right client, not on the admin list", stranger, "/vault/mcp", http.StatusForbidden},
		{"traversal toward the other resource", vault, "/vault/mcp/../../fastmail/mcp", http.StatusUnauthorized},
		{"no token", "", "/vault/mcp", http.StatusUnauthorized},
	} {
		req := httptest.NewRequest(http.MethodGet, "/auth", nil)
		req.Header.Set("X-Forwarded-Uri", tc.uri)
		if tc.tok != "" {
			req.Header.Set("Authorization", "Bearer "+tc.tok)
		}
		rec := httptest.NewRecorder()
		h.ServeHTTP(rec, req)
		if rec.Code != tc.wantStatus {
			t.Errorf("%s: status %d, want %d", tc.name, rec.Code, tc.wantStatus)
		}
		if tc.tok == "" {
			want := `resource_metadata="https://mcp.chrismiller.xyz/.well-known/oauth-protected-resource/vault/mcp"`
			if got := rec.Header().Get("WWW-Authenticate"); !strings.HasSuffix(got, want) {
				t.Errorf("%s: WWW-Authenticate %q does not end with %s", tc.name, got, want)
			}
		}
	}
}
