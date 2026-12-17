// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"diamond/sdcheck"

	"bytes"
	"context"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strings"
	"syscall"
	"testing"
	"time"
)

func TestPublicShareExcludesWindowsUntilDetach(t *testing.T) {
	path := filepath.Join(t.TempDir(), "public-lock")
	windows, err := os.Create(path)
	if err != nil {
		t.Fatal(err)
	}
	defer windows.Close()
	lock := func() error {
		return syscall.Flock(int(windows.Fd()), syscall.LOCK_EX|syscall.LOCK_NB)
	}
	calls, fail := 0, false
	share := sdcheck.ExclusivePublicShare(path, func(_ sdCard, on bool) error {
		calls++
		if lock() != syscall.EWOULDBLOCK {
			t.Fatal("Windows could mount during USB transition")
		}
		if fail {
			return os.ErrInvalid
		}
		return nil
	})
	if lock() != nil || share(sdCard{}, true) == nil || calls != 0 {
		t.Fatal("USB exported a writable Windows mount")
	}
	unlock := func() {
		if err := syscall.Flock(int(windows.Fd()), syscall.LOCK_UN); err != nil {
			t.Fatal(err)
		}
	}
	unlock()
	fail = true
	if share(sdCard{}, true) != os.ErrInvalid || lock() != nil {
		t.Fatal("failed export held lock")
	}
	unlock()
	fail = false
	if share(sdCard{}, true) != nil || lock() != syscall.EWOULDBLOCK {
		t.Fatal("Windows could mount an exported image")
	}
	fail = true
	if share(sdCard{}, false) != os.ErrInvalid || lock() != syscall.EWOULDBLOCK {
		t.Fatal("failed detach released lock")
	}
	fail = false
	if share(sdCard{}, false) != nil || lock() != nil {
		t.Fatal("successful detach held lock")
	}
}

func TestDebugHostInteroperability(t *testing.T) {
	if runtime.GOOS == "windows" {
		t.Skip("test uses POSIX pipes")
	}
	for _, tool := range []string{"python3", "ssh-keygen"} {
		if _, err := exec.LookPath(tool); err != nil {
			t.Skip(tool + " unavailable")
		}
	}
	// Use the shipping client with a new disposable key and simulated
	// dashboard consent. No physical port or personal key is accessed.
	const client = `
import os, runpy, sys
host = runpy.run_path(sys.argv[1])
host["authenticate"].__globals__["output"] = lambda text: None
channel = lambda n: os.read(0, n), lambda data: os.write(1, data)
def request(command):
    return host["request"](channel, command)
caps, namespace = host["greet"](channel)
assert "pair-v1" in caps and namespace == "diamond-usb"
assert "Joinet J13" in request("identity")
assert host["authenticate"](channel, caps, True, "Test host", namespace=namespace)
assert request("usb") == "usb response\n"
assert request("status") == "J13 frame " * 420 + "end\n"
caps, namespace = host["greet"](channel)
assert host["authenticate"](channel, caps, namespace=namespace)
assert request("unpair") == "Unpaired\n"
assert not host["authenticate"](channel, caps, inspect=True, namespace=namespace)
`
	ctx, cancel := context.WithTimeout(context.Background(), 15*time.Second)
	defer cancel()
	cmd := exec.CommandContext(ctx, "python3", "-B", "-c", client, "../../../tools/diamond-debug.py")
	tmp := t.TempDir()
	cmd.Env = append(os.Environ(), "HOME="+tmp, "XDG_CONFIG_HOME="+tmp, "SSH_AUTH_SOCK=", "PYTHONOPTIMIZE=")
	var logs bytes.Buffer
	cmd.Stderr = &logs
	in, err := cmd.StdinPipe()
	if err != nil {
		t.Fatal(err)
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		t.Fatal(err)
	}
	if err := cmd.Start(); err != nil {
		t.Fatal(err)
	}
	hosts := testHosts(t)
	prompts := 0
	session := debugSession{hosts: hosts, read: func(cmd string) string {
		if cmd == "status" {
			return strings.Repeat("J13 frame ", 420) + "end\n"
		}
		return cmd + " response\n"
	},
		consent: func(pub, name string) <-chan bool {
			prompts++
			answer := make(chan bool, 1)
			answer <- len(pub) == 32 && name == "Test host"
			return answer
		}}
	session.serve(ctx, struct {
		io.Reader
		io.Writer
	}{out, in})
	in.Close()
	records, readErr := os.ReadDir(hosts.store)
	if err := cmd.Wait(); err != nil || readErr != nil || len(records) != 0 || prompts != 1 {
		t.Fatalf("host protocol %v, prompts %d, paired %t: %s", err, prompts, len(records) != 0, logs.String())
	}
}

func testCard(t *testing.T, g *gadget) *sdCard {
	t.Helper()
	c := sdCard{t.TempDir() + "/share.img", "11111111111111111111111111111111"}
	if err := os.WriteFile(c.path, []byte("external card"), 0600); err != nil {
		t.Fatal(err)
	}
	g.probe = func() sdCard { return c }
	g.share = func(sdCard, bool) error { return nil }
	g.card = c
	return &c
}

func TestPCModeTransferAndDetach(t *testing.T) {
	for _, path := range []string{"f_mass_storage/lun0/", "../f_mass_storage/lun/"} {
		t.Run(path, func(t *testing.T) {
			dir := t.TempDir()
			g := gadget{root: dir + "/android0/"}
			card := testCard(t, &g)
			for _, file := range []string{"enable", "functions", "idVendor", "idProduct", "iProduct", "../f_acm/instances", path + "file", path + "ro"} {
				if err := os.MkdirAll(filepath.Dir(g.root+file), 0700); err != nil {
					t.Fatal(err)
				}
				if err := os.WriteFile(g.root+file, nil, 0600); err != nil {
					t.Fatal(err)
				}
			}
			if err := g.configure("pc"); err != nil {
				t.Fatal(err)
			}
			if field(g.root+"functions") != "mass_storage" || field(g.root+path+"ro") != "0" || field(g.root+path+"file") != g.disk {
				t.Fatal("PC did not bind public disk for transfers")
			}
			if g.disk != card.path {
				t.Fatal("unexpected PC disk", g.disk)
			}
			if err := g.configure("standard"); err != nil {
				t.Fatal(err)
			}
			if field(g.root+path+"file") != "" || field(g.root+"../f_acm/instances") != "1" {
				t.Fatal("card was not released before ACM")
			}
			if g.disk != "" || field(card.path) != "external card" {
				t.Fatal("detach modified the card or left it attached")
			}
			if err := os.Remove(g.root + path + "ro"); err != nil {
				t.Fatal(err)
			}
			if err := g.configure("pc"); err == nil || field(g.root+"enable") != "0" || field(g.root+path+"file") != "" {
				t.Fatal("missing read-only property permitted export")
			}
			if err := g.configure("charge"); err != nil || field(g.root+"enable") != "0" {
				t.Fatal(err)
			}
		})
	}
}

func TestIdleWallChargeIsScopedToOneAttachment(t *testing.T) {
	dir := t.TempDir()
	g := &gadget{root: dir + "/"}
	for _, path := range []string{"enable", "idVendor", "idProduct", "iProduct", "functions", "state"} {
		if err := os.WriteFile(g.root+path, nil, 0600); err != nil {
			t.Fatal(err)
		}
	}
	power := "1"
	s := &usbSession{run: dir + "/usb-", g: g, usbPower: func() string { return power },
		debug: func(on bool) error {
			if on {
				t.Fatal("started debug")
			}
			return nil
		}}
	now := time.Unix(1000, 0)
	s.tick(now)
	token := s.token
	step := func(link, idle, mode string) {
		t.Helper()
		if err := g.write("state", link); err != nil {
			t.Fatal(err)
		}
		if idle != "" {
			s.publish("idle", idle)
		}
		now = now.Add(time.Second)
		s.tick(now)
		if s.mode != mode || (field(g.root+"enable") == "1") != (mode == "standard") {
			t.Fatalf("link %q: wanted %s, got %s (%s)", link, mode, s.mode, field(s.run+"mode-error"))
		}
	}
	step("DISCONNECTED", "stale", "standard")
	power = "unavailable"
	step("DISCONNECTED", token, "standard")
	power = "1"
	step("CONNECTED", token, "standard")
	step("DISCONNECTED", token, "charge")
	power = "0"
	step("DISCONNECTED", "", "charge")
	power = "1"
	step("DISCONNECTED", "", "charge")
	power = "0"
	step("DISCONNECTED", "", "charge")
	step("DISCONNECTED", "", "standard")
	if token == s.token {
		t.Fatal("reused an old attachment")
	}
	power = "1"
	step("CONFIGURED", s.token, "standard")
	step("SUSPENDED", s.token, "standard")
	s.publish("mode-request", s.token+" charge")
	step("DISCONNECTED", s.token, "charge")
	power = "0"
	step("DISCONNECTED", "", "charge")
	step("DISCONNECTED", "", "charge")
}

func TestUSBSessionSoftwareSwitch(t *testing.T) {
	dir := t.TempDir()
	g := &gadget{root: dir + "/android0/"}
	card := testCard(t, g)
	for _, path := range []string{"functions", "enable", "state", "idVendor", "idProduct", "iProduct", "f_acm/instances", "f_mass_storage/lun/file", "f_mass_storage/lun/ro"} {
		if err := os.MkdirAll(filepath.Dir(g.root+path), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(g.root+path, nil, 0600); err != nil {
			t.Fatal(err)
		}
	}
	debug := false
	s := &usbSession{run: dir + "/runtime-", g: g, debug: func(on bool) error { debug = on; return nil }}
	now := time.Unix(123, 0)
	step := func(state, request, want string, after time.Duration) {
		t.Helper()
		if err := g.write("state", state); err != nil {
			t.Fatal(err)
		}
		if request != "" {
			if err := publishRadio(s.run+"mode-request", request); err != nil {
				t.Fatal(err)
			}
		}
		now = now.Add(after)
		s.tick(now)
		if field(s.run+"mode-state") != want || field(s.run+"attachment") != s.token || s.token == "" {
			t.Fatalf("wanted %s, got %q / %s", want, s.mode, field(s.run+"mode-error"))
		}
	}
	step("DISCONNECTED", "", "standard", 0)
	token := s.token
	step("CONFIGURED", token+" charge", "charge", time.Second)
	step("DISCONNECTED", "", "charge", 20*time.Second)
	step("DISCONNECTED", token+" debug", "debug", time.Second)
	if debug || field(g.root+"enable") != "1" || field(g.root+"iProduct") != "Diamond-J13-Debug" {
		t.Fatal("debug did not rebind correctly")
	}
	step("CONNECTED", "", "debug", 4*time.Second)
	if debug {
		t.Fatal("started serial before host configured")
	}
	step("CONFIGURED", "", "debug", time.Second)
	if !debug {
		t.Fatal("paired diagnostics didn't start")
	}
	step("CONFIGURED", token+" pc", "pc", time.Second)
	if debug || field(g.root+"f_mass_storage/lun/ro") != "0" {
		t.Fatal("unsafe PC transition")
	}
	disk, err := os.Stat(g.disk)
	if err != nil {
		t.Fatal(err)
	}
	step("CONNECTED", "", "pc", 20*time.Second)
	step("CONNECTED", token+" pc", "pc", 20*time.Second)
	step("CONFIGURED", "", "pc", time.Second)
	step("CONNECTED", "", "pc", time.Second)
	step("CONNECTED", "", "pc", 6*time.Second)
	if nowDisk, e := os.Stat(g.disk); e != nil || !os.SameFile(disk, nowDisk) || g.lun == "" || token != s.token {
		t.Fatal("slow host or bus reset tore down PC mode")
	}
	if err := g.write(g.lun+"file", ""); err != nil {
		t.Fatal(err)
	}
	step("CONFIGURED", "", "standard", time.Second)
	if s.token == token || g.disk != "" {
		t.Fatal("host eject did not end sharing")
	}
	step("CONFIGURED", token+" pc", "standard", time.Second)
	token = s.token
	step("DISCONNECTED", token+" charge", "charge", time.Second)
	step("DISCONNECTED", token+" pc", "pc", time.Second)
	step("DISCONNECTED", token+" standard", "standard", time.Second)
	step("CONNECTED", token+" debug", "debug", time.Second)
	step("CONFIGURED", "", "debug", time.Second)
	step("DISCONNECTED", "", "debug", time.Second)
	if debug {
		t.Fatal("debug remained active after detach")
	}
	step("DISCONNECTED", "", "standard", 4*time.Second)
	if token == s.token {
		t.Fatal("stale attachment token")
	}
	step("CONFIGURED", token+" pc", "standard", time.Second)
	if field(s.run+"mode-error") == "" {
		t.Fatal("missing rejection")
	}
	step("CONFIGURED", s.token+" debug", "debug", time.Second)
	step("CONNECTED", "", "debug", 7*time.Second)
	if !s.retried {
		t.Fatal("no software retry")
	}
	step("DISCONNECTED", "", "standard", 7*time.Second)
	if field(s.run+"mode-error") == "" {
		t.Fatal("no timeout notice")
	}
	if err := os.Remove(g.root + "f_mass_storage/lun/ro"); err != nil {
		t.Fatal(err)
	}
	step("CONNECTED", s.token+" pc", "charge", time.Second)
	if field(s.run+"mode-error") == "" {
		t.Fatal("missing failure notice")
	}
	if err := os.WriteFile(g.root+"f_mass_storage/lun/ro", nil, 0600); err != nil {
		t.Fatal(err)
	}
	step("CONNECTED", s.token+" charge", "charge", time.Second)
	step("DISCONNECTED", s.token+" debug", "debug", time.Second)
	if field(s.run+"mode-error") != "" {
		t.Fatal("stale error on retry")
	}
	var inVault, reject bool
	s.hid = func(profile string, start bool) error {
		if start && (debug || g.lun != "" || field(g.root+"enable") != "0" || field(g.root+"f_mass_storage/lun/file") != "") {
			t.Fatal("HID started before the previous function stopped")
		}
		if start && reject {
			return os.ErrPermission
		}
		inVault = start && profile == "vault"
		return nil
	}
	step("CONFIGURED", s.token+" standard", "standard", time.Second)
	step("CONFIGURED", s.token+" vault", "standard", time.Second)
	if inVault || field(s.run+"mode-error") == "" {
		t.Fatal("entered Vault before enrollment")
	}
	s.publish("vault-ready", "1")
	step("CONFIGURED", s.token+" debug", "debug", time.Second)
	step("CONFIGURED", "", "debug", time.Second)
	if !debug {
		t.Fatal("no active debug session")
	}
	step("CONFIGURED", s.token+" vault", "vault", time.Second)
	if !inVault || debug {
		t.Fatal("opening Vault should stop debug")
	}
	step("CONFIGURED", s.token+" pc", "pc", time.Second)
	step("CONFIGURED", s.token+" vault", "vault", time.Second)
	if !inVault || g.disk != "" || field(card.path) != "external card" {
		t.Fatal("Vault failed to release PC disk")
	}
	step("CONFIGURED", s.token+" charge", "charge", time.Second)
	step("DISCONNECTED", s.token+" vault", "vault", time.Second)
	if !inVault || field(g.root+"enable") != "0" {
		t.Fatal("stock gadget still owns USB")
	}
	step("DISCONNECTED", s.token+" standard", "standard", time.Second)
	if inVault || field(g.root+"enable") != "1" {
		t.Fatal("failed to restore serial gadget")
	}
	reject = true
	step("CONFIGURED", s.token+" vault", "charge", time.Second)
	if inVault || s.profile != "" || field(g.root+"enable") != "0" || field(s.run+"mode-error") == "" {
		t.Fatal("failed to roll back a failed driver start")
	}
	reject = false
	step("CONFIGURED", s.token+" vault", "vault", time.Second)
	s.publish("vault-ready", "0")
	step("DISCONNECTED", "", "standard", time.Second)
	if inVault || s.profile != "" {
		t.Fatal("stayed in Vault after the application exited")
	}
	step("CONFIGURED", s.token+" hid", "standard", time.Second)
	s.publish("pad-available", "enabled")
	s.publish("touch-pad", "stale")
	step("CONFIGURED", s.token+" hid", "hid", time.Second)
	if _, err := os.Stat(s.run + "touch-pad"); inVault || s.profile != "hid" || !os.IsNotExist(err) {
		t.Fatal("pad did not start cleanly")
	}
	step("DISCONNECTED", "", "hid", time.Second)
	step("DISCONNECTED", s.token+" standard", "standard", time.Second)
	if s.profile != "" || field(g.root+"enable") != "1" {
		t.Fatal("failed to exit gamepad")
	}
}

func TestPCNoCardAndExistingBindings(t *testing.T) {
	root := t.TempDir() + "/"
	g := gadget{root: root}
	for _, name := range []string{"enable", "functions", "idVendor", "idProduct", "iProduct",
		"bDeviceClass", "bDeviceSubClass", "bDeviceProtocol", "f_mass_storage/lun0/file",
		"f_mass_storage/lun0/ro", "f_mass_storage/lun1/file"} {
		if err := os.MkdirAll(filepath.Dir(root+name), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(root+name, nil, 0600); err != nil {
			t.Fatal(err)
		}
	}
	if err := g.configure("pc"); err == nil || field(root+"functions") != "" || field(root+"f_mass_storage/lun0/file") != "" {
		t.Fatal("PC was offered with no card")
	}
	card := testCard(t, &g)
	for _, name := range []string{"f_mass_storage/lun0/file", "f_mass_storage/lun1/file"} {
		if err := g.write(name, "other-media"); err != nil {
			t.Fatal(err)
		}
		if g.configure("pc") == nil || field(root+"enable") != "0" || field(root+name) != "other-media" {
			t.Fatal("existing media exposed or modified")
		}
		if err := g.write(name, ""); err != nil {
			t.Fatal(err)
		}
	}
	if err := g.write("bDeviceClass", "2"); err != nil {
		t.Fatal(err)
	}
	if err := g.configure("pc"); err != nil {
		t.Fatal(err)
	}
	if field(root+"bDeviceClass") != "0" || field(root+"f_mass_storage/lun1/file") != "" {
		t.Fatal("stale device class or card slot")
	}
	if g.disk != card.path {
		t.Fatal("unexpected USB backing")
	}
	// Host eject followed by a mode change must release the card.
	if err := g.write(g.lun+"file", ""); err != nil {
		t.Fatal(err)
	}
	if err := g.configure("charge"); err != nil {
		t.Fatal(err)
	}
	if g.disk != "" || field(card.path) != "external card" {
		t.Fatal("card changed or still attached after eject")
	}
}

func TestTouchReportExpiry(t *testing.T) {
	pressed := [14]byte{0x10, 0x01}
	if gamepadSample(pressed, time.Millisecond) != pressed || gamepadSample(pressed, 2*time.Second) != [14]byte{} || gamepadSample(pressed, -2*time.Second) != [14]byte{} {
		t.Fatal("missing or stale controls")
	}
}

func TestVaultDoesNotRequireAndroidUSB(t *testing.T) {
	dir := t.TempDir()
	stockCalls := 0
	active, fail := false, true
	s := usbSession{run: dir + "/usb-", g: &gadget{root: dir + "/missing-android0/"},
		debug: func(on bool) error {
			if on {
				t.Fatal("started debug")
			}
			return nil
		},
		stock: func() error { stockCalls++; return os.ErrNotExist },
		hid: func(profile string, on bool) error {
			if profile != "vault" {
				t.Fatal(profile)
			}
			if on && fail {
				return os.ErrPermission
			}
			active = on
			return nil
		}}
	now := time.Unix(1600, 0)
	s.tick(now)
	token := field(s.run + "attachment")
	if token == "" || token == "unavailable" || field(s.run+"mode-state") != "charge" || stockCalls != 0 {
		t.Fatal("USB control unavailable without android0")
	}
	request := func(mode, want string, failed bool) {
		t.Helper()
		now = now.Add(time.Second)
		s.publish("mode-request", token+" "+mode)
		s.tick(now)
		err := field(s.run + "mode-error")
		if s.token != token || field(s.run+"mode-state") != want || (err != "") != failed || active != (want == "vault") {
			t.Fatalf("%s: got %q error %q active %t", mode, s.mode, err, active)
		}
		if _, err := os.Stat(s.run + "switching"); !os.IsNotExist(err) {
			t.Fatal("stuck in switching")
		}
	}
	s.publish("vault-ready", "1")
	request("vault", "charge", true)
	if field(s.run+"mode-error") != os.ErrPermission.Error() {
		t.Fatal("lost HID error")
	}
	fail = false
	request("vault", "vault", false)
	request("pc", "vault", true)
	request("charge", "charge", false)
	if stockCalls != 0 {
		t.Fatal("unexpected stock dependency")
	}
	request("debug", "charge", true)
	request("vault", "vault", false)
	if stockCalls != 1 {
		t.Fatal("repeated stock driver startup")
	}
}

func TestSDHotplugAndStaleConfirmation(t *testing.T) {
	dir := t.TempDir()
	var card sdCard
	g := &gadget{root: dir + "/", probe: func() sdCard { return card }, share: func(sdCard, bool) error { return nil }}
	for _, name := range []string{"functions", "enable", "idVendor", "idProduct", "iProduct", "f_mass_storage/lun/file", "f_mass_storage/lun/ro"} {
		if err := os.MkdirAll(filepath.Dir(g.root+name), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(g.root+name, nil, 0600); err != nil {
			t.Fatal(err)
		}
	}
	stockCalls := 0
	s := usbSession{run: dir + "/usb-", g: g, debug: func(bool) error { return nil },
		hid: func(string, bool) error { return nil }, stock: func() error { stockCalls++; return nil }}
	now := time.Unix(1700, 0)
	tick := func() { now = now.Add(time.Second); s.tick(now) }
	tick()
	if _, err := os.Stat(s.run + "pc-available"); !os.IsNotExist(err) {
		t.Fatal("advertised without media")
	}
	s.publish("mode-request", s.token+" pc")
	tick()
	if stockCalls != 0 || field(g.root+"functions") != "" {
		t.Fatal("forged request started mass storage")
	}
	card = sdCard{"/storage/.diamond-card/storage/share.img", "a"}
	tick()
	if field(s.run+"pc-available") != s.token {
		t.Fatal("failed to advertise card")
	}
	s.publish("mode-request", s.token+" pc")
	card.cid = "b"
	tick()
	if stockCalls != 0 || s.mode == "pc" {
		t.Fatal("consent carried over to replacement card")
	}
	s.publish("mode-request", s.token+" pc")
	tick()
	if s.mode != "pc" || g.disk != card.path || field(g.root+"enable") != "1" {
		t.Fatal("did not activate", field(s.run+"mode-error"))
	}
	if err := g.write(g.lun+"file", card.path+" (deleted)"); err != nil {
		t.Fatal(err)
	}
	card = sdCard{}
	tick()
	if s.mode != "charge" || field(g.root+"enable") != "0" || field(g.root+"f_mass_storage/lun/file") != "" {
		t.Fatal("card removal did not disconnect PC mode")
	}
	if _, err := os.Stat(s.run + "pc-available"); !os.IsNotExist(err) {
		t.Fatal("stale PC advertisement")
	}
	// Removal after the LUN has been bound but before enabling the UDC.
	g.card = sdCard{"/storage/.diamond-card/storage/share.img", "c"}
	g.probe = func() sdCard {
		if g.lun != "" {
			return sdCard{}
		}
		return g.card
	}
	if g.configure("pc") == nil || field(g.root+"enable") != "0" || field(g.root+"f_mass_storage/lun/file") != "" {
		t.Fatal("card loss during configuration left storage enabled")
	}
}

func TestPCDiagnosticsRequireCurrentAttachment(t *testing.T) {
	run := t.TempDir() + "/diamond-usb-"
	if pcAvailable(run) {
		t.Fatal("missing markers enabled PC mode")
	}
	for _, token := range []string{"", "1", "2"} {
		session := usbSession{run: run}
		session.publish("attachment", token)
		session.publish("pc-available", "2")
		if pcAvailable(run) != (token == "2") {
			t.Fatal("incorrect PC mode availability", token)
		}
	}
}

func TestExternalSDRequiresStockSlotAndUnmountedCard(t *testing.T) {
	for _, name := range []string{"sd_card", "mmc0:0001"} {
		t.Run(name, func(t *testing.T) { checkExternalSD(t, name) })
	}
}

func checkExternalSD(t *testing.T, cardName string) {
	sys := t.TempDir()
	slot := sys + "/devices/platform/asoc-mmc0.0/mmc_host/mmc0/" + cardName
	disk := sys + "/class/block/mmcblk0"
	write := func(path, value string) {
		t.Helper()
		if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, []byte(value+"\n"), 0600); err != nil {
			t.Fatal(err)
		}
	}
	const mounts = "1 0 93:24 / /mnt/private rw - ext4 /dev/actd rw"
	const cid = "11111111111111111111111111111111"
	write(sys+"/mountinfo", mounts)
	write(slot+"/type", "SD")
	write(slot+"/cid", cid)
	if err := os.MkdirAll(sys+"/class/block", 0700); err != nil {
		t.Fatal(err)
	}
	write(slot+"/block/mmcblk0/size", "7744512")
	if err := os.Symlink("../../devices/platform/asoc-mmc0.0/mmc_host/mmc0/"+cardName+"/block/mmcblk0", disk); err != nil {
		t.Fatal(err)
	}
	write(disk+"/dev", "179:0")
	write(sys+"/class/block/actj/dev", "93:72")
	if err := os.Symlink("../..", disk+"/device"); err != nil {
		t.Fatal(err)
	}
	probe := func() sdCard {
		return externalSD(sys, sys+"/mountinfo", func(name string, major, minor uint64) (string, error) {
			if name != "mmcblk0" || major != 179 || minor != 0 {
				t.Fatal("invalid node", name, major, minor)
			}
			return "/dev/" + name, nil
		})
	}
	if got := probe(); got != (sdCard{"/dev/mmcblk0", cid}) {
		t.Fatal(got)
	}
	for _, test := range [][2]string{
		{slot + "/type", "MMC"}, {slot + "/type", "SDIO"}, {slot + "/cid", "bad"}, {disk + "/size", "0"}, {disk + "/dev", "93:24"},
		{sys + "/mountinfo", mounts + "\n2 0 179:1 / /storage/card rw - ext4 /dev/mmcblk0p1 rw"},
	} {
		old := field(test[0])
		write(test[0], test[1])
		if probe().path != "" {
			t.Fatal("accepted", test)
		}
		write(test[0], old)
	}
	for _, other := range []string{sys + "/devices/platform/asoc-mmc1.0/mmc_host/mmc1/" + cardName, filepath.Dir(slot) + "/sd_card_backup"} {
		write(other+"/type", "SD")
		write(other+"/cid", cid)
		if err := os.Remove(disk + "/device"); err != nil {
			t.Fatal(err)
		}
		if err := os.Symlink(other, disk+"/device"); err != nil {
			t.Fatal(err)
		}
		if probe().path != "" {
			t.Fatal("accepted unexpected card path", other)
		}
	}
}

func TestPowerActionEjectsBeforeShutdown(t *testing.T) {
	run := t.TempDir() + "/usb-"
	g := &gadget{root: t.TempDir() + "/", lun: "lun/", disk: "/sd/storage/share.img"}
	if err := os.Mkdir(g.root+"lun", 0700); err != nil {
		t.Fatal(err)
	}
	for name, text := range map[string]string{"enable": "1", "lun/file": g.disk} {
		if err := os.WriteFile(g.root+name, []byte(text), 0600); err != nil {
			t.Fatal(err)
		}
	}
	closed := false
	g.share = func(_ sdCard, on bool) error {
		if on || field(g.root+"enable") != "0" || field(g.root+"lun/file") != "" || field(run+"ejected") == field(run+"shutdown") {
			t.Fatal("acknowledged poweroff before stopping USB and releasing the disk")
		}
		closed = true
		return nil
	}
	s := usbSession{g: g, run: run, mode: "pc", debug: func(bool) error { return nil }}
	s.renew(time.Now())
	s.publish("mode-state", "pc")
	s.publish("mode-request", s.token+" pc")
	s.publish("ejected", "stale")
	type result struct {
		cancel func()
		err    error
	}
	done := make(chan result, 1)
	go func() {
		cancel, err := prepareUSBShutdown(run, 3*time.Second)
		done <- result{cancel, err}
	}()
	limit := time.Now().Add(2 * time.Second)
	for field(run+"shutdown") == "unavailable" && time.Now().Before(limit) {
		time.Sleep(time.Millisecond)
	}
	s.tick(time.Now())
	response := <-done
	if response.err != nil {
		t.Fatal(response.err)
	}
	if !closed || g.lun != "" || s.mode != "charge" || field(run+"mode-request") != "unavailable" {
		t.Fatal("did not finish shutdown")
	}
	s.tick(time.Now())
	if s.mode != "charge" {
		t.Fatal("restarted USB during poweroff")
	}
	response.cancel()
	if field(run+"shutdown") != "unavailable" {
		t.Fatal("did not unlock USB after reboot failure")
	}
}

func TestShutdownWaitsForPrivateProfiles(t *testing.T) {
	run := t.TempDir() + "/usb-"
	s := usbSession{g: &gadget{}, run: run, mode: "debug"}
	s.publish("attachment", "fixture")
	s.publish("mode-state", "debug")
	s.closeProfiles = func() error { return io.ErrClosedPipe }
	done := make(chan error, 1)
	go func() {
		_, err := prepareUSBShutdown(run, 300*time.Millisecond)
		done <- err
	}()
	until := time.Now().Add(time.Second)
	for field(run+"shutdown") == "unavailable" && time.Now().Before(until) {
		time.Sleep(time.Millisecond)
	}
	if !s.shutdown(time.Now()) || field(run+"ejected") != "unavailable" {
		t.Fatal("acknowledged a busy private mount")
	}
	if err := <-done; err == nil || field(run+"shutdown") != "unavailable" {
		t.Fatal("timeout should cancel an unfinished shutdown")
	}
	s.closeProfiles = func() error { return nil }
	if err := publishRadio(run+"shutdown", "retry"); err != nil {
		t.Fatal(err)
	}
	if !s.shutdown(time.Now()) || field(run+"ejected") != "retry" || field(run+"closing-profiles") != "unavailable" {
		t.Fatal("shutdown retry did not release the private mount")
	}
}

func TestPowerActionWithoutUSBWorker(t *testing.T) {
	run := t.TempDir() + "/idle-"
	cancel, err := prepareUSBShutdown(run, 0)
	if err != nil {
		t.Fatal(err)
	}
	cancel()
	if publishRadio(run+"attachment", "1") != nil || publishRadio(run+"mode-state", "pc") != nil {
		t.Fatal("fixture")
	}
	if _, err := prepareUSBShutdown(run, 0); err == nil {
		t.Fatal("acknowledged a disk with no release")
	}
	if field(run+"shutdown") != "unavailable" {
		t.Fatal("request left pending")
	}
}
