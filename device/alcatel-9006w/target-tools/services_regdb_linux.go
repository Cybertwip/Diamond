// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"time"
)

// Use the matching upstream pair from the authenticated application runtime.
// The kernel, not this copy routine, verifies the regulatory signature.
func stageRegulatoryPair(source, target string) error {
	names := []string{"regulatory.db", "regulatory.db.p7s"}
	data := make([][]byte, len(names))
	for i, name := range names {
		path := filepath.Join(source, name+"-upstream")
		info, err := os.Lstat(path)
		if err != nil {
			return err
		}
		if !info.Mode().IsRegular() || info.Size() < 4 || info.Size() > 1<<20 {
			return fmt.Errorf("invalid upstream regulatory file: %s", name)
		}
		f, err := os.Open(path)
		if err != nil {
			return err
		}
		b, err := io.ReadAll(io.LimitReader(f, (1<<20)+1))
		closeErr := f.Close()
		if err != nil {
			return err
		}
		if closeErr != nil {
			return closeErr
		}
		if int64(len(b)) != info.Size() {
			return fmt.Errorf("regulatory file changed: %s", name)
		}
		data[i] = b
	}
	if err := os.MkdirAll(target, 0755); err != nil {
		return err
	}
	exists := make([]bool, len(names))
	for i, name := range names {
		path := filepath.Join(target, name)
		info, err := os.Lstat(path)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			return err
		}
		if !info.Mode().IsRegular() || info.Size() != int64(len(data[i])) {
			return fmt.Errorf("conflicting regulatory file: %s", name)
		}
		b, err := os.ReadFile(path)
		if err != nil || !bytes.Equal(b, data[i]) {
			return fmt.Errorf("conflicting regulatory file: %s", name)
		}
		exists[i] = true
	}
	for i, name := range names {
		if exists[i] {
			continue
		}
		path := filepath.Join(target, name)
		f, err := os.CreateTemp(target, ".regdb-")
		if err != nil {
			return err
		}
		tmp := f.Name()
		if err = f.Chmod(0644); err == nil {
			_, err = f.Write(data[i])
		}
		if err == nil {
			err = f.Sync()
		}
		closeErr := f.Close()
		if err == nil {
			err = closeErr
		}
		if err == nil {
			err = os.Link(tmp, path)
		}
		_ = os.Remove(tmp)
		if err != nil {
			return err
		}
	}
	return nil
}

func (m *serviceManager) reloadRegulatoryDB() {
	report := map[string]interface{}{"staged": false, "reload_requested": false,
		"signature_validation": "kernel", "region_override": false}
	defer func() {
		b, _ := json.Marshal(report)
		_ = os.WriteFile("/run/diagnostics/wifi-regdb.json", append(b, '\n'), 0644)
	}()
	err := stageRegulatoryPair("/opt/diamond/runtime/usr/lib/firmware", "/lib/firmware")
	if err != nil {
		report["error"] = err.Error()
		m.state("wifi-regdb", "upstream regulatory database unavailable: "+err.Error())
		return
	}
	report["staged"] = true
	// cfg80211 was initialized before the application image mounted.
	out, err := m.run(5*time.Second, "/sbin/diamond-app", "service", "iw", "reg", "reload")
	if err != nil {
		report["error"] = wifiLinkFailure(err, out)
		m.state("wifi-regdb", "reload request failed; kernel regulatory rules remain authoritative")
		return
	}
	report["reload_requested"] = true
	m.state("wifi-regdb", "signed upstream pair staged; reload requested (kernel acceptance unverified)")
}
