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

func wifiLink(root fs.FS) wifiState {
	const net = "sys/class/net"
	entries, _ := fs.ReadDir(root, net)
	var link wifiState
	for _, entry := range entries {
		base := net + "/" + entry.Name() + "/"
		if strings.HasPrefix(entry.Name(), "p2p") || !j13SDIO(root, base+"device") {
			continue
		}
		// Ignore virtual P2P interfaces and non-wireless devices.
		if _, err := fs.Stat(root, base+"wireless"); err != nil {
			if _, err := fs.Stat(root, base+"phy80211"); err != nil {
				continue
			}
		}
		link.Interface = entry.Name()
		if attribute(root, base+"carrier") != "1" {
			continue
		}
		link.Connected = true
		// Wireless Extensions prints link quality, signal level and noise.
		// Positive vendor-specific quality scales are not dBm.
		for _, line := range strings.Split(attribute(root, "proc/net/wireless"), "\n") {
			name, fields, ok := strings.Cut(line, ":")
			values := strings.Fields(fields)
			if !ok || strings.TrimSpace(name) != link.Interface || len(values) < 3 {
				continue
			}
			level, err := strconv.Atoi(strings.TrimSuffix(values[2], "."))
			if err == nil && level >= -127 && level < 0 {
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
