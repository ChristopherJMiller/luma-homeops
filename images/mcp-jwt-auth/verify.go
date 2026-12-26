package main

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"log/slog"
	"net/http"
	"strings"

	"github.com/coreos/go-oidc/v3/oidc"
)

var (
	errNoToken        = errors.New("no bearer token")
	errInvalidToken   = errors.New("invalid token")
	errWrongAudience  = errors.New("token is not for a facade client")
	errNotAllowlisted = errors.New("not on the family allowlist")
)

// identity is who a token belongs to. ClientID is set on every result past the
// signature check, so denials can be logged by client; Email only on success.
type identity struct{ Email, ClientID string }

// facadeChecker says whether a Dex client id may open the MCP resource: one the
// facade created, or a grandfathered one. reason is for the log.
type facadeChecker func(ctx context.Context, clientID string) (ok bool, reason string)

// prefixChecker admits grandfathered ids, and ids that carry the facade's
// prefix and something after it. Case-sensitive, as Dex ids are. Task 5
// replaces it at the edge with a check against Dex's own client record.
func prefixChecker(c config) facadeChecker {
	return func(_ context.Context, id string) (bool, string) {
		if _, ok := c.Grandfathered[id]; ok {
			return true, "grandfathered"
		}
		if strings.HasPrefix(id, c.ClientPrefix) && len(id) > len(c.ClientPrefix) {
			return true, "facade prefix"
		}
		return false, "not a facade or grandfathered client"
	}
}

// forwardedURIKey carries the request's X-Forwarded-Uri to the checker. The
// handler always sets it; only resourceClientChecker reads it, so the family
// gate's prefix rule is unaffected.
type forwardedURIKey struct{}

// resourceClientChecker admits exactly one client per resource, the one
// RESOURCE_CLIENTS names for the resource the request is for. A request that
// is for no configured resource, or whose path is not in clean form, is
// refused: Traefik routed it by path, so the path this check reads must be
// the same one the router and the gateway act on, with nothing to normalise.
func resourceClientChecker(c config) facadeChecker {
	return func(ctx context.Context, id string) (bool, string) {
		uri, _ := ctx.Value(forwardedURIKey{}).(string)
		if !cleanRequestPath(uri) {
			return false, "request path is not in clean form"
		}
		r, ok := c.resourceFor(uri)
		if !ok {
			return false, "request is for no configured resource"
		}
		if id != c.ResourceClients[r] {
			return false, "not this resource's client"
		}
		return true, "resource client"
	}
}

// cleanRequestPath rejects the spellings that could make one path look like
// two resources: dot segments, empty segments, and encoded dots, slashes or
// backslashes. The query is not examined.
func cleanRequestPath(uri string) bool {
	p := uri
	if i := strings.IndexAny(p, "?#"); i >= 0 {
		p = p[:i]
	}
	if !strings.HasPrefix(p, "/") || strings.Contains(p, "//") || strings.Contains(p, `\`) {
		return false
	}
	lower := strings.ToLower(p)
	for _, bad := range []string{"%2e", "%2f", "%5c"} {
		if strings.Contains(lower, bad) {
			return false
		}
	}
	for _, seg := range strings.Split(p[1:], "/") {
		if seg == "." || seg == ".." {
			return false
		}
	}
	return true
}

// checkerFor picks the rule the configuration asks for: exact per-resource
// clients when RESOURCE_CLIENTS is set, the facade prefix rule otherwise.
func checkerFor(c config) facadeChecker {
	if c.ResourceClients != nil {
		return resourceClientChecker(c)
	}
	return prefixChecker(c)
}

// clientIDOf mirrors Dex's GetClientID: a single audience is the client; with
// several, azp names the one that asked and must be present.
func clientIDOf(aud []string, azp string) (string, bool) {
	switch len(aud) {
	case 0:
		return "", false
	case 1:
		return aud[0], true
	default:
		if azp == "" {
			return "", false
		}
		return azp, true
	}
}

func bearerToken(header string) (string, bool) {
	scheme, tok, found := strings.Cut(strings.TrimSpace(header), " ")
	if !found || !strings.EqualFold(scheme, "Bearer") {
		return "", false
	}
	tok = strings.TrimSpace(tok)
	return tok, tok != ""
}

// authorizeBearer verifies a Dex ID token (signature, issuer, expiry), then
// requires that its client is a facade client, then that its verified email is
// on the allowlist. The verifier skips go-oidc's own client-id check; the
// facade rule replaces it. Error texts never carry the token or the email.
func authorizeBearer(ctx context.Context, v *oidc.IDTokenVerifier, check facadeChecker, list *allowlist, header string) (identity, error) {
	raw, ok := bearerToken(header)
	if !ok {
		return identity{}, errNoToken
	}
	tok, err := v.Verify(ctx, raw)
	if err != nil {
		return identity{}, fmt.Errorf("%w: %v", errInvalidToken, err)
	}
	var claims struct {
		Email    string `json:"email"`
		Verified *bool  `json:"email_verified"`
		Azp      string `json:"azp"`
	}
	if err := tok.Claims(&claims); err != nil {
		return identity{}, fmt.Errorf("%w: unreadable claims", errInvalidToken)
	}
	id, ok := clientIDOf(tok.Audience, claims.Azp)
	if !ok {
		return identity{}, fmt.Errorf("%w: no client in aud or azp", errWrongAudience)
	}
	who := identity{ClientID: id}
	if ok, reason := check(ctx, id); !ok {
		return who, fmt.Errorf("%w: %s", errWrongAudience, reason)
	}
	if claims.Email == "" {
		return who, fmt.Errorf("%w: no email claim", errNotAllowlisted)
	}
	// Dex passes the upstream provider's verification through. An explicit
	// false disqualifies; absent means the connector did not say.
	if claims.Verified != nil && !*claims.Verified {
		return who, fmt.Errorf("%w: email not verified", errNotAllowlisted)
	}
	if !list.permits(claims.Email) {
		return who, errNotAllowlisted
	}
	who.Email = claims.Email
	return who, nil
}

func (c config) resourceMetadataURL(resource string) string {
	return c.PublicBaseURL + "/.well-known/oauth-protected-resource" + resource
}

// resourceFor finds the configured resource a forwarded URI is for: the path
// itself or a sub-path, ignoring the query.
func (c config) resourceFor(forwardedURI string) (string, bool) {
	p := forwardedURI
	if i := strings.IndexAny(p, "?#"); i >= 0 {
		p = p[:i]
	}
	for _, r := range c.Resources {
		if p == r || strings.HasPrefix(p, r+"/") {
			return r, true
		}
	}
	return "", false
}

const challengeScope = "openid email profile offline_access"

// challenge maps a denial to its status and WWW-Authenticate value. A family
// member's token for a stranger is a 403 with no challenge: signing in again
// would not help. On a configured resource the challenge names its protected
// resource metadata (RFC 9728), always as the last parameter.
func challenge(cfg config, forwardedURI string, err error) (status int, wwwAuthenticate string) {
	if errors.Is(err, errNotAllowlisted) {
		return http.StatusForbidden, ""
	}
	h := `Bearer error="invalid_token"`
	if errors.Is(err, errNoToken) {
		h = `Bearer scope="` + challengeScope + `"`
	}
	if r, ok := cfg.resourceFor(forwardedURI); ok {
		h += `, resource_metadata="` + cfg.resourceMetadataURL(r) + `"`
	}
	return http.StatusUnauthorized, h
}

// newAuthHandler is Traefik's forward-auth endpoint. 202 with the email for
// Traefik to forward; otherwise the challenge and a JSON error, which Traefik
// returns to the client as is. X-Forwarded-Uri only picks the resource.
func newAuthHandler(cfg config, v *oidc.IDTokenVerifier, check facadeChecker, list *allowlist, log *slog.Logger) http.Handler {
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		ctx := context.WithValue(r.Context(), forwardedURIKey{}, r.Header.Get("X-Forwarded-Uri"))
		who, err := authorizeBearer(ctx, v, check, list, r.Header.Get("Authorization"))
		if err != nil {
			status, h := challenge(cfg, r.Header.Get("X-Forwarded-Uri"), err)
			log.Info("denied", "status", status, "reason", err.Error(), "client_id", who.ClientID)
			if h != "" {
				w.Header().Set("WWW-Authenticate", h)
			}
			body := "unauthorized"
			if status == http.StatusForbidden {
				body = "forbidden"
			}
			w.Header().Set("Content-Type", "application/json")
			w.WriteHeader(status)
			_ = json.NewEncoder(w).Encode(map[string]string{"error": body})
			return
		}
		log.Info("allowed", "client_id", who.ClientID)
		w.Header().Set("X-Auth-Request-Email", who.Email)
		w.WriteHeader(http.StatusAccepted)
	})
}
