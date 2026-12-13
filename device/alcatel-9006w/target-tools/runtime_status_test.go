// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"strings"
	"testing"
	"testing/fstest"
)

func TestRuntimeStatusReadsOnlyBoundedPublicSummaries(t *testing.T) {
	files := &observedFS{FS: fstest.MapFS{
		"run/diagnostics/services-state.json": {Data: []byte("{\"wifi\":\"ready\"}\n")},
		"run/diamond-data/status.json":          {Data: bytes.Repeat([]byte{'x'}, 32769)},
		"run/diamond-audio/status.json":         {Data: []byte("control\x1b[2J")},
		"run/diamond-data/system/wifi.json":     {Data: []byte("secret")},
	}}
	var output bytes.Buffer
	if err := printRuntimeStatus(&output, files); err != nil {
		t.Fatal(err)
	}
	if strings.Contains(output.String(), "secret") || strings.ContainsRune(output.String(), '\x1b') || !strings.Contains(output.String(), "exceeds 32768") {
		t.Fatal("runtime summary leaked private data, terminal controls or excessive input")
	}
	count := len(files.opened)
	if _, err := readRuntimeSummary(files, "run/diamond-data/system/wifi.json"); err == nil || len(files.opened) != count {
		t.Fatal("non-summary path was opened")
	}
}
