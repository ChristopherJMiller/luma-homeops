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
	// ResourceClients, when set (RESOURCE_CLIENTS), binds each resource to
	// exactly one client id and replaces the prefix and grandfather rules: a
	// token opens a resource only if it was minted for that resource's client.
	// The admin gate (mcp-jwt-auth-admin) runs this way; the family gate does not.
	ResourceClients map[string]string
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

	// Set but empty would silently fall back to the prefix rule: refuse.
	if v, ok := lookup("RESOURCE_CLIENTS"); ok {
		rc, err := parseResourceClients(v, c.Resources)
		if err != nil {
			return config{}, err
		}
		c.ResourceClients = rc
	}

	// An unreadable file grandfathers nobody, which fails closed: those
	// clients get a 401 and re-register through the facade. Not read at all
	// in resource-client mode, where grandfathering does not apply.
	c.Grandfathered = map[string]struct{}{}
	if c.ResourceClients != nil {
		return c, nil
	}
	if data, err := readFile(c.GrandfatheredFile); err != nil {
		slog.Error("could not read grandfathered clients; grandfathering none", "path", c.GrandfatheredFile, "err", err)
	} else {
		c.Grandfathered = parseList(string(data), false)
	}
	return c, nil
}

// parseResourceClients reads RESOURCE_CLIENTS, "path=clientid" pairs separated
// by commas. Every pair must name a configured resource, and every configured
// resource must get exactly one client, so no resource is left on the old rule.
func parseResourceClients(v string, resources []string) (map[string]string, error) {
	known := map[string]bool{}
	for _, r := range resources {
		known[r] = true
	}
	out := map[string]string{}
	for _, pair := range strings.Split(v, ",") {
		pair = strings.TrimSpace(pair)
		if pair == "" {
			continue
		}
		path, client, ok := strings.Cut(pair, "=")
		path, client = strings.TrimSpace(path), strings.TrimSpace(client)
		if !ok || path == "" || client == "" {
			return nil, fmt.Errorf("RESOURCE_CLIENTS entry %q is not path=clientid", pair)
		}
		if !known[path] {
			return nil, fmt.Errorf("RESOURCE_CLIENTS names %q, which is not in MCP_RESOURCES", path)
		}
		if _, dup := out[path]; dup {
			return nil, fmt.Errorf("RESOURCE_CLIENTS names %q twice", path)
		}
		out[path] = client
	}
	if len(out) == 0 {
		return nil, errors.New("RESOURCE_CLIENTS is set but names no resource")
	}
	for _, r := range resources {
		if _, ok := out[r]; !ok {
			return nil, fmt.Errorf("RESOURCE_CLIENTS gives no client for %q", r)
		}
	}
	return out, nil
}
