// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

const clockAnchorPath = "/run/diamond-data/system/clock-anchor"
const clockMin int64 = 1577836800 // 2020-01-01 UTC
const clockMax int64 = 3976214400 // 2096-01-01 UTC
const clockRawMax int64 = 4294967295

func validClock(epoch int64) bool { return epoch >= clockMin && epoch < clockMax }

// Keep the raw PMIC counter and a trusted wall-clock sample together. Do not
// write undocumented RTC offsets or PMIC registers. Refuse a counter reset.
type clockAnchor struct{ Raw, UTC int64 }

func parseClockAnchor(data []byte) (clockAnchor, error) {
	var a clockAnchor
	fields := strings.Fields(string(data))
	if len(data) > 96 || len(fields) != 3 || fields[0] != "v1" {
		return a, errors.New("invalid clock anchor")
	}
	var err error
	a.Raw, err = strconv.ParseInt(fields[1], 10, 64)
	if err != nil || a.Raw < 0 || a.Raw > clockRawMax {
		return a, errors.New("invalid RTC counter")
	}
	a.UTC, err = strconv.ParseInt(fields[2], 10, 64)
	if err != nil || !validClock(a.UTC) {
		return a, errors.New("invalid saved UTC date")
	}
	return a, nil
}

func (a clockAnchor) restore(raw int64) (int64, error) {
	if raw < a.Raw || raw > clockRawMax || !validClock(a.UTC) {
		return 0, errors.New("RTC reset or invalid anchor; set date/time again")
	}
	utc := a.UTC + raw - a.Raw
	if !validClock(utc) {
		return 0, errors.New("restored UTC date outside supported range")
	}
	return utc, nil
}

func parseClockInput(value string) (int64, error) {
	t, err := time.Parse(time.RFC3339, value)
	if err != nil || !validClock(t.Unix()) {
		return 0, errors.New("expected valid RFC3339 date/time, year 2020–2095, including timezone")
	}
	return t.Unix(), nil
}

func readClockCounter() (int64, error) {
	name, err := os.ReadFile("/sys/class/rtc/rtc0/name")
	if err != nil || !strings.HasPrefix(strings.TrimSpace(string(name)), "rtc-pm8xxx ") {
		return 0, errors.New("expected PM8916 RTC not available")
	}
	data, err := os.ReadFile("/sys/class/rtc/rtc0/since_epoch")
	if err != nil || len(data) > 32 {
		return 0, errors.New("RTC counter unavailable")
	}
	raw, err := strconv.ParseInt(strings.TrimSpace(string(data)), 10, 64)
	if err != nil || raw < 0 || raw > clockRawMax {
		return 0, errors.New("invalid RTC counter")
	}
	return raw, nil
}

func persistentClockStorage() error {
	kind, err := os.ReadFile("/run/diamond-storage-kind")
	if err != nil || strings.TrimSpace(string(kind)) != "emmc" {
		return errors.New("persistent eMMC storage not ready")
	}
	info, err := os.Lstat(filepath.Dir(clockAnchorPath))
	if err != nil || !info.IsDir() || info.Mode().Perm()&0077 != 0 {
		return errors.New("private system directory unavailable")
	}
	return nil
}

func readClockAnchor(path string) (clockAnchor, error) {
	info, err := os.Lstat(path)
	if err != nil {
		return clockAnchor{}, err
	}
	if !info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0 || info.Size() > 96 {
		return clockAnchor{}, errors.New("unsafe clock anchor file")
	}
	data, err := os.ReadFile(path)
	if err != nil {
		return clockAnchor{}, err
	}
	return parseClockAnchor(data)
}

func saveClockAnchor(path string, a clockAnchor) error {
	if !validClock(a.UTC) || a.Raw < 0 || a.Raw > clockRawMax {
		return errors.New("invalid clock sample")
	}
	// Atomic publication in the private system directory. Never follow a link.
	if info, err := os.Lstat(path); err == nil && (!info.Mode().IsRegular() || info.Mode().Perm()&0077 != 0) {
		return errors.New("unsafe clock anchor file")
	} else if err != nil && !os.IsNotExist(err) {
		return err
	}
	f, err := os.CreateTemp(filepath.Dir(path), ".clock-anchor-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	if _, err = fmt.Fprintf(f, "v1 %d %d\n", a.Raw, a.UTC); err == nil {
		err = f.Sync()
	}
	closeErr := f.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	if err := os.Rename(f.Name(), path); err != nil {
		return err
	}
	d, err := os.Open(filepath.Dir(path))
	if err != nil {
		return err
	}
	defer d.Close()
	return d.Sync()
}

func restorePersistentClock() (string, error) {
	if validClock(time.Now().Unix()) {
		return "RTC/system date valid", nil
	}
	if err := persistentClockStorage(); err != nil {
		return "", err
	}
	a, err := readClockAnchor(clockAnchorPath)
	if err != nil {
		return "", err
	}
	raw, err := readClockCounter()
	if err != nil {
		return "", err
	}
	utc, err := a.restore(raw)
	if err != nil {
		return "", err
	}
	// Do not replace a valid clock set while storage was being initialized.
	if validClock(time.Now().Unix()) {
		return "system date already valid", nil
	}
	if err := setWallClock(utc); err != nil {
		return "", err
	}
	return "UTC restored from saved PM8916 counter offset", nil
}

func setDeviceClock(value string, out io.Writer) error {
	utc, err := parseClockInput(value)
	if err != nil {
		return err
	}
	if err := setWallClock(utc); err != nil {
		return err
	}
	// Clock changes remain usable when the disk or RTC is unavailable, but
	// the caller gets an explicit warning that the value will not persist.
	err = persistentClockStorage()
	if err == nil {
		var raw int64
		raw, err = readClockCounter()
		if err == nil {
			err = saveClockAnchor(clockAnchorPath, clockAnchor{raw, time.Now().Unix()})
		}
	}
	if err != nil {
		_, err = fmt.Fprintf(out, "UTC clock set; persistence unavailable: %v\n", err)
		return err
	}
	_, err = fmt.Fprintln(out, "UTC clock set and saved against PM8916 RTC")
	return err
}

// A plausible wall clock is not evidence of NTP synchronization. Report
// whether the persisted offset agrees with the current RTC/system sample.
func clockLiveStatus(now, raw int64, anchor *clockAnchor) string {
	if !validClock(now) {
		return "UTC not established; set date/time in Settings or via diamond-target clock-set"
	}
	if anchor != nil {
		if predicted, err := anchor.restore(raw); err == nil && predicted >= now-5 && predicted <= now+5 {
			return "UTC established; saved PM8916 clock anchor agrees with system time"
		}
	}
	return "UTC established; persistent anchor and NTP synchronization not confirmed"
}
