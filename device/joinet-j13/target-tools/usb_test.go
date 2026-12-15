// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bytes"
	"context"
	"io"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"testing"
	"time"
)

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
	key := ""
	prompts := 0
	session := debugSession{trusted: &key, read: func(cmd string) string { return cmd + " response\n" },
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
	if err := cmd.Wait(); err != nil || key != "" || prompts != 1 {
		t.Fatalf("host protocol %v, prompts %d, paired %t: %s", err, prompts, key != "", logs.String())
	}
}

func TestPCModeReadOnlyAndDetach(t *testing.T) {
	for _, path := range []string{"f_mass_storage/lun0/", "../f_mass_storage/lun/"} {
		t.Run(path, func(t *testing.T) {
			dir := t.TempDir()
			g := gadget{root: dir + "/android0/", disk: dir + "/pc.img"}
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
			if field(g.root+"functions") != "mass_storage" || field(g.root+path+"ro") != "1" || field(g.root+path+"file") != g.disk {
				t.Fatal("PC did not bind status disk read-only")
			}
			if st, err := os.Stat(g.disk); err != nil || st.Size() != 4<<20 || st.Mode().Perm() != 0600 {
				t.Fatal("unexpected PC disk", st, err)
			}
			if err := g.configure("standard"); err != nil {
				t.Fatal(err)
			}
			if field(g.root+path+"file") != "" || field(g.root+"../f_acm/instances") != "1" {
				t.Fatal("status disk was not released before ACM")
			}
			if _, err := os.Stat(g.disk); !os.IsNotExist(err) {
				t.Fatal("status file retained", err)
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

func TestUSBSessionSoftwareSwitch(t *testing.T) {
	dir := t.TempDir()
	g := &gadget{root: dir + "/android0/", disk: dir + "/status.img"}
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
	if debug || field(g.root+"f_mass_storage/lun/ro") != "1" {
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
	step("CONNECTED", s.token+" pc", "standard", time.Second)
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
	if _, err := os.Stat(g.disk); !inVault || !os.IsNotExist(err) {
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
	step("CONFIGURED", s.token+" vault", "standard", time.Second)
	if inVault || s.profile != "" || field(g.root+"enable") != "1" || field(s.run+"mode-error") == "" {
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
	g := gadget{root: root, disk: root + "pc.img"}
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
	disk, err := os.ReadFile(g.disk)
	if err != nil || !bytes.Contains(disk, []byte("USB PC mode")) || bytes.Contains(disk, []byte("Vault")) {
		t.Fatal("unexpected public disk contents")
	}
	// Host eject followed by a mode change must release the backing image.
	if err := g.write(g.lun+"file", ""); err != nil {
		t.Fatal(err)
	}
	if err := g.configure("charge"); err != nil {
		t.Fatal(err)
	}
	if _, err := os.Stat(g.disk); !os.IsNotExist(err) {
		t.Fatal("stale disk after eject")
	}
}

func TestTouchReportExpiry(t *testing.T) {
	pressed := [14]byte{0x10, 0x01}
	if gamepadSample(pressed, time.Millisecond) != pressed || gamepadSample(pressed, 2*time.Second) != [14]byte{} || gamepadSample(pressed, -2*time.Second) != [14]byte{} {
		t.Fatal("missing or stale controls")
	}
}
