package main

import (
	"encoding/json"
	"os"
	"sort"
	"testing"
)

type listVectors struct {
	Cases []struct {
		Name string   `json:"name"`
		Fold bool     `json:"fold"`
		Text string   `json:"text"`
		Want []string `json:"want"`
	} `json:"cases"`
	Permits []struct {
		List  string `json:"list"`
		Email string `json:"email"`
		Want  bool   `json:"want"`
	} `json:"permits"`
}

func readListVectors(t *testing.T) listVectors {
	t.Helper()
	data, err := os.ReadFile("testdata/list-vectors.json")
	if err != nil {
		t.Fatal(err)
	}
	var v listVectors
	if err := json.Unmarshal(data, &v); err != nil {
		t.Fatal(err)
	}
	if len(v.Cases) == 0 || len(v.Permits) == 0 {
		t.Fatal("list-vectors.json has no cases")
	}
	return v
}

func TestListVectors(t *testing.T) {
	for _, c := range readListVectors(t).Cases {
		t.Run(c.Name, func(t *testing.T) {
			got := []string{}
			for k := range parseList(c.Text, c.Fold) {
				got = append(got, k)
			}
			sort.Strings(got)
			want := append([]string{}, c.Want...)
			sort.Strings(want)
			if len(got) != len(want) {
				t.Fatalf("parseList(%q, %v) = %q, want %q", c.Text, c.Fold, got, want)
			}
			for i := range got {
				if got[i] != want[i] {
					t.Fatalf("parseList(%q, %v) = %q, want %q", c.Text, c.Fold, got, want)
				}
			}
		})
	}
}

func TestPermitsVectors(t *testing.T) {
	for _, p := range readListVectors(t).Permits {
		a := &allowlist{entries: parseList(p.List, true)}
		if got := a.permits(p.Email); got != p.Want {
			t.Errorf("list %q permits(%q) = %v, want %v", p.List, p.Email, got, p.Want)
		}
	}
}

func TestAllowlistLoadMissingFileDeniesAll(t *testing.T) {
	a := &allowlist{path: t.TempDir() + "/absent"}
	if err := a.load(); err == nil {
		t.Fatal("load of a missing file returned no error")
	}
	if a.permits("a@x.test") || a.size() != 0 {
		t.Fatal("an unloaded allowlist permits someone")
	}
}
