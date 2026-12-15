// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bufio"
	"crypto/pbkdf2"
	"crypto/sha1"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"io/fs"
	"net"
	"os"
	"os/exec"
	"sort"
	"strconv"
	"strings"
	"sync"
	"time"
	"unicode"
)

const services = "/run/diamond-services"
const wpaDir = "/run/j13-wpa"

type accessPoint struct {
	SSID      string `json:"ssid"`
	Hex       string `json:"ssid_hex"`
	Security  string `json:"security"`
	DBM       int    `json:"signal_dbm"`
	Connected bool   `json:"connected"`
}
type action struct {
	Action   string `json:"action"`
	ID       string `json:"request_id"`
	Hex      string `json:"ssid_hex"`
	Security string `json:"security"`
	Password string `json:"password"`
}
type wifiService struct {
	sync.Mutex
	iface                     string
	jobs                      chan action
	ops                       []map[string]string
	networks                  []accessPoint
	addresses                 []string
	available, scanning, busy bool
	state, message            string
}

// Convert the supplicant's ESC escape without changing a literal backslash.
var wifiEscapes = strings.NewReplacer(`\\`, `\\`, `\e`, `\x1b`)

func decodeSSID(encoded string) (string, bool) {
	// Both SCAN_RESULTS and STATUS use wpa_supplicant's printable escapes.
	raw, err := strconv.Unquote(`"` + wifiEscapes.Replace(encoded) + `"`)
	return raw, err == nil && len(raw) > 0 && len(raw) <= 32
}

func stronger(a, b int) bool {
	return a != 0 && (b == 0 || a > b)
}

func parseScan(results string) []accessPoint {
	seen := map[string]accessPoint{}
	for _, line := range strings.Split(results, "\n") {
		fields := strings.SplitN(line, "\t", 5)
		if len(fields) != 5 {
			continue
		}
		signal, ok := wirelessDBM(fields[2])
		if !ok {
			continue
		}
		raw, ok := decodeSSID(fields[4])
		if !ok {
			continue
		}
		label := strings.Map(func(r rune) rune {
			if unicode.IsControl(r) {
				return '�'
			}
			return r
		}, raw)
		security := "unsupported"
		flags := fields[3]
		switch {
		case strings.Contains(flags, "WPA2-PSK") && strings.Contains(flags, "CCMP"):
			security = "wpa-psk"
		case flags == "[ESS]" || flags == "[WPS][ESS]":
			security = "open"
		}
		key := hex.EncodeToString([]byte(raw))
		ap := accessPoint{label, key, security, signal, false}
		if old, ok := seen[key+security]; !ok || stronger(signal, old.DBM) {
			seen[key+security] = ap
		}
	}
	points := make([]accessPoint, 0, len(seen))
	for _, ap := range seen {
		points = append(points, ap)
	}
	sort.Slice(points, func(i, j int) bool {
		if points[i].DBM == points[j].DBM {
			return points[i].Hex+points[i].Security < points[j].Hex+points[j].Security
		}
		return stronger(points[i].DBM, points[j].DBM)
	})
	if len(points) > 96 {
		points = points[:96]
	}
	return points
}

func (a action) key() (string, error) {
	ssid, err := hex.DecodeString(a.Hex)
	if err != nil || len(ssid) == 0 || len(ssid) > 32 {
		return "", errors.New("Invalid network")
	}
	if a.Security == "open" && a.Password == "" {
		return "", nil
	}
	if a.Security == "wpa-psk" {
		if len(a.Password) == 64 {
			if _, e := hex.DecodeString(a.Password); e == nil {
				return a.Password, nil
			}
		}
		if len(a.Password) >= 8 && len(a.Password) <= 63 {
			pmk, err := pbkdf2.Key(sha1.New, a.Password, ssid, 4096, 32)
			defer clear(pmk)
			return hex.EncodeToString(pmk), err
		}
	}
	return "", errors.New("Use WPA2 Personal or an open network")
}

func (w *wifiService) request(method string, a action) (any, error) {
	w.Lock()
	defer w.Unlock()
	if method == "wifi.snapshot" {
		var up float64
		fmt.Sscan(field("/proc/uptime"), &up)
		return map[string]any{"version": 1, "updated_boottime_ms": uint64(up * 1000), "available": w.available, "state": w.state,
			"message": w.message, "scanning": w.scanning, "networks": w.networks, "addresses": w.addresses,
			"operations": append([]map[string]string{}, w.ops...)}, nil
	}
	if method != "wifi.action" || len(a.ID) == 0 || len(a.ID) > 64 || strings.IndexFunc(a.ID, unicode.IsControl) >= 0 {
		return nil, errors.New("Invalid Wi-Fi request")
	}
	if !w.available {
		return nil, errors.New("Waiting for Realtek SDIO radio")
	}
	accepted := map[string]any{"accepted": true, "operation_id": a.ID}
	for _, op := range w.ops {
		if op["id"] == a.ID {
			return accepted, nil
		}
	}
	if w.busy {
		return nil, errors.New("Wi-Fi busy")
	}
	switch a.Action {
	case "connect":
		present := false
		for _, ap := range w.networks {
			if ap.Hex == a.Hex && ap.Security == a.Security && ap.Security != "unsupported" {
				present = true
			}
		}
		if !present {
			return nil, errors.New("Scan again to select this network")
		}
	case "scan", "disconnect", "forget":
	default:
		return nil, errors.New("Unsupported operation")
	}
	w.busy = true
	w.scanning = a.Action == "scan"
	w.ops = append(w.ops, map[string]string{"id": a.ID, "state": "queued", "message": ""})
	if len(w.ops) > 16 {
		w.ops = w.ops[1:]
	}
	w.jobs <- a
	return accepted, nil
}
func (w *wifiService) serve(c net.Conn) {
	defer c.Close()
	c.SetDeadline(time.Now().Add(2 * time.Second))
	line, err := bufio.NewReader(io.LimitReader(c, 8192)).ReadBytes('\n')
	var req struct {
		Method string
		Args   action
	}
	if err != nil || json.Unmarshal(line, &req) != nil {
		return
	}
	value, err := w.request(req.Method, req.Args)
	if err != nil {
		json.NewEncoder(c).Encode(map[string]any{"ok": false, "error": err.Error()})
		return
	}
	json.NewEncoder(c).Encode(map[string]any{"ok": true, "result": value})
}

func (w *wifiService) ctrl(command string) (string, error) {
	path := wpaDir + "/client"
	os.Remove(path)
	c, err := net.DialUnix("unixgram", &net.UnixAddr{Name: path, Net: "unixgram"}, &net.UnixAddr{Name: wpaDir + "/" + w.iface, Net: "unixgram"})
	if err != nil {
		return "", errors.New("Wi-Fi controller unavailable")
	}
	defer os.Remove(path)
	defer c.Close()
	c.SetDeadline(time.Now().Add(2 * time.Second))
	if _, err = c.Write([]byte(command)); err != nil {
		return "", errors.New("Wi-Fi control send failed")
	}
	buf := make([]byte, 65536)
	n, err := c.Read(buf)
	if err != nil {
		return "", errors.New("Wi-Fi control timed out")
	}
	reply := strings.TrimSuffix(string(buf[:n]), "\n")
	if strings.HasPrefix(reply, "FAIL") || strings.HasPrefix(reply, "UNKNOWN") {
		return "", errors.New("Wi-Fi driver rejected operation")
	}
	return reply, nil
}

func (w *wifiService) execute(a action) error {
	if a.Action == "scan" {
		if _, e := w.ctrl("SCAN"); e != nil {
			return e
		}
		for i := 0; i < 16; i++ {
			time.Sleep(400 * time.Millisecond)
			if s, e := w.ctrl("STATUS"); e == nil && i >= 3 && !strings.Contains(s, "wpa_state=SCANNING") {
				break
			}
		}
		results, err := w.ctrl("SCAN_RESULTS")
		if err == nil {
			w.Lock()
			w.networks = parseScan(results)
			w.Unlock()
		}
		return err
	}
	if a.Action == "disconnect" {
		_, e := w.ctrl("DISCONNECT")
		return e
	}
	if a.Action == "forget" {
		_, e := w.ctrl("REMOVE_NETWORK all")
		return e
	}
	pmk, err := a.key()
	if err != nil {
		return err
	}
	if _, err = w.ctrl("REMOVE_NETWORK all"); err != nil {
		return err
	}
	id, err := w.ctrl("ADD_NETWORK")
	if _, bad := strconv.ParseUint(id, 10, 31); err != nil || bad != nil {
		return errors.New("Cannot configure network")
	}
	success := false
	defer func() {
		if !success {
			w.ctrl("REMOVE_NETWORK " + id)
		}
	}()
	commands := []string{"ssid " + a.Hex}
	if pmk == "" {
		commands = append(commands, "key_mgmt NONE")
	} else {
		commands = append(commands, "key_mgmt WPA-PSK", "proto RSN", "pairwise CCMP", "psk "+pmk)
	}
	for _, option := range commands {
		if _, err = w.ctrl("SET_NETWORK " + id + " " + option); err != nil {
			return err
		}
	}
	if _, err = w.ctrl("SELECT_NETWORK " + id); err != nil {
		return err
	}
	for i := 0; i < 30; i++ {
		time.Sleep(500 * time.Millisecond)
		s, err := w.ctrl("STATUS")
		if err != nil {
			return err
		}
		if associated(s) && strings.Contains("\n"+s+"\n", "\nid="+id+"\n") {
			success = true
			return nil
		}
	}
	return errors.New("Association failed. Check password and signal")
}

func associated(status string) bool {
	return strings.Contains("\n"+status+"\n", "\nwpa_state=COMPLETED\n")
}

// Match exact SSID bytes and authentication type. A WPA2 network and an
// unrelated open network may use the same display name.
func activeNetwork(status string) (ssid, security string) {
	for _, line := range strings.Split(status, "\n") {
		key, value, _ := strings.Cut(line, "=")
		switch key {
		case "ssid":
			if raw, ok := decodeSSID(value); ok {
				ssid = hex.EncodeToString([]byte(raw))
			}
		case "key_mgmt":
			switch value {
			case "NONE":
				security = "open"
			case "WPA2-PSK", "WPA-PSK", "WPA2-PSK-SHA256":
				security = "wpa-psk"
			}
		}
	}
	return
}

func (w *wifiService) link() bool {
	s, err := w.ctrl("STATUS")
	connected := err == nil && associated(s)
	addresses := []string{}
	if connected {
		if iface, e := net.InterfaceByName(w.iface); e == nil {
			addrs, _ := iface.Addrs()
			for _, a := range addrs {
				if ip, _, e := net.ParseCIDR(a.String()); e == nil && ip.To4() != nil && !ip.IsUnspecified() {
					addresses = append(addresses, ip.String())
					break
				}
			}
		}
	}
	w.Lock()
	defer w.Unlock()
	w.addresses = addresses
	w.available = err == nil
	w.state = "disconnected"
	w.message = ""
	if !w.available {
		w.message = "Waiting for Wi-Fi controller"
	}
	if connected {
		w.state = "connected"
		if len(addresses) == 0 {
			w.message = "Obtaining an address"
		}
	}
	ssid, security := activeNetwork(s)
	next := append([]accessPoint{}, w.networks...)
	for i, ap := range next {
		next[i].Connected = connected && ap.Hex == ssid && ap.Security == security
	}
	w.networks = next
	return connected
}

func (w *wifiService) worker(root fs.FS) {
	var dhcp *exec.Cmd
	var exited chan error
	clearLease := func() {
		dhcp = nil
		exited = nil
		exec.Command("/bin/busybox", "ifconfig", w.iface, "0.0.0.0").Run()
		os.Truncate(services+"/resolv.conf", 0)
	}
	stopDHCP := func() {
		if dhcp == nil {
			return
		}
		dhcp.Process.Kill()
		<-exited
		clearLease()
	}
	for {
		w.iface = wifiLink(root).Interface
		if !stationInterface(w.iface) {
			time.Sleep(2 * time.Second)
			continue
		}
		os.Remove(wpaDir + "/" + w.iface)
		supplicant := exec.Command("/opt/diamond/bin/wpa_supplicant", "-i", w.iface, "-Dwext", "-C", wpaDir)
		if err := supplicant.Start(); err != nil {
			fmt.Fprintln(os.Stderr, err)
			time.Sleep(3 * time.Second)
			continue
		}
		done := make(chan error, 1)
		go func() { done <- supplicant.Wait() }()
		timer := time.NewTicker(time.Second)
	running:
		for {
			select {
			case <-timer.C:
				if !w.link() {
					stopDHCP()
				} else if dhcp == nil {
					c := exec.Command("/bin/busybox", "udhcpc", "-f", "-i", w.iface, "-s", "/sbin/j13-dhcp")
					if err := c.Start(); err == nil {
						dhcp = c
						exited = make(chan error, 1)
						go func(done chan error) { done <- c.Wait() }(exited)
					} else {
						fmt.Fprintln(os.Stderr, "Cannot start DHCP", err)
					}
				}
			case err := <-exited:
				fmt.Fprintln(os.Stderr, "DHCP client stopped", err)
				clearLease()
			case a := <-w.jobs:
				if a.Action != "scan" {
					stopDHCP()
				}
				err := w.execute(a)
				w.link()
				w.Lock()
				result := map[string]string{"id": a.ID, "state": "succeeded", "message": ""}
				if err != nil {
					result["state"] = "failed"
					result["message"] = err.Error()
				}
				w.ops[len(w.ops)-1] = result
				w.scanning = false
				w.busy = false
				w.Unlock()
			case err := <-done:
				fmt.Fprintln(os.Stderr, "supplicant stopped", err)
				break running
			}
		}
		timer.Stop()
		stopDHCP()
		w.restarting()
		time.Sleep(3 * time.Second)
	}
}

func (w *wifiService) restarting() {
	w.Lock()
	defer w.Unlock()
	w.available = false
	w.state = "disconnected"
	w.message = "Restarting Wi-Fi"
	w.networks = []accessPoint{}
	w.addresses = []string{}
	// A queued request could race supplicant exit. Don't replay it (or
	// retain its password) after a new controller starts.
	select {
	case a := <-w.jobs:
		w.ops[len(w.ops)-1] = map[string]string{"id": a.ID, "state": "failed", "message": w.message}
	default:
	}
	w.busy, w.scanning = false, false
}

func watchWiFi(root fs.FS) error {
	if !isGS702C(root) {
		return errors.New("wrong Wi-Fi board")
	}
	for _, dir := range []string{services, wpaDir} {
		if err := os.MkdirAll(dir, 0700); err != nil {
			return err
		}
	}
	const socket = services + "/notifications.sock"
	l, err := net.Listen("unix", socket)
	if err != nil {
		return err
	}
	defer l.Close()
	if err = os.Chmod(socket, 0600); err != nil {
		return err
	}
	w := wifiService{networks: []accessPoint{}, addresses: []string{}, ops: []map[string]string{}, jobs: make(chan action, 1), state: "unavailable", message: "Waiting for Realtek SDIO radio"}
	go w.worker(root)
	for {
		c, e := l.Accept()
		if e != nil {
			return e
		}
		go w.serve(c)
	}
}
