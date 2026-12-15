// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"errors"
	"fmt"
	"io/fs"
	"os"
	"path/filepath"
	"strconv"
	"strings"
	"time"
)

type wifiState struct {
	Interface string
	Connected bool
	DBm       *int
}

func stationInterface(name string) bool {
	return len(name) == 5 && strings.HasPrefix(name, "wlan") && name[4] >= '0' && name[4] <= '9'
}

// Older WEXT drivers can supply a signed signal as a byte. Values on a
// vendor-specific quality scale aren't dBm. Zero is the UI's unknown value.
func wirelessDBM(value string) (int, bool) {
	n, err := strconv.Atoi(strings.TrimSuffix(value, "."))
	switch {
	case err != nil:
		return 0, false
	case n >= -127 && n < 0:
		return n, true
	case n >= 129 && n <= 255:
		return n - 256, true
	case n >= 0 && n <= 100:
		return 0, true
	}
	return 0, false
}

func wifiLink(root fs.FS) wifiState {
	const net = "sys/class/net"
	entries, _ := fs.ReadDir(root, net)
	var link wifiState
	for _, entry := range entries {
		base := net + "/" + entry.Name() + "/"
		// The captured RTL8723CS exposes its SDIO ID at wlan0/device.
		// WEXT can omit both wireless/ and phy80211/ while the link is down.
		if !stationInterface(entry.Name()) || !j13SDIO(root, base+"device") {
			continue
		}
		if link.Interface == "" {
			link.Interface = entry.Name()
		}
		if attribute(root, base+"carrier") != "1" {
			continue
		}
		link.Interface = entry.Name()
		link.Connected = true
		// Wireless Extensions prints link quality, signal level and noise.
		// Positive vendor-specific quality scales are not dBm.
		for _, line := range strings.Split(attribute(root, "proc/net/wireless"), "\n") {
			name, fields, ok := strings.Cut(line, ":")
			values := strings.Fields(fields)
			if !ok || strings.TrimSpace(name) != link.Interface || len(values) < 3 {
				continue
			}
			if level, ok := wirelessDBM(values[2]); ok && level != 0 {
				link.DBm = &level
			}
			break
		}
		break
	}
	return link
}

// Match the touch dashboard's radio_status.rs. There is no confirmed modem.
func radioSnapshot(root fs.FS) (string, error) {
	fields := strings.Fields(attribute(root, "proc/uptime"))
	if len(fields) == 0 {
		return "", errors.New("missing system uptime")
	}
	uptime, err := time.ParseDuration(fields[0] + "s")
	if err != nil || uptime < 0 {
		return "", errors.New("invalid system uptime")
	}
	wifi := wifiLink(root)
	connected, dbm := 0, "unknown"
	if wifi.Connected {
		connected = 1
		if wifi.DBm != nil {
			dbm = strconv.Itoa(*wifi.DBm)
		}
	}
	return fmt.Sprintf("version=1\navailable=0\nregistered=0\nrecent=0\nquality=unknown\nwifi_connected=%d\nwifi_dbm=%s\nupdated_boottime_ms=%d\n", connected, dbm, uptime.Milliseconds()), nil
}

func publishRadio(path, text string) error {
	f, err := os.CreateTemp(filepath.Dir(path), ".diamond-j13-radio-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	_, err = f.WriteString(text)
	if closeErr := f.Close(); err == nil {
		err = closeErr
	}
	if err != nil {
		return err
	}
	return os.Rename(f.Name(), path)
}

func watchRadio(root fs.FS) error {
	for {
		status, err := radioSnapshot(root)
		if err != nil {
			return err
		}
		if err = publishRadio("/run/diamond-radio-status", status); err != nil {
			return err
		}
		time.Sleep(5 * time.Second)
	}
}
