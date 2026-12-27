// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/sha256"
	"crypto/x509"
	"encoding/binary"
	"encoding/pem"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"testing"
	"time"
)

func TestUpdatePaths(t *testing.T) {
	for _, name := range []string{"../component.ctw", "full/component.ctw", "usr-bin/component.ctw", "virtua/../component.ctw", "windows/boot.img", "system-runtime/apps.ctw", "android-runtime/" + strings.Repeat("z", 64) + ".ctw"} {
		if updateFile(name, 123) {
			t.Fatal(name)
		}
	}
	if !updateFile("virtua/component.ctw", 200) || updateFile("virtua/component.ctw", 1<<30) ||
		!updateFile("system-runtime/"+strings.Repeat("a", 64)+".ctw", blockSize+17) {
		t.Fatal("invalid transfer boundaries")
	}
}

func TestPayloadWindowsAndLegacyFile(t *testing.T) {
	body := bytes.Repeat([]byte("x"), blockSize+17)
	for _, stream := range []bool{false, true} {
		var out, replies bytes.Buffer
		deadlines := 0
		l := updateLink{
			reader: bufio.NewReader(io.MultiReader(bytes.NewReader(body), strings.NewReader("COMMIT\n"))),
			writer: &replies, idle: 10 * time.Second,
			deadline: func(time.Time) error { deadlines++; return nil },
		}
		if err := l.payload(context.Background(), &out, uint64(len(body)), stream); err != nil {
			t.Fatal(err)
		}
		windows := (len(body) + transferWindow - 1) / transferWindow
		line, err := l.reader.ReadString('\n')
		if deadlines < windows || !bytes.Equal(body, out.Bytes()) || err != nil || line != "COMMIT\n" {
			t.Fatal("incomplete payload or command overread")
		}
		if !stream {
			windows = 0
		}
		if replies.String() != strings.Repeat("READY\n", windows) {
			t.Fatal("wrong flow control for sender")
		}
	}
}

func TestInterruptedWindowAndFailedSyncStopImport(t *testing.T) {
	var out, replies bytes.Buffer
	l := updateLink{
		reader:   bufio.NewReader(strings.NewReader("incomplete")),
		writer:   &replies,
		deadline: func(time.Time) error { return nil },
		idle:     time.Second,
	}
	if err := l.payload(context.Background(), &out, transferWindow, true); err == nil ||
		out.Len() != 0 || replies.String() != "READY\n" {
		t.Fatal("accepted a partial window")
	}
	failure := fmt.Errorf("card sync failed")
	pending := make(chan error, 1)
	pending <- failure
	syncer := importSync{pending}
	if err := saveWithSync(filepath.Join(t.TempDir(), "part"), func(*os.File) error { return nil }, &syncer); err != failure {
		t.Fatalf("previous sync error lost: %v", err)
	}
	if err := syncer.finish(); err != nil {
		t.Fatal(err)
	}
}

// Exercise the real Python sender, OpenSSH proof and signed payload over TCP.
// The fixture substitutes a loopback endpoint, an isolated pairing store,
// a temporary app image inventory and an ordinary directory for the SD mount.
func TestPairedLocalUpdater(t *testing.T) {
	for _, tool := range []string{"ssh-keygen", "python3", "openssl"} {
		if _, err := exec.LookPath(tool); err != nil {
			t.Skip(tool + " unavailable")
		}
	}
	if _, err := os.Stat("../app_update.py"); err != nil {
		t.Skip("host tool absent")
	}
	for _, pair := range [][2]string{{"j36-ultra", "arm"}, {"joinet-j13", "arm"}, {"alcatel-pixi7", "arm"}, {"alcatel-pixi7", "arm64"}} {
		t.Run(pair[0]+"/"+pair[1], func(t *testing.T) {
			testBoardTransfer(t, pair[0], pair[1])
		})
	}
}

func testBoardTransfer(t *testing.T, board, arch string) {
	f := newFixture(t, board, arch)
	base, src := t.TempDir(), t.TempDir()
	f.componentDir = filepath.Join(base, ".diamond-ctw")
	public, err := x509.MarshalPKIXPublicKey(f.key)
	if err != nil {
		t.Fatal(err)
	}
	write := func(path string, data []byte) {
		t.Helper()
		if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
			t.Fatal(err)
		}
		if err := os.WriteFile(path, data, 0600); err != nil {
			t.Fatal(err)
		}
	}
	write(filepath.Join(src, "key.pem"), pem.EncodeToMemory(&pem.Block{Type: "PUBLIC KEY", Bytes: public}))
	bootPath := f.sign(boot, 12, []byte("ANDROID!dashboard"))
	write(filepath.Join(src, "update.ctw"), f.files[bootPath])
	for _, slug := range []string{systemRuntime, launcherRuntime, windowsRuntime, "virtua", "openxcloud",
		"android-runtime", "windows", "aurora-store"} {
		payload := bytes.Repeat([]byte(slug), 7000)
		if slug == launcherRuntime {
			// Reconstruct the first block from installed data. Force the
			// sender to supply a compressed replacement for the second.
			payload = bytes.Repeat([]byte("payload"), blockSize/7+8192)
		}
		path := "opt/diamond/runtime/usr/bin/" + slug
		header := make([]byte, 16)
		binary.LittleEndian.PutUint16(header, 1)
		binary.LittleEndian.PutUint16(header[2:], uint16(len(path)))
		binary.LittleEndian.PutUint32(header[4:], 0755)
		binary.LittleEndian.PutUint64(header[8:], uint64(len(payload)))
		if slug == launcherRuntime || slug == "virtua" {
			installed := bytes.Clone(payload)
			if slug == launcherRuntime {
				installed[len(installed)-1] ^= 1
			}
			write(filepath.Join(base, path), installed)
		}
		payload = append(append(header, path...), payload...)
		item := f.signComponent(slug, 11, payload)
		for path, data := range f.files {
			if strings.HasPrefix(path, item.path("")) {
				write(filepath.Join(src, slug, filepath.Base(path)), data)
			}
		}
		if slug == systemRuntime {
			signed := f.files[item.path(componentIndex)]
			digest := sha256.Sum256(signed[24 : len(signed)-64])
			write(filepath.Join(base, "etc", "diamond-component-content"), []byte(fmt.Sprintf("%s %x\n", slug, digest)))
		}
	}
	modes := []string{"install"}
	if board == "j36-ultra" {
		modes = append(modes, "check", "unpaired", "revoked", "dashboard", "pending", "recover", "revoked-recovery")
	}
	for _, mode := range modes {
		t.Run(mode, func(t *testing.T) {
			media := t.TempDir()
			if mode == "pending" || mode == "recover" || mode == "revoked-recovery" {
				version := uint64(9)
				if mode == "pending" {
					version = 13
				}
				path := f.sign(boot, version, []byte("ANDROID!previous"))
				write(filepath.Join(media, "update", "update.ctw"), f.files[path])
				dir, err := openDir(filepath.Join(media, "update"))
				if err != nil {
					t.Fatal(err)
				}
				if err := f.mark(dir, offer{Boot: f.o.Boot}); err != nil {
					t.Fatal(err)
				}
				dir.Close()
			}
			ctx, cancel := context.WithTimeout(context.Background(), 20*time.Second)
			defer cancel()
			listener, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: net.IPv4(127, 0, 0, 1)})
			if err != nil {
				t.Fatal(err)
			}
			defer listener.Close()
			udp, err := net.ListenUDP("udp4", &net.UDPAddr{IP: net.IPv4(127, 0, 0, 1), Port: listener.Addr().(*net.TCPAddr).Port})
			if err != nil {
				t.Fatal(err)
			}
			defer udp.Close()
			go f.discovery(udp, net.IP.IsLoopback)
			listener.SetDeadline(time.Now().Add(10 * time.Second))
			const script = `
import sys
sys.path.insert(0, '..')
import app_update as app
app.PUBLIC_KEY = app.Path(sys.argv[1]) / 'key.pem'
app.PORT = int(sys.argv[2])
app.broadcasts = lambda: {'127.0.0.1'}
app.NETWORKS = (app.ipaddress.ip_network('127.0.0.0/8'),)
app.debug.host_identity(True)
mode = sys.argv[3]
targets = ['dashboard'] if mode in ('dashboard', 'pending') else ['virtua', 'xbox']
options = ['--recover'] if mode in ('recover', 'revoked-recovery') else [*targets, '--source', sys.argv[1]]
sys.argv = ['app_update.py', sys.argv[4], '--arch', sys.argv[5], *options] + (['--check'] if mode=='check' else [])
app.main()
`
			cmd := exec.CommandContext(ctx, "python3", "-B", "-c", script, src, fmt.Sprint(listener.Addr().(*net.TCPAddr).Port), mode, board, arch)
			cmd.Env = append(os.Environ(), "XDG_CONFIG_HOME="+base)
			var output bytes.Buffer
			cmd.Stdout, cmd.Stderr = &output, &output
			if err := cmd.Start(); err != nil {
				t.Fatal(err)
			}
			conn, err := listener.Accept()
			if err != nil {
				cmd.Wait()
				t.Fatalf("%v: %s", err, &output)
			}
			defer conn.Close()
			checks, staged := 0, false
			link := updateLink{bufio.NewReader(conn), conn, conn.SetReadDeadline,
				func(string) bool {
					checks++
					return mode != "unpaired" && (!strings.HasPrefix(mode, "revoked") || checks == 1)
				},
				func() (*os.File, error) { return openDir(media) }, func() { staged = true }, 10 * time.Second}
			err = f.receiveUpdate(ctx, installed{10, 9}, link)
			if err != nil {
				fmt.Fprintln(conn, "ERR", err)
			} else {
				fmt.Fprintln(conn, "DONE")
			}
			cmdErr := cmd.Wait()
			reject := mode == "unpaired" || strings.HasPrefix(mode, "revoked") || mode == "pending"
			if staged != (mode == "install" || mode == "dashboard") {
				t.Fatalf("unexpected restart notification: %t, result: %v", staged, err)
			}
			if (err != nil) != reject || (cmdErr != nil) != reject || (mode == "revoked" && checks != 2) {
				t.Fatalf("session: %v, sender: %v\n%s", err, cmdErr, &output)
			}
			files, err := os.ReadDir(media)
			if err != nil {
				t.Fatal(err)
			}
			if mode == "check" && !strings.Contains(output.String(), "Update drive ready") {
				t.Fatal(output.String())
			}
			if mode == "recover" || mode == "revoked-recovery" || mode == "pending" {
				if len(files) != 1 || (mode == "recover" && !strings.HasPrefix(files[0].Name(), ".diamond-installed-")) ||
					(mode != "recover" && files[0].Name() != "update") || strings.Contains(output.String(), "Sending dashboard") ||
					(mode == "pending" && !strings.Contains(output.String(), "pending update.ctw version 13")) {
					t.Fatal(files, output.String())
				}
				return
			}
			if mode == "dashboard" {
				got, err := os.ReadFile(filepath.Join(media, "update", "update.ctw"))
				if err != nil || !bytes.Equal(got, f.files[bootPath]) {
					t.Fatalf("dashboard not staged: %v", err)
				}
				return
			}
			if mode != "install" {
				if len(files) != 0 {
					t.Fatal("non-installing session left data", files)
				}
				return
			}
			if len(files) != 1 || files[0].Name() != "update" {
				t.Fatal("unexpected staged data", files)
			}
			for _, expected := range []string{"launcher-runtime  2 blocks received  1 reused",
				"virtua  1 block received  1 reused", "openxcloud  1 block received  0 reused"} {
				if !strings.Contains(output.String(), expected) {
					t.Fatalf("missing %q in %s", expected, &output)
				}
			}
			for _, name := range []string{"virtua", "openxcloud", launcherRuntime, receipt} {
				if _, err := os.Stat(filepath.Join(media, "update", name)); err != nil {
					t.Fatal(err)
				}
			}
			if _, err := os.Stat(filepath.Join(media, "update", systemRuntime)); !os.IsNotExist(err) {
				t.Fatal("sent unchanged runtime")
			}
		})
	}
}
