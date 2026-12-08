//go:build gui

// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2026 the Diamond contributors.

package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"time"

	"fyne.io/fyne/v2"
	"fyne.io/fyne/v2/container"
	"fyne.io/fyne/v2/dialog"
	"fyne.io/fyne/v2/storage"
	"fyne.io/fyne/v2/widget"

	"powerengine/deployment/internal/qdl"
	"powerengine/deployment/internal/qdlcli"
)

// The Qualcomm CLI accepts writers directly, so it does not need the MediaTek
// path's process-wide stdout capture. Both paths still use the same log model.
type guiQDLLogWriter struct {
	log     *guiLog
	mu      sync.Mutex
	pending []byte
}

func (w *guiQDLLogWriter) Write(data []byte) (int, error) {
	w.mu.Lock()
	defer w.mu.Unlock()
	w.pending = append(w.pending, data...)
	for {
		i := bytes.IndexByte(w.pending, '\n')
		if i < 0 {
			break
		}
		w.log.set(guiVisibleLine(w.pending[:i]), true)
		w.pending = w.pending[i+1:]
	}
	if i := bytes.LastIndexByte(w.pending, '\r'); i >= 0 {
		w.pending = append([]byte(nil), w.pending[i+1:]...)
	}
	if len(w.pending) > 0 {
		w.log.set(string(w.pending), false)
	}
	return len(data), nil
}

func (w *guiQDLLogWriter) flush() {
	w.mu.Lock()
	defer w.mu.Unlock()
	if len(w.pending) > 0 {
		w.log.set(guiVisibleLine(w.pending), true)
		w.pending = nil
	}
	w.log.terminate()
}

func guiRunQDL(ctx context.Context, args []string, log *guiLog) error {
	return guiRunQDLWithSelection(ctx, args, log, nil)
}

func guiRunQDLSelected(ctx context.Context, args []string, log *guiLog, expected qdl.DeviceInfo) error {
	return guiRunQDLWithSelection(ctx, args, log, &expected)
}

func guiRunQDLWithSelection(ctx context.Context, args []string, log *guiLog, expected *qdl.DeviceInfo) (err error) {
	writer := &guiQDLLogWriter{log: log}
	defer writer.flush()
	defer func() {
		if value := recover(); value != nil {
			err = fmt.Errorf("Qualcomm operation panicked: %v", value)
		}
	}()
	quoted := []string{"mvii-flash", "-backend", "qdl"}
	for _, arg := range args {
		quoted = append(quoted, guiShellQuote(arg))
	}
	log.printf("$ %s", strings.Join(quoted, " "))
	if expected != nil {
		return qdlcli.RunSelected(ctx, args, strings.NewReader(""), writer, writer, *expected)
	}
	return qdlcli.Run(ctx, args, strings.NewReader(""), writer, writer)
}

func guiQualcommArgs(programmer, xmlText, include, storageType, device string, reboot bool) ([]string, error) {
	programmer = strings.TrimSpace(programmer)
	if programmer == "" {
		return nil, errors.New("choose the matching OEM programmer first")
	}
	programmer, err := filepath.Abs(programmer)
	if err != nil {
		return nil, err
	}
	args := []string{"-programmer", programmer, "-storage", storageType, "-wait", "0"}
	if device != "" {
		args = append(args, "-device", device)
	}
	if include = strings.TrimSpace(include); include != "" {
		include, err = filepath.Abs(include)
		if err != nil {
			return nil, err
		}
		args = append(args, "-include", include)
	}
	if !reboot {
		args = append(args, "-skip-reset")
	}
	count := 0
	seen := map[string]bool{}
	for _, line := range strings.Split(xmlText, "\n") {
		line = strings.TrimSpace(line)
		if line == "" {
			continue
		}
		if !strings.EqualFold(filepath.Ext(line), ".xml") {
			return nil, fmt.Errorf("expected one XML file path per line, got %q", line)
		}
		path, err := filepath.Abs(line)
		if err != nil {
			return nil, err
		}
		if seen[path] {
			return nil, fmt.Errorf("XML file is listed twice: %s", path)
		}
		seen[path] = true
		// Both XML types are parsed by contents by the shared qdl planner.
		args = append(args, "-rawprogram", path)
		count++
	}
	if count == 0 {
		return nil, errors.New("add at least one rawprogram XML file")
	}
	return args, nil
}

type guiQDLFileIdentity struct {
	info os.FileInfo
	hash [sha256.Size]byte
}

type guiQDLInputSnapshot struct {
	plan  *qdl.Plan
	files map[string]guiQDLFileIdentity
}

// A confirmation can remain open while another program replaces an image or
// edits its XML. Retain file identities and content digests for the exact
// package being validated and recheck them before launching the confirmed run.
func snapshotGUIQDLInputs(ctx context.Context, programmer, xmlText, include string) (*guiQDLInputSnapshot, error) {
	var descriptors, searchPaths []string
	for _, line := range strings.Split(xmlText, "\n") {
		if path := strings.TrimSpace(line); path != "" {
			descriptors = append(descriptors, path)
		}
	}
	if path := strings.TrimSpace(include); path != "" {
		searchPaths = append(searchPaths, path)
	}
	plan, err := qdl.LoadPlan(descriptors, searchPaths)
	if err != nil {
		return nil, err
	}
	paths := append([]string{strings.TrimSpace(programmer)}, descriptors...)
	for _, op := range plan.Operations {
		if op.Kind == "program" {
			paths = append(paths, op.Filename)
		}
	}
	snapshot := &guiQDLInputSnapshot{plan: plan, files: make(map[string]guiQDLFileIdentity)}
	for _, path := range paths {
		absolute, err := filepath.Abs(path)
		if err != nil {
			return nil, err
		}
		if _, exists := snapshot.files[absolute]; exists {
			continue
		}
		identity, err := guiQDLFileIdentityOf(ctx, absolute)
		if err != nil {
			return nil, err
		}
		snapshot.files[absolute] = identity
	}
	return snapshot, nil
}

func sameGUIQDLFile(a, b os.FileInfo) bool {
	return os.SameFile(a, b) && a.Size() == b.Size() && a.Mode() == b.Mode() && a.ModTime().Equal(b.ModTime())
}

func guiQDLFileIdentityOf(ctx context.Context, path string) (guiQDLFileIdentity, error) {
	var identity guiQDLFileIdentity
	file, err := os.Open(path)
	if err != nil {
		return identity, err
	}
	defer file.Close()
	before, err := file.Stat()
	if err != nil {
		return identity, err
	}
	if !before.Mode().IsRegular() {
		return identity, fmt.Errorf("package input is not a regular file: %s", path)
	}
	hash := sha256.New()
	buffer := make([]byte, 256*1024)
	for {
		if err := ctx.Err(); err != nil {
			return identity, err
		}
		n, readErr := file.Read(buffer)
		if n > 0 {
			_, _ = hash.Write(buffer[:n])
		}
		if readErr == io.EOF {
			break
		}
		if readErr != nil {
			return identity, readErr
		}
	}
	after, err := file.Stat()
	if err != nil {
		return identity, err
	}
	current, err := os.Stat(path)
	if err != nil {
		return identity, err
	}
	if !sameGUIQDLFile(before, after) || !sameGUIQDLFile(before, current) {
		return identity, fmt.Errorf("package input changed while being validated: %s", path)
	}
	identity.info = after
	copy(identity.hash[:], hash.Sum(nil))
	return identity, nil
}

func (snapshot *guiQDLInputSnapshot) validate(ctx context.Context) error {
	if err := snapshot.plan.Validate(); err != nil {
		return err
	}
	for path, expected := range snapshot.files {
		observed, err := guiQDLFileIdentityOf(ctx, path)
		if err != nil {
			return err
		}
		if !sameGUIQDLFile(expected.info, observed.info) || expected.hash != observed.hash {
			return fmt.Errorf("package input changed since validation; validate and confirm again: %s", path)
		}
	}
	return nil
}

// All widgets and the shared busy state are touched on the Fyne UI goroutine.
// USB discovery and validation/flashing run in workers, with fyne.Do callbacks.
func newGUIQualcommTab(window fyne.Window, log *guiLog, status *guiStatusLine, setBusy func(bool), isBusy func() bool) (fyne.CanvasObject, func(bool)) {
	programmer := widget.NewEntry()
	programmer.SetPlaceHolder("Matching OEM prog_firehose*.mbn / .elf")
	xmls := widget.NewMultiLineEntry()
	xmls.SetPlaceHolder("rawprogram.xml\npatch.xml\nOne full XML path per line; add every required XML file")
	xmls.SetMinRowsVisible(3)
	include := widget.NewEntry()
	include.SetPlaceHolder("Optional image search folder; XML folders are searched automatically")
	storageType := widget.NewSelect([]string{"emmc", "ufs"}, nil)
	storageType.SetSelected("emmc")
	reboot := widget.NewCheck("Reboot after a successful flash", nil)
	reboot.SetChecked(true)
	device := widget.NewSelect(nil, nil)
	device.PlaceHolder = "Connect in EDL mode, then refresh devices"
	devicesByLabel := map[string]qdl.DeviceInfo{}
	progress := widget.NewProgressBarInfinite()
	progress.Stop()
	progress.Hide()
	var cancelOperation context.CancelFunc
	var activeQualcomm bool
	var controls []interface {
		Disable()
		Enable()
	}
	cancelButton := widget.NewButton("Cancel operation", func() {
		if cancelOperation != nil {
			cancelOperation()
			log.printf("Cancelling the Qualcomm operation at the current transfer boundary...")
		}
	})
	cancelButton.Disable()
	applyBusy := func(busy bool) {
		for _, control := range controls {
			if busy {
				control.Disable()
			} else {
				control.Enable()
			}
		}
		if busy && activeQualcomm {
			cancelButton.Enable()
			progress.Show()
			progress.Start()
		} else {
			cancelButton.Disable()
			progress.Stop()
			progress.Hide()
		}
	}
	begin := func() context.Context {
		ctx, cancel := context.WithCancel(context.Background())
		cancelOperation = cancel
		activeQualcomm = true
		setBusy(true)
		return ctx
	}
	finish := func(err error, success string) {
		if cancelOperation != nil {
			cancelOperation()
		}
		cancelOperation, activeQualcomm = nil, false
		setBusy(false)
		if err != nil {
			log.printf("Qualcomm operation stopped: %v", err)
			if errors.Is(err, context.Canceled) {
				status.set(guiLevelWarn, "Cancelled")
			} else {
				status.set(guiLevelBad, "Failed")
			}
			return
		}
		log.printf("%s", success)
		status.set(guiLevelGood, "%s", success)
	}
	showError := func(err error) {
		log.printf("%v", err)
		status.set(guiLevelWarn, "Check Qualcomm inputs")
	}
	pickFile := func(extensions []string, onPick func(string)) {
		open := dialog.NewFileOpen(func(reader fyne.URIReadCloser, err error) {
			if err != nil {
				showError(err)
				return
			}
			if reader == nil {
				return
			}
			defer reader.Close()
			if !isBusy() {
				onPick(reader.URI().Path())
			}
		}, window)
		open.SetFilter(storage.NewExtensionFileFilter(extensions))
		if path := strings.TrimSpace(programmer.Text); path != "" {
			if dir, err := storage.ListerForURI(storage.NewFileURI(filepath.Dir(path))); err == nil {
				open.SetLocation(dir)
			}
		}
		open.Resize(fyne.NewSize(800, 540))
		open.Show()
	}
	programmerButton := widget.NewButton("Choose programmer...", func() {
		if isBusy() {
			return
		}
		pickFile([]string{".mbn", ".elf", ".bin"}, programmer.SetText)
	})
	appendXML := func(path string) {
		current := strings.TrimSpace(xmls.Text)
		if current != "" {
			current += "\n"
		}
		xmls.SetText(current + path)
	}
	addXML := widget.NewButton("Add rawprogram / patch XML...", func() {
		if isBusy() {
			return
		}
		pickFile([]string{".xml"}, appendXML)
	})
	clearXML := widget.NewButton("Clear XML list", func() {
		if !isBusy() {
			xmls.SetText("")
		}
	})
	includeButton := widget.NewButton("Choose folder...", func() {
		if isBusy() {
			return
		}
		open := dialog.NewFolderOpen(func(uri fyne.ListableURI, err error) {
			if err != nil {
				showError(err)
				return
			}
			if uri != nil && !isBusy() {
				include.SetText(uri.Path())
			}
		}, window)
		open.Resize(fyne.NewSize(800, 540))
		open.Show()
	})
	refreshDevices := widget.NewButton("Refresh devices", func() {
		if isBusy() {
			return
		}
		previous := devicesByLabel[device.Selected].ID
		ctx := begin()
		status.set(guiLevelBusy, "Finding Qualcomm EDL")
		go func() {
			ctx, cancel := context.WithTimeout(ctx, 10*time.Second)
			defer cancel()
			found, err := qdl.ListDevices(ctx)
			fyne.Do(func() {
				if err != nil {
					finish(err, "")
					return
				}
				labels := make([]string, 0, len(found))
				devicesByLabel = make(map[string]qdl.DeviceInfo, len(found))
				selected := ""
				for _, info := range found {
					label := fmt.Sprintf("%s  %04x:%04x", info.ID, info.VendorID, info.ProductID)
					if info.Serial != "" {
						label += "  serial=" + info.Serial
					}
					if info.AccessError != "" {
						label += "  (check USB permissions)"
					}
					labels = append(labels, label)
					devicesByLabel[label] = info
					if info.ID == previous {
						selected = label
					}
					log.printf("EDL: %s", info.String())
				}
				device.SetOptions(labels)
				device.ClearSelected()
				if len(labels) == 1 {
					selected = labels[0]
				}
				if selected != "" {
					device.SetSelected(selected)
				}
				finish(nil, fmt.Sprintf("Found %d EDL interface(s)", len(found)))
			})
		}()
	})
	start := func(flash bool) {
		if isBusy() {
			return
		}
		selected, hasDevice := devicesByLabel[device.Selected]
		if flash && !hasDevice {
			showError(errors.New("refresh devices and select the Qualcomm EDL interface first"))
			return
		}
		args, err := guiQualcommArgs(programmer.Text, xmls.Text, include.Text, storageType.Selected, selected.ID, reboot.Checked)
		if err != nil {
			showError(err)
			return
		}
		ctx := begin()
		programmerPath, xmlText, includePath := programmer.Text, xmls.Text, include.Text
		status.set(guiLevelBusy, "Validating Qualcomm package")
		go func() {
			snapshot, err := snapshotGUIQDLInputs(ctx, programmerPath, xmlText, includePath)
			validationArgs := append(append([]string(nil), args...), "-dry-run")
			if err == nil {
				err = guiRunQDL(ctx, validationArgs, log)
			}
			if err == nil {
				err = snapshot.validate(ctx)
			}
			fyne.Do(func() {
				if err != nil {
					finish(err, "")
					return
				}
				if !flash {
					finish(nil, "Validation passed")
					return
				}
				status.set(guiLevelIdle, "Ready to confirm")
				dialog.ShowConfirm("Flash the selected Qualcomm device?",
					fmt.Sprintf("The validated plan is shown in the log.\n\nDevice: %s\nSerial: %s\nStorage: %s\n\nThis writes the ranges in the selected XML files. Confirm that the programmer and image package belong to this device.", selected.ID, selected.Serial, storageType.Selected),
					func(confirmed bool) {
						if !confirmed {
							finish(nil, "Flash cancelled before USB access")
							return
						}
						if err := ctx.Err(); err != nil {
							finish(err, "")
							return
						}
						status.set(guiLevelBusy, "Checking package unchanged")
						go func() {
							flashArgs := append(append([]string(nil), args...), "-yes")
							err := snapshot.validate(ctx)
							if err == nil {
								fyne.Do(func() { status.set(guiLevelBusy, "Flashing Qualcomm") })
								err = guiRunQDLSelected(ctx, flashArgs, log, selected)
							}
							fyne.Do(func() { finish(err, "Qualcomm flash completed") })
						}()
					}, window)
			})
		}()
	}
	validateButton := widget.NewButton("Validate package (no USB)", func() { start(false) })
	flashButton := widget.NewButton("FLASH QUALCOMM", func() { start(true) })
	flashButton.Importance = widget.HighImportance
	controls = []interface {
		Disable()
		Enable()
	}{
		programmer, programmerButton, xmls, addXML, clearXML, include, includeButton,
		device, refreshDevices, storageType, reboot, validateButton, flashButton,
	}
	caption := "Native Go Sahara / Firehose. Use the programmer and XML supplied for the connected model."
	if !qdl.USBAvailable() {
		caption = "USB support is not built. Package validation works; build with -tags gui,libusb for flashing."
	}
	panel := container.NewVBox(
		guiCaption(caption),
		container.NewBorder(nil, nil, nil, programmerButton, programmer),
		container.NewBorder(nil, nil, nil, container.NewVBox(addXML, clearXML), xmls),
		container.NewBorder(nil, nil, nil, includeButton, include),
		container.NewBorder(nil, nil, nil, refreshDevices, device),
		container.NewHBox(widget.NewLabel("Storage"), storageType, reboot),
		container.NewGridWithColumns(3, validateButton, flashButton, cancelButton),
		progress,
	)
	return panel, applyBusy
}
