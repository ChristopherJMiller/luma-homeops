package main

import (
	"os"
	"strings"
	"sync"
	"time"
)

// parseList reads a one-entry-per-line file: each line is cut at its first
// '#', trimmed, and dropped if empty. fold lowercases, for emails only; client
// ids are case-sensitive and keep their case. gramps-mcp parses the same files
// the same way (testdata/list-vectors.json pins both).
func parseList(text string, fold bool) map[string]struct{} {
	out := map[string]struct{}{}
	for _, line := range strings.Split(text, "\n") {
		if i := strings.IndexByte(line, '#'); i >= 0 {
			line = line[:i]
		}
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		if fold {
			line = strings.ToLower(line)
		}
		out[line] = struct{}{}
	}
	return out
}

type allowlist struct {
	mu      sync.RWMutex
	path    string
	entries map[string]struct{}
	loaded  time.Time
}

// load reads the allowlist file. An unreadable or empty file yields an empty set,
// which denies everyone: this fails closed, exactly like the oauth2-proxy tiers.
func (a *allowlist) load() error {
	data, err := os.ReadFile(a.path)
	if err != nil {
		return err
	}
	entries := parseList(string(data), true)
	a.mu.Lock()
	defer a.mu.Unlock()
	a.entries = entries
	a.loaded = time.Now()
	return nil
}

func (a *allowlist) permits(email string) bool {
	a.mu.RLock()
	defer a.mu.RUnlock()
	_, ok := a.entries[strings.ToLower(strings.TrimSpace(email))]
	return ok
}

func (a *allowlist) size() int {
	a.mu.RLock()
	defer a.mu.RUnlock()
	return len(a.entries)
}
