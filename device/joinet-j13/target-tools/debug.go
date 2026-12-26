// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"diamond/debugbridge"

	"bufio"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/hex"
	"encoding/json"
	"fmt"
	"io"
	"net"
	"os"
	"os/exec"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

type debugSession struct {
	nonce    []byte
	proved   string
	hosts    debugHosts
	guard    *os.File
	name     string
	expires  time.Time
	approval <-chan bool
	consent  func(string, string) <-chan bool
	read     func(string) string
	transfer *debugbridge.Transfer
}

func signedChallenge(nonce []byte) []byte {
	// OpenSSH ssh-keygen -Y sign -n diamond-usb, SHA-512 message hash.
	hash := sha512.Sum512(nonce)
	return append([]byte("SSHSIG\x00\x00\x00\x0bdiamond-usb\x00\x00\x00\x00\x00\x00\x00\x06sha512\x00\x00\x00\x40"), hash[:]...)
}

func pairPrompt(ctx context.Context, key, name string) <-chan bool {
	answer := make(chan bool, 1)
	go func() {
		defer close(answer)
		const dir = "/run/diamond-usb-debug/launch"
		// The dashboard accepts only decimal launch identifiers, even
		// when the RTC has not yet been set to a post-1970 date.
		path := fmt.Sprintf("%s.%d.%d", dir, os.Getpid(), uint64(time.Now().UnixNano()))
		addr := func(path string) *net.UnixAddr { return &net.UnixAddr{Name: path, Net: "unixgram"} }
		socket, err := net.DialUnix("unixgram", addr(path), addr(dir))
		if err != nil {
			return
		}
		defer os.Remove(path)
		defer socket.Close()
		if os.Chmod(path, 0600) != nil {
			return
		}
		stop := context.AfterFunc(ctx, func() { socket.Close() })
		defer stop()
		socket.SetDeadline(time.Now().Add(60 * time.Second))
		digest := sha256.Sum256([]byte(key))
		if _, err = fmt.Fprintf(socket, "PAIR %x %s", digest[:12], name); err != nil {
			return
		}
		var data [128]byte
		n, err := socket.Read(data[:])
		answer <- err == nil && string(data[:n]) == "allow"
	}()
	return answer
}

func (s *debugSession) endPrompt() {
	if s.guard != nil {
		s.guard.Close()
		s.guard = nil
	}
	s.name = ""
	s.approval = nil
}

func (s *debugSession) reply(command string) (string, bool) {
	switch command {
	case "hello":
		s.nonce = nil
		s.proved = ""
		s.endPrompt()
		return "Diamond J13 debug 1\n", true
	case "identity":
		return "Name: Joinet J13\nPlatform: linux\nArchitecture: armv7hf\n", true
	case "capabilities":
		if s.transfer != nil {
			return "identity-v1 pair-v1 app-update-v1 " + debugbridge.Capabilities + "\n", true
		}
		return "identity-v1 pair-v1 flash-diagnostics\n", true
	case "challenge":
		s.proved = ""
		s.endPrompt()
		s.nonce = make([]byte, 32)
		if _, err := rand.Read(s.nonce); err != nil {
			s.nonce = nil
			return "No entropy", false
		}
		s.expires = time.Now().Add(30 * time.Second)
		return hex.EncodeToString(s.nonce), true
	}
	if time.Now().After(s.expires) {
		s.endPrompt()
		return "Request expired", false
	}
	if strings.HasPrefix(command, "prove ") {
		s.endPrompt()
		fields := strings.Fields(command)
		nonce := s.nonce
		s.nonce = nil
		s.proved = ""
		if len(fields) != 3 || len(nonce) != 32 {
			return "Challenge required", false
		}
		key, e := hex.DecodeString(fields[1])
		sig, e2 := hex.DecodeString(fields[2])
		if e != nil || e2 != nil || len(key) != ed25519.PublicKeySize || !ed25519.Verify(key, signedChallenge(nonce), sig) {
			return "Invalid proof", false
		}
		s.proved = string(key)
		s.expires = time.Now().Add(75 * time.Second)
		if s.hosts.known(s.proved) {
			return "trusted", true
		}
		return "unpaired", true
	}
	if s.proved == "" {
		return "Authenticate first", false
	}
	if command == "pair-result" && s.approval != nil {
		select {
		case allowed := <-s.approval:
			defer s.endPrompt()
			if !allowed {
				s.proved = ""
				return "Pairing declined", false
			}
			if err := s.hosts.approve(s.guard, s.proved, s.name); err != nil {
				s.proved = ""
				return "Could not save pairing", false
			}
			if s.hosts.store == s.hosts.temporary {
				return "paired for this boot", true
			}
			return "paired", true
		default:
			return "pending", true
		}
	}
	if strings.HasPrefix(command, "pair ") && s.approval == nil {
		name := strings.TrimSpace(command[5:])
		if len(name) == 0 || len(name) > 63 || !utf8.ValidString(name) || strings.IndexFunc(name, unicode.IsControl) >= 0 {
			return "Invalid name", false
		}
		if s.hosts.known(s.proved) {
			return "Already paired", false
		}
		guard, err := openHosts(s.hosts.temporary)
		if err != nil {
			return "Pairing storage unavailable", false
		}
		s.guard, s.name = guard, name
		s.approval = s.consent(s.proved, name)
		return "pending", true
	}
	if !s.hosts.known(s.proved) {
		return "Pair this computer first", false
	}
	switch command {
	case "unpair":
		if s.hosts.forget(s.proved) != nil {
			return "Could not remove pairing", false
		}
		s.proved = ""
		return "Unpaired\n", true
	case "status", "usb", "power", "kernel", "wifi", "storage", "services", "pc-log":
		return s.read(command), true
	}
	return "Unknown diagnostic", false
}

// Report the same per-attachment decision as the USB menu. Never send
// the CID or offer the disk to a host as part of diagnostics.
func pcAvailable(run string) bool {
	token := field(run + "attachment")
	return token != "" && token != "unavailable" && field(run+"pc-available") == token
}

func diagnostics(command string) string {
	switch command {
	case "usb":
		return "Mode: " + field("/run/diamond-usb-mode-state") + "\nUSB: " + field(android+"state") + "\nFunctions: " + field(android+"functions") + "\n"
	case "power":
		return fmt.Sprintf("%+v\n", batteryReport(os.DirFS("/")))
	case "services":
		return "Performance: " + performanceReport(os.DirFS("/")) + "\n" +
			recentLauncherEvents() + "Dashboard: " + field("/run/diagnostics/dashboard-heartbeat") +
			"\nDashboard CPU: " + field("/run/diagnostics/dashboard-cpu-timing.json") +
			"\n" + diagnostics("power") + diagnostics("storage")
	case "kernel":
		return field("/proc/version") + "\n" + field("/run/diagnostics/modules.log") + "\n"
	case "wifi":
		wifi := wifiLink(os.DirFS("/"))
		return fmt.Sprintf("Interface: %s\nConnected: %t\n", wifi.Interface, wifi.Connected)
	case "storage":
		state := field("/run/diamond-apps-state")
		if state == "failed" {
			if step := field("/run/diamond-apps-failure"); step != "unavailable" {
				state += " at " + step
			}
		}
		launcher := field("/run/diamond-launcher-status")
		if launcher == "unavailable" && state == "ready" {
			launcher = "installed"
		}
		profiles := "idle"
		if field("/run/diamond-sd-profiles") != "unavailable" {
			profiles = "active"
		}
		return "Vault storage: " + field("/run/diamond-j13-vault-storage") + "\nApps: " + state +
			"\nApps release: " + field("/run/diamond-apps-ready") + "\nLaunchers: " + launcher +
			"\nSD profiles: " + profiles + "\nLast SD worker error: " + field("/run/diamond-sd-worker-error") + "\n" + diagnostics("pc-log")
	case "pc-log":
		return fmt.Sprintf("SD: %s\nPC Mode available: %t\n%s\n", field("/run/diamond-sd-status"), pcAvailable("/run/diamond-usb-"), field("/run/diamond-usb-mode-error"))
	}
	// The boot snapshot predates the first ATC260x sample on this board.
	drivers, err := json.Marshal(driverReport(os.DirFS("/")))
	if err != nil {
		return "Driver diagnostics unavailable\n"
	}
	return "Joinet J13\n" + string(drivers) +
		"\nPowerVR: " + field("/run/diagnostics/powervr.log") +
		"\nRenderer: " + field("/run/diamond-j13-renderer") +
		"\nDashboard: " + field("/run/diagnostics/dashboard-heartbeat") +
		"\nDashboard CPU: " + field("/run/diagnostics/dashboard-cpu-timing.json") +
		"\n" + diagnostics("usb") + diagnostics("wifi") + diagnostics("storage")
}

func serveDebug(ctx context.Context, tty io.ReadWriter) {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel() // Expire any pending on-screen request when the serial link closes.
	s := debugSession{hosts: boardHosts(), read: diagnostics, consent: func(pub, name string) <-chan bool { return pairPrompt(ctx, pub, name) }}
	s.serve(ctx, tty)
}

func (s *debugSession) serve(ctx context.Context, tty io.ReadWriter) {
	defer s.endPrompt()
	defer func() {
		if s.transfer != nil {
			s.transfer.Close()
		}
	}()
	reader := bufio.NewReaderSize(tty, 1024)
	for ctx.Err() == nil {
		line, err := reader.ReadSlice('\n')
		if err != nil {
			return
		}
		request := strings.TrimSuffix(string(line[:len(line)-1]), "\r")
		if command, ok := strings.CutPrefix(request, "MIXDBG/2 "); ok {
			// A paired host can be revoked while a package is in flight.
			// Check the record again for every file, commit and launch.
			if s.transfer == nil || time.Now().After(s.expires) || !s.hosts.known(s.proved) {
				if s.transfer != nil {
					s.transfer.Close()
					s.transfer = nil
				}
				message := "Pair this computer and check deployment storage"
				if _, err = fmt.Fprintf(tty, "MIXDBG/2 ERR %d\n%s", len(message), message); err != nil {
					return
				}
			} else if command == "CTW" {
				port, ok := tty.(*os.File)
				if !ok || reader.Buffered() != 0 || s.transfer.Command("") != nil {
					return
				}
				cmd := exec.CommandContext(ctx, "/opt/diamond/runtime/usr/bin/diamond-ota", "receive", "joinet-j13", "arm")
				cmd.Stdin, cmd.Stdout = port, port
				if _, err = io.WriteString(tty, "MIXDBG/2 OK 0\n"); err != nil || cmd.Run() != nil {
					return
				}
			} else if command == "" || s.transfer.Command(command) != nil {
				return
			} else {
				// A single file can take longer than the idle timeout.
				s.expires = time.Now().Add(75 * time.Second)
			}
			continue
		}
		cmd, ok := strings.CutPrefix(request, "MIXDBG/1 ")
		if !ok {
			continue
		}
		if cmd == "capabilities" && s.transfer == nil {
			if port, ok := tty.(*os.File); ok {
				s.transfer, _ = debugbridge.Start(ctx, "/opt/diamond/bin/diamond-debug-transfer", port)
			}
		}
		if s.transfer != nil && (cmd == "hello" || cmd == "challenge" || cmd == "unpair") {
			if s.transfer.Command("") != nil {
				return
			}
		}
		body, ok := s.reply(cmd)
		status := "OK"
		if !ok {
			status = "ERR"
		}
		if len(body) > 65536 {
			body = body[:65536]
		}
		if err = writeReply(tty, status, body); err != nil {
			return
		}
	}
}

// The Actions ACM function can lose one high-speed packet when a single
// reply exceeds its 2 KiB queue. Keep the same length-prefixed protocol,
// with a short transfer and time for the controller to drain each write.
func writeReply(tty io.Writer, status, body string) error {
	reply := fmt.Sprintf("MIXDBG/1 %s %d\n%s", status, len(body), body)
	for len(reply) > 0 {
		n, err := io.WriteString(tty, reply[:min(480, len(reply))])
		if err != nil {
			return err
		}
		if n == 0 {
			return io.ErrShortWrite
		}
		reply = reply[n:]
		if len(reply) > 0 {
			time.Sleep(2 * time.Millisecond)
		}
	}
	return nil
}
