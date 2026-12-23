package main

import (
	"errors"
	"fmt"
	"log/slog"
	"net/url"
	"strings"
)

type config struct {
	Issuer, EmailsFile, GrandfatheredFile, Addr, PublicBaseURL, ClientPrefix string
	// Resources are the protected paths on PublicBaseURL, e.g. /gramps/mcp.
	Resources []string
	// Grandfathered are client ids made before the facade, admitted without
	// the prefix. Source of record: cluster/oauth2-proxy/mcp-grandfathered-clients.txt.
	Grandfathered map[string]struct{}
}

// loadConfig reads the environment through lookup and the grandfathered-clients
// file through readFile. OIDC_ISSUER is checked first: the image's CI runs it
// with no env and greps for exactly "OIDC_ISSUER is required".
func loadConfig(lookup func(string) (string, bool), readFile func(string) ([]byte, error)) (config, error) {
	get := func(key, fallback string) string {
		if v, ok := lookup(key); ok && strings.TrimSpace(v) != "" {
			return strings.TrimSpace(v)
		}
		return fallback
	}
	c := config{
		Issuer:            get("OIDC_ISSUER", ""),
		EmailsFile:        get("EMAILS_FILE", "/etc/mcp-jwt-auth/emails"),
		Addr:              get("ADDR", ":4181"),
		GrandfatheredFile: get("GRANDFATHERED_CLIENTS_FILE", "/etc/mcp-clients/grandfathered"),
	}
	if c.Issuer == "" {
		return config{}, errors.New("OIDC_ISSUER is required")
	}

	base := strings.TrimSuffix(get("PUBLIC_BASE_URL", ""), "/")
	if base == "" {
		return config{}, errors.New("PUBLIC_BASE_URL is required")
	}
	if u, err := url.Parse(base); err != nil || u.Scheme == "" || u.Host == "" || u.RawQuery != "" || u.Fragment != "" {
		return config{}, fmt.Errorf("PUBLIC_BASE_URL %q is not an absolute URL", base)
	}
	c.PublicBaseURL = base

	for _, r := range strings.Split(get("MCP_RESOURCES", "/gramps/mcp"), ",") {
		r = strings.TrimSpace(r)
		if r == "" {
			continue
		}
		if !strings.HasPrefix(r, "/") {
			return config{}, fmt.Errorf("MCP_RESOURCES entry %q must start with /", r)
		}
		c.Resources = append(c.Resources, r)
	}
	if len(c.Resources) == 0 {
		return config{}, errors.New("MCP_RESOURCES names no resource")
	}

	// Set but empty would make every id a facade client: refuse to start.
	c.ClientPrefix = "mcp-"
	if v, ok := lookup("CLIENT_ID_PREFIX"); ok {
		if strings.TrimSpace(v) == "" {
			return config{}, errors.New("CLIENT_ID_PREFIX is set but empty")
		}
		c.ClientPrefix = strings.TrimSpace(v)
	}

	// An unreadable file grandfathers nobody, which fails closed: those
	// clients get a 401 and re-register through the facade.
	c.Grandfathered = map[string]struct{}{}
	if data, err := readFile(c.GrandfatheredFile); err != nil {
		slog.Error("could not read grandfathered clients; grandfathering none", "path", c.GrandfatheredFile, "err", err)
	} else {
		c.Grandfathered = parseList(string(data), false)
	}
	return c, nil
}
