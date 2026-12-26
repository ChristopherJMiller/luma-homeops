// mcp-jwt-auth is a Traefik forward-auth endpoint that answers one question:
// does this request carry a Dex-issued token, made for an MCP client of ours,
// belonging to somebody on the family allowlist?
//
// It exists because the MCP gateway authenticates but does not authorize — its
// only check is that a bearer token is signed by Dex — and Dex authenticates any
// Google or Microsoft account in the world. Without this, publishing the MCP
// endpoint published the family tree.
//
// Why not oauth2-proxy, which already does bearer-JWT validation plus an email
// allowlist: it insists the token's audience match one configured value, and MCP
// clients register dynamically, so every client gets a fresh client id and the
// audience cannot be known in advance (oauth2-proxy#1032, still open).
//
// So the audience rule lives here (verify.go): the token's client, its `aud`, or
// its `azp` when there are several, must be one the registration facade made
// (the `mcp-` prefix) or one of the grandfathered ids. A token Dex issued to
// another of our clients (Immich, oauth2-proxy) is refused. Unauthenticated 401s
// name the resource metadata, so MCP clients can discover how to sign in.
//
// A second mode serves the admin gate (mcp-jwt-auth-admin): with RESOURCE_CLIENTS
// set, each resource admits exactly one client id, chosen by X-Forwarded-Uri, and
// the prefix and grandfather rules are off. A token minted for one resource's
// client does not open another, and the family gate's facade clients open none.
package main

import (
	"context"
	"log/slog"
	"net/http"
	"os"
	"strings"
	"time"

	"github.com/coreos/go-oidc/v3/oidc"
)

func main() {
	log := slog.New(slog.NewTextHandler(os.Stdout, nil))
	slog.SetDefault(log)

	cfg, err := loadConfig(os.LookupEnv, os.ReadFile)
	if err != nil {
		log.Error(err.Error())
		os.Exit(1)
	}

	list := &allowlist{path: cfg.EmailsFile}
	if err := list.load(); err != nil {
		// Do not exit: starting with an empty list denies everyone, which is the
		// safe direction, and the reload below can recover once the mount appears.
		log.Error("could not load allowlist; denying all until it loads", "err", err)
	}
	log.Info("allowlist loaded", "entries", list.size(), "path", list.path)

	ctx := context.Background()
	provider, err := oidc.NewProvider(ctx, strings.TrimSuffix(cfg.Issuer, "/"))
	if err != nil {
		log.Error("OIDC discovery failed", "issuer", cfg.Issuer, "err", err)
		os.Exit(1)
	}
	// go-oidc's client-id check needs one known audience; the facade rule in
	// authorizeBearer replaces it. Signature, issuer and expiry are verified.
	verifier := provider.Verifier(&oidc.Config{SkipClientIDCheck: true})

	// Secret mounts update in place, so re-read periodically. Adding somebody to
	// the family list should not need a restart.
	go func() {
		for range time.Tick(30 * time.Second) {
			if err := list.load(); err != nil {
				log.Error("allowlist reload failed", "err", err)
			}
		}
	}()

	mux := http.NewServeMux()
	mux.HandleFunc("/healthz", func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusOK)
	})
	mux.Handle("/auth", newAuthHandler(cfg, verifier, checkerFor(cfg), list, log))

	log.Info("listening", "addr", cfg.Addr, "issuer", cfg.Issuer, "public_base_url", cfg.PublicBaseURL,
		"resources", strings.Join(cfg.Resources, ","), "client_prefix", cfg.ClientPrefix,
		"grandfathered", len(cfg.Grandfathered), "resource_clients", len(cfg.ResourceClients))
	srv := &http.Server{
		Addr:              cfg.Addr,
		Handler:           mux,
		ReadHeaderTimeout: 10 * time.Second,
	}
	if err := srv.ListenAndServe(); err != nil {
		log.Error("server stopped", "err", err)
		os.Exit(1)
	}
}
