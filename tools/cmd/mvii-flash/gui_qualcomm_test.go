//go:build gui

// SPDX-License-Identifier: BSD-3-Clause
package main

import (
	"bytes"
	"context"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/test"
	"fyne.io/fyne/v2/widget"
)

func guiQDLFixture(t *testing.T) (programmer, descriptor, image string) {
	t.Helper()
	dir := t.TempDir()
	programmer, descriptor, image = filepath.Join(dir, "loader.mbn"), filepath.Join(dir, "rawprogram.xml"), filepath.Join(dir, "boot.img")
	for path, data := range map[string][]byte{
		programmer: []byte("test programmer data, never uploaded"),
		image:      bytes.Repeat([]byte{0x42}, 1024),
		descriptor: []byte(`<data><program SECTOR_SIZE_IN_BYTES="512" physical_partition_number="0" start_sector="2048" num_partition_sectors="2" filename="boot.img" label="boot" /></data>`),
	} {
		if err := os.WriteFile(path, data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	return
}

func TestGUIQualcommSnapshotRejectsContentChangesAcrossConfirmation(t *testing.T) {
	for _, name := range []string{"programmer", "descriptor", "image"} {
		t.Run(name, func(t *testing.T) {
			programmer, descriptor, image := guiQDLFixture(t)
			snapshot, err := snapshotGUIQDLInputs(context.Background(), programmer, descriptor, "")
			if err != nil {
				t.Fatal(err)
			}
			if err := snapshot.validate(context.Background()); err != nil {
				t.Fatal(err)
			}
			path := map[string]string{"programmer": programmer, "descriptor": descriptor, "image": image}[name]
			previous, err := os.Stat(path)
			if err != nil {
				t.Fatal(err)
			}
			data, err := os.ReadFile(path)
			if err != nil {
				t.Fatal(err)
			}
			if name == "descriptor" {
				data = bytes.Replace(data, []byte("2048"), []byte("4096"), 1)
			} else {
				data[0] ^= 0x10
			}
			if err := os.WriteFile(path, data, 0600); err != nil {
				t.Fatal(err)
			}
			// Restore size/mtime to establish that the content digest, rather
			// than a superficial metadata check, catches the changed package.
			if err := os.Chtimes(path, previous.ModTime(), previous.ModTime()); err != nil {
				t.Fatal(err)
			}
			if err := snapshot.validate(context.Background()); err == nil || !strings.Contains(err.Error(), "changed") {
				t.Fatalf("changed %s accepted after confirmation: %v", name, err)
			}
		})
	}
}

func TestGUIQualcommArgsPinDeviceAndKeepDescriptorOrder(t *testing.T) {
	programmer, descriptor, _ := guiQDLFixture(t)
	patch := filepath.Join(filepath.Dir(descriptor), "patch.xml")
	args, err := guiQualcommArgs(programmer, descriptor+"\n"+patch, "", "emmc", "usb:001:002:0", false)
	if err != nil {
		t.Fatal(err)
	}
	joined := strings.Join(args, "|")
	for _, want := range []string{"-device|usb:001:002:0", "-wait|0", "-skip-reset", "-rawprogram|" + descriptor + "|-rawprogram|" + patch} {
		if !strings.Contains(joined, want) {
			t.Fatalf("missing %q in %q", want, joined)
		}
	}
	if _, err := guiQualcommArgs(programmer, descriptor+"\n"+descriptor, "", "emmc", "usb:001:002:0", true); err == nil {
		t.Fatal("duplicate descriptor would execute the same writes twice")
	}
}

func TestGUIQualcommHonorsOtherBackendBusyState(t *testing.T) {
	application := test.NewApp()
	defer application.Quit()
	window := application.NewWindow("test")
	panel, busy := newGUIQualcommTab(window, &guiLog{}, newGUIStatusLine(), func(bool) {}, func() bool { return true })
	var buttons []*widget.Button
	var visit func(fyne.CanvasObject)
	visit = func(object fyne.CanvasObject) {
		if button, ok := object.(*widget.Button); ok {
			buttons = append(buttons, button)
		}
		if c, ok := object.(*fyne.Container); ok {
			for _, child := range c.Objects {
				visit(child)
			}
		}
	}
	visit(panel)
	busy(true)
	if len(buttons) < 7 {
		t.Fatalf("expected backend controls, found %d", len(buttons))
	}
	for _, button := range buttons {
		if !button.Disabled() {
			t.Errorf("%q remained enabled during another backend's operation", button.Text)
		}
	}
	busy(false)
	for _, button := range buttons {
		if button.Text == "Cancel operation" {
			continue
		}
		if button.Disabled() {
			t.Errorf("%q did not re-enable after operation", button.Text)
		}
	}
}
