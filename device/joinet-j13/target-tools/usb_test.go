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
