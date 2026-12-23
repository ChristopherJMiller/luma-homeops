package main

import (
	"errors"
	"io/fs"
	"strings"
	"testing"
)

func envOf(m map[string]string) func(string) (string, bool) {
	return func(k string) (string, bool) { v, ok := m[k]; return v, ok }
}

func filesOf(m map[string]string) func(string) ([]byte, error) {
	return func(p string) ([]byte, error) {
		if v, ok := m[p]; ok {
			return []byte(v), nil
		}
		return nil, fs.ErrNotExist
	}
}

func baseEnv() map[string]string {
	return map[string]string{
		"OIDC_ISSUER":     "https://dex.chrismiller.xyz",
		"PUBLIC_BASE_URL": "https://mcp.chrismiller.xyz",
	}
}

func TestLoadConfigRequiresIssuer(t *testing.T) {
	env := baseEnv()
	delete(env, "OIDC_ISSUER")
	_, err := loadConfig(envOf(env), filesOf(nil))
	if err == nil || err.Error() != "OIDC_ISSUER is required" {
		t.Fatalf("err = %v, want exactly %q (CI greps it)", err, "OIDC_ISSUER is required")
	}
}

func TestLoadConfigRequiresPublicBaseURL(t *testing.T) {
	env := baseEnv()
	delete(env, "PUBLIC_BASE_URL")
	if _, err := loadConfig(envOf(env), filesOf(nil)); err == nil {
		t.Fatal("no error without PUBLIC_BASE_URL")
	}
}

func TestLoadConfigEmptyPrefixIsAnError(t *testing.T) {
	env := baseEnv()
	env["CLIENT_ID_PREFIX"] = ""
	if _, err := loadConfig(envOf(env), filesOf(nil)); err == nil {
		t.Fatal("CLIENT_ID_PREFIX set but empty was accepted")
	}
}

func TestLoadConfigDefaults(t *testing.T) {
	env := baseEnv()
	env["PUBLIC_BASE_URL"] = "https://mcp.chrismiller.xyz/"
	c, err := loadConfig(envOf(env), filesOf(map[string]string{
		"/etc/mcp-clients/grandfathered": "7QITXD4SBM2ZFXDP5TLPRJGZZ3 # ChatGPT\nM4HNWEXI6EFRW7EXBJFYENJVL2 # Claude Code\n",
	}))
	if err != nil {
		t.Fatal(err)
	}
	if c.PublicBaseURL != "https://mcp.chrismiller.xyz" {
		t.Errorf("PublicBaseURL = %q", c.PublicBaseURL)
	}
	if c.ClientPrefix != "mcp-" {
		t.Errorf("ClientPrefix = %q", c.ClientPrefix)
	}
	if strings.Join(c.Resources, ",") != "/gramps/mcp" {
		t.Errorf("Resources = %q", c.Resources)
	}
	if c.EmailsFile != "/etc/mcp-jwt-auth/emails" || c.Addr != ":4181" || c.GrandfatheredFile != "/etc/mcp-clients/grandfathered" {
		t.Errorf("defaults = %q %q %q", c.EmailsFile, c.Addr, c.GrandfatheredFile)
	}
	if len(c.Grandfathered) != 2 {
		t.Errorf("Grandfathered = %v", c.Grandfathered)
	}
	if _, ok := c.Grandfathered["M4HNWEXI6EFRW7EXBJFYENJVL2"]; !ok {
		t.Errorf("Grandfathered lost the case of an id: %v", c.Grandfathered)
	}
}

func TestLoadConfigResourcesList(t *testing.T) {
	env := baseEnv()
	env["MCP_RESOURCES"] = " /gramps/mcp , /ombi/mcp,"
	c, err := loadConfig(envOf(env), filesOf(nil))
	if err != nil {
		t.Fatal(err)
	}
	if strings.Join(c.Resources, ",") != "/gramps/mcp,/ombi/mcp" {
		t.Errorf("Resources = %q", c.Resources)
	}
	env["MCP_RESOURCES"] = "gramps/mcp"
	if _, err := loadConfig(envOf(env), filesOf(nil)); err == nil {
		t.Error("a resource without a leading / was accepted")
	}
}

func TestLoadConfigUnreadableGrandfatheredFileIsEmpty(t *testing.T) {
	c, err := loadConfig(envOf(baseEnv()), func(string) ([]byte, error) { return nil, errors.New("permission denied") })
	if err != nil {
		t.Fatalf("err = %v, want none (fails closed instead)", err)
	}
	if c.Grandfathered == nil || len(c.Grandfathered) != 0 {
		t.Fatalf("Grandfathered = %v, want an empty set", c.Grandfathered)
	}
}
