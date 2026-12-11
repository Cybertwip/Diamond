package main

import (
	"bytes"
	"strings"
	"testing"
)

func TestRecoveryRefusesUnverifiedBoard(t *testing.T) {
	var o, e bytes.Buffer
	if run([]string{"brom"}, &o, &e) != 3 || !strings.Contains(e.String(), "No reboot") {
		t.Fatal(e.String())
	}
}
func TestStatus(t *testing.T) {
	var o, e bytes.Buffer
	if run([]string{"status"}, &o, &e) != 0 || !strings.Contains(o.String(), `"flash_enabled":false`) {
		t.Fatal(o.String())
	}
}

func TestCPUInventory(t *testing.T) {
	var o, e bytes.Buffer
	if run([]string{"status"}, &o, &e) != 0 || !strings.Contains(o.String(), `"expected_cores":4`) || !strings.Contains(o.String(), `"online":`) {
		t.Fatal(o.String(), e.String())
	}
}

func TestADFUAliasRemainsNonDestructive(t *testing.T) {
	var o, e bytes.Buffer
	if run([]string{"adfu"}, &o, &e) != 3 || !strings.Contains(e.String(), "No reboot") {
		t.Fatal(e.String())
	}
}
