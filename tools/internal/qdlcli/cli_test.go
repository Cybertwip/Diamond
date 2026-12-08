// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 the Diamond contributors.
package qdlcli

import (
	"bytes"
	"context"
	"encoding/json"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func TestQDLStyleInterspersedFlags(t *testing.T) {
	o, err := parse([]string{"loader.mbn", "rawprogram.xml", "--yes", "--storage", "emmc", "patch.xml", "--dry-run"}, io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	if o.programmer != "loader.mbn" || !o.yes || !o.dryRun || len(o.xmls) != 2 || o.xmls[1] != "patch.xml" {
		t.Fatalf("incorrect argument parsing: %+v", o)
	}
}

func TestRejectConflictingOrUnsafeOptions(t *testing.T) {
	cases := [][]string{
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-backend", "mtk-serial"},
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-target", "mt6592"},
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-serial", "A", "-device", "B"},
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-max-payload", "513"},
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-timeout", "0"},
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-storage", "nand"},
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-unknown"},
		{"-programmer", "loader", "-firehose", "-rawprogram", "raw.xml"},
		{"-programmer", "loader"},
		{"read", "-programmer", "loader", "-num-sectors", "18446744073709551615", "-output", "x"},
		{"read", "-programmer", "loader", "-num-sectors", "1", "-sector-size", "123", "-output", "x"},
		{"read", "-programmer", "loader", "-num-sectors", "1", "-output", "x", "-read-mode", "auto"},
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-read-mode", "direct"},
		{"-programmer", "loader", "-rawprogram", "raw.xml", "-read-mode", "standard"},
		{"list", "-read-mode", "direct"},
	}
	for _, args := range cases {
		t.Run(strings.Join(args, " "), func(t *testing.T) {
			if _, err := parse(args, io.Discard); err == nil {
				t.Fatal("invalid invocation was accepted")
			}
		})
	}
}

func TestMixedDescriptorArgumentsPreserveFlashOrder(t *testing.T) {
	o, err := parse([]string{"loader.mbn", "rawA.xml", "-patch", "patchA.xml", "rawB.xml", "--rawprogram=rawC.xml", "-yes", "patchB.xml"}, io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	if got := strings.Join(o.xmls, ","); got != "rawA.xml,patchA.xml,rawB.xml,rawC.xml,patchB.xml" {
		t.Fatalf("descriptor order changed: %s", got)
	}
}

func makeFixture(t *testing.T) (string, string) {
	t.Helper()
	dir := t.TempDir()
	programmer := filepath.Join(dir, "programmer.mbn")
	if err := os.WriteFile(programmer, []byte("test-only programmer data; never sent to hardware"), 0600); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(filepath.Join(dir, "boot.img"), bytes.Repeat([]byte{0x42}, 777), 0600); err != nil {
		t.Fatal(err)
	}
	xml := filepath.Join(dir, "rawprogram.xml")
	if err := os.WriteFile(xml, []byte(`<data><program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="2048" num_partition_sectors="4" filename="boot.img" label="boot" /></data>`), 0600); err != nil {
		t.Fatal(err)
	}
	return programmer, xml
}

func TestDryRunWorksWithoutUSBAndReportsSectorPadding(t *testing.T) {
	programmer, xml := makeFixture(t)
	var out bytes.Buffer
	err := Run(context.Background(), []string{"-programmer", programmer, "-rawprogram", xml, "-dry-run", "-json"}, strings.NewReader(""), &out, io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	var summary struct {
		Mode string `json:"mode"`
		Hash string `json:"programmer_sha256"`
		Plan struct {
			TotalBytes uint64 `json:"total_bytes"`
			Operations []struct {
				Start string `json:"start_sector"`
				Count uint64 `json:"num_sectors"`
			} `json:"operations"`
		} `json:"plan"`
	}
	if err := json.Unmarshal(out.Bytes(), &summary); err != nil {
		t.Fatal(err)
	}
	if summary.Mode != "dry-run" || len(summary.Hash) != 64 || summary.Plan.TotalBytes != 1024 || len(summary.Plan.Operations) != 1 || summary.Plan.Operations[0].Start != "2048" || summary.Plan.Operations[0].Count != 2 {
		t.Fatalf("unexpected dry-run summary: %s", out.String())
	}
}

func TestMissingSecondImageFailsBeforeOpeningUSB(t *testing.T) {
	programmer, xml := makeFixture(t)
	missing := filepath.Join(filepath.Dir(xml), "missing.xml")
	if err := os.WriteFile(missing, []byte(`<data><program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="4096" num_partition_sectors="4" filename="not-present.img" /></data>`), 0600); err != nil {
		t.Fatal(err)
	}
	err := Run(context.Background(), []string{programmer, xml, missing, "-yes", "-wait=0"}, strings.NewReader(""), io.Discard, io.Discard)
	if err == nil || !strings.Contains(err.Error(), "preflight") || !strings.Contains(err.Error(), "not-present") {
		t.Fatalf("expected image preflight failure, got %v", err)
	}
}

func TestReadRefusesToReplaceExistingBackup(t *testing.T) {
	programmer, _ := makeFixture(t)
	output := filepath.Join(t.TempDir(), "backup.bin")
	if err := os.WriteFile(output, []byte("precious backup"), 0600); err != nil {
		t.Fatal(err)
	}
	err := Run(context.Background(), []string{"read", "-programmer", programmer, "-num-sectors", "1", "-output", output, "-wait=0"}, strings.NewReader(""), io.Discard, io.Discard)
	if err == nil || !strings.Contains(err.Error(), "already exists") {
		t.Fatalf("expected existing backup error, got %v", err)
	}
	data, _ := os.ReadFile(output)
	if string(data) != "precious backup" {
		t.Fatal("existing backup changed")
	}
}

func TestDirectReadDryRunReportsModeWithoutUSB(t *testing.T) {
	output := filepath.Join(t.TempDir(), "gpt.bin")
	var out bytes.Buffer
	err := Run(context.Background(), []string{"read", "-firehose", "-read-mode", "direct", "-num-sectors", "2", "-output", output, "-dry-run", "-json"}, strings.NewReader(""), &out, io.Discard)
	if err != nil {
		t.Fatal(err)
	}
	var summary struct {
		ReadMode string `json:"read_mode"`
		Count    uint64 `json:"read_num_sectors"`
	}
	if err := json.Unmarshal(out.Bytes(), &summary); err != nil || summary.ReadMode != "direct" || summary.Count != 2 {
		t.Fatalf("read mode lost: %s (%v)", out.String(), err)
	}
	for _, path := range []string{output, output + ".partial"} {
		if _, err := os.Stat(path); !os.IsNotExist(err) {
			t.Fatalf("dry run touched output: %s", path)
		}
	}
}

func TestHelpSucceedsWithoutUSB(t *testing.T) {
	var out bytes.Buffer
	if err := Run(context.Background(), []string{"-h"}, strings.NewReader(""), io.Discard, &out); err != nil {
		t.Fatal(err)
	}
	if !strings.Contains(out.String(), "Native Go Qualcomm") {
		t.Fatal("missing Qualcomm help")
	}
}
