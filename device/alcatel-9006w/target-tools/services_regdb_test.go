//go:build linux

package main

import (
	"os"
	"path/filepath"
	"testing"
)

func TestRegulatoryPairRequiresBothUpstreamMembers(t *testing.T) {
	src, dst := t.TempDir(), t.TempDir()
	put := func(name, data string) {
		t.Helper()
		if err := os.WriteFile(filepath.Join(src, name), []byte(data), 0644); err != nil {
			t.Fatal(err)
		}
	}
	put("regulatory.db-upstream", "db-test")
	put("regulatory.db.p7s-debian", "wrong-signature")
	if err := stageRegulatoryPair(src, dst); err == nil {
		t.Fatal("accepted mismatched signature")
	}
	if _, err := os.Stat(filepath.Join(dst, "regulatory.db")); !os.IsNotExist(err) {
		t.Fatal("published incomplete pair")
	}
	put("regulatory.db.p7s-upstream", "signature-test")
	if err := stageRegulatoryPair(src, dst); err != nil {
		t.Fatal(err)
	}
	if err := stageRegulatoryPair(src, dst); err != nil {
		t.Fatal("not idempotent", err)
	}
	for name, want := range map[string]string{"regulatory.db": "db-test", "regulatory.db.p7s": "signature-test"} {
		b, err := os.ReadFile(filepath.Join(dst, name))
		if err != nil || string(b) != want {
			t.Fatalf("%s: %s %v", name, b, err)
		}
	}
	put("regulatory.db-upstream", "new-db-test")
	if err := stageRegulatoryPair(src, dst); err == nil {
		t.Fatal("overwrote a conflicting pair")
	}
}

func TestRegulatoryPairRejectsLinks(t *testing.T) {
	src, dst := t.TempDir(), t.TempDir()
	if err := os.WriteFile(filepath.Join(src, "regulatory.db-upstream"), []byte("data"), 0644); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink("regulatory.db-upstream", filepath.Join(src, "regulatory.db.p7s-upstream")); err != nil {
		t.Fatal(err)
	}
	if err := stageRegulatoryPair(src, dst); err == nil {
		t.Fatal("followed signature link")
	}
}
