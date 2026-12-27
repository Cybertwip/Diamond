// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// The update endpoint exposes only signed CTW staging. The J36 video
// listener has its own protocol, authorization namespace and connection.
package main

import (
	"bufio"
	"bytes"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/sha512"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"syscall"
	"time"
)

const updatePort = ":47784"
const updateProtocol = "DIAMOND-OTA/1"
const transferWindow = 256 << 10

type localInventory struct {
	*componentInventory
	Boot uint64 `json:"boot,string"`
}

func privateRecord(path string, directory bool) bool {
	st, err := os.Lstat(path)
	return err == nil && st.Mode().Perm()&0077 == 0 &&
		st.Sys().(*syscall.Stat_t).Uid == uint32(os.Geteuid()) &&
		(directory && st.IsDir() || !directory && st.Mode().IsRegular() && st.Size() > 0)
}

// These records are created exclusively by the on-device USB pairing prompt.
func (c *client) paired(key string) bool {
	temp := "/run/diamond-usb-debug/paired-hosts"
	ready, _ := os.ReadFile("/run/diamond-preferences-ready")
	var store string
	switch c.board {
	case "j36-ultra":
		temp = "/run/j36/paired-hosts"
		if strings.TrimSpace(string(ready)) == "1" {
			store = "/run/diamond-userdata/diamond/paired-hosts"
		}
	case "joinet-j13":
		if strings.TrimSpace(string(ready)) == "actd" {
			temp = "/mnt/private/.diamond-settings/paired-hosts"
		}
		if !privateRecord(filepath.Dir(temp), true) || !privateRecord(temp, true) {
			return false
		}
		st, err := os.Lstat(filepath.Join(temp, key))
		return err == nil && st.Mode().IsRegular() && st.Mode().Perm() == 0600 &&
			st.Size() > 0 && st.Size() <= 63 && st.Sys().(*syscall.Stat_t).Nlink == 1 &&
			st.Sys().(*syscall.Stat_t).Uid == uint32(os.Geteuid())
	case "alcatel-pixi7":
		if strings.TrimSpace(string(ready)) == "emmc" && privateRecord("/run/diamond-data/system", true) {
			store = "/run/diamond-data/system/usb-debug/paired-hosts"
		}
	}
	for _, dir := range []string{temp, store} {
		if dir != "" && privateRecord(dir, true) && privateRecord(filepath.Join(dir, key), false) {
			return true
		}
	}
	return false
}

// OpenSSH ssh-keygen -Y sign -n diamond-ota -O hashalg=sha512. Use a different
// namespace from USB debug so a challenge on one link cannot authorize the other.
func updateProof(public []byte, signature string, message []byte) bool {
	sig, err := hex.DecodeString(signature)
	return err == nil && hostProof("diamond-ota", public, sig, message)
}

func hostProof(namespace string, public, sig, message []byte) bool {
	if len(public) != ed25519.PublicKeySize {
		return false
	}
	digest := sha512.Sum512(message)
	prefix := binary.BigEndian.AppendUint32([]byte("SSHSIG"), uint32(len(namespace)))
	prefix = append(prefix, namespace...)
	prefix = append(prefix, "\x00\x00\x00\x00\x00\x00\x00\x06sha512\x00\x00\x00\x40"...)
	return ed25519.Verify(public, append(prefix, digest[:]...), sig)
}

func updateMedia() (*os.File, error) {
	mounts, err := os.ReadFile("/proc/mounts")
	if err != nil {
		return nil, err
	}
	for _, line := range strings.Split(string(mounts), "\n") {
		fields := strings.Fields(line)
		if len(fields) < 4 || !(fields[1] == "/run/diamond-library-card" || strings.HasPrefix(fields[1], "/storage/")) {
			continue
		}
		if media, err := openMedia(strings.ReplaceAll(fields[1], "\\040", " ")); err == nil {
			return media, nil
		}
	}
	return nil, errors.New("insert a writable SD card or USB drive for update staging")
}

func updateFile(name string, size uint64) bool {
	slug, file, ok := strings.Cut(name, "/")
	if !ok || size == 0 || dependencies[slug] == nil && !slices.Contains(runtimes, slug) {
		return false
	}
	if file == componentIndex {
		return size <= maxJSON
	}
	if len(file) != 68 || !strings.HasSuffix(file, ".ctw") || size > blockSize+17 {
		return false
	}
	_, err := hex.DecodeString(file[:64])
	return err == nil && strings.ToLower(file) == file
}

type updateLink struct {
	reader   *bufio.Reader
	writer   io.Writer
	deadline func(time.Time) error
	paired   func(string) bool
	media    func() (*os.File, error)
	staged   func()
	idle     time.Duration
}

// A long transfer on slow storage can exceed a fixed session deadline
// even while blocks keep arriving. Bound individual replies instead.
type updateOutput struct {
	io.Writer
	setDeadline func(time.Time) error
}

func (out updateOutput) Write(data []byte) (int, error) {
	if err := out.setDeadline(time.Now().Add(30 * time.Second)); err != nil {
		return 0, err
	}
	return out.Writer.Write(data)
}

func (l updateLink) command(timeout time.Duration) ([]string, error) {
	if err := l.deadline(time.Now().Add(timeout)); err != nil {
		return nil, err
	}
	line, err := l.reader.ReadSlice('\n')
	if err != nil {
		return nil, err
	}
	return strings.Split(string(line[:len(line)-1]), " "), nil
}

// Limit both compressed and raw reads to this frame. USB senders wait for
// credit per window. TCP streams continuously under socket backpressure.
type frameReader struct {
	link         updateLink
	ctx          context.Context
	left, credit uint64
	stream       bool
}

func (r *frameReader) Read(p []byte) (int, error) {
	if r.left == 0 {
		return 0, io.EOF
	}
	if err := r.ctx.Err(); err != nil {
		return 0, err
	}
	if r.credit == 0 {
		if r.stream {
			if _, err := fmt.Fprintln(r.link.writer, "READY"); err != nil {
				return 0, err
			}
		}
		r.credit = min(r.left, transferWindow)
	}
	// Only time spent waiting for input counts, never media writes.
	if err := r.link.deadline(time.Now().Add(r.link.idle)); err != nil {
		return 0, err
	}
	if err := r.ctx.Err(); err != nil {
		return 0, err
	}
	n, err := r.link.reader.Read(p[:min(len(p), int(r.credit))])
	r.credit -= uint64(n)
	r.left -= uint64(n)
	return n, err
}

func (l updateLink) payload(ctx context.Context, out io.Writer, size uint64, stream bool) error {
	r := frameReader{link: l, ctx: ctx, left: size, stream: stream}
	buf := make([]byte, min(size, transferWindow))
	for r.left > 0 {
		part := buf[:min(r.left, transferWindow)]
		if _, err := io.ReadFull(&r, part); err != nil {
			return err
		}
		n, err := out.Write(part)
		if err != nil {
			return err
		}
		if n != len(part) {
			return io.ErrShortWrite
		}
	}
	return nil
}

func (c client) receiveUpdate(ctx context.Context, current installed, l updateLink) error {
	nonce := make([]byte, 32)
	if _, err := rand.Read(nonce); err != nil {
		return err
	}
	hello := fmt.Sprintf("%s %s %s %x", updateProtocol, c.board, c.arch, nonce)
	if _, err := fmt.Fprintln(l.writer, hello); err != nil {
		return err
	}
	fields, err := l.command(10 * time.Second)
	if err != nil {
		return err
	}
	if len(fields) != 3 || fields[0] != "AUTH" {
		return errors.New("expected update authorization")
	}
	key := fields[1]
	public, err := hex.DecodeString(key)
	if err != nil || !updateProof(public, fields[2], []byte(hello)) || !l.paired(key) {
		return errors.New("pair this computer first using diamond-debug pair")
	}
	inventory, err := c.installedComponents(current.apps)
	if err != nil {
		return err
	}
	// Degrade to compressed transfers when the installed volume is absent.
	reuse := blockReuse{indexes: make(map[string]*manifest)}
	reply := struct {
		localInventory
		Window  int `json:"window_bytes"`
		Zlib    int `json:"zlib"`
		Reuse   int `json:"reuse,omitempty"`
		Staging int `json:"staging"`
	}{localInventory: localInventory{inventory, current.boot}, Window: transferWindow, Zlib: 1, Staging: 1}
	if c.componentDir != "" {
		if root, err := openDir(filepath.Dir(c.componentDir)); err == nil {
			defer root.Close()
			reuse.root = root
			reply.Reuse = 1
		}
	}
	if err = json.NewEncoder(l.writer).Encode(reply); err != nil {
		return err
	}
	fields, err = l.command(2 * time.Minute)
	if err != nil {
		return err
	}
	if slices.Equal(fields, []string{"QUIT"}) {
		return nil
	}
	// A sender can declare a candidate version to avoid transmitting a stale
	// package. This value is discarded before import. Older senders give no
	// hint, so defer their pending-version decision to commit.
	var incoming uint64
	if len(fields) >= 2 && (fields[0] == "CHECK" || fields[0] == "BEGIN") && fields[len(fields)-1] != "DASHBOARD" {
		incoming, err = decimal(fields[len(fields)-1])
		if err != nil || incoming == 0 {
			return errors.New("invalid candidate update version")
		}
		fields = fields[:len(fields)-1]
	}
	dashboard := slices.Equal(fields, []string{"BEGIN", "DASHBOARD"})
	check := slices.Equal(fields, []string{"CHECK"})
	recover := len(fields) == 2 && fields[0] == "RECOVER"
	if recover && !updateProof(public, fields[1], []byte(hello+" RECOVER")) {
		return errors.New("update recovery authorization failed")
	}
	if !check && !recover && !dashboard && !slices.Equal(fields, []string{"BEGIN"}) {
		return errors.New("expected BEGIN")
	}
	media, err := l.media()
	if err != nil {
		return err
	}
	defer media.Close()
	// Reject blocked drives before the first OK. The commit path still
	// reopens and verifies the entire previous download under an exclusive lock.
	if !recover && !check && incoming == 0 {
		incoming = ^uint64(0)
	}
	status, err := c.checkMedia(ctx, media, current, incoming, recover, func() bool { return l.paired(key) })
	if err != nil {
		return err
	}
	if check || recover {
		_, err = fmt.Fprintln(l.writer, status)
		return err
	}
	source, err := os.MkdirTemp(anchor(media), ".diamond-import-")
	if err != nil {
		return err
	}
	dir, err := openDir(source)
	if err != nil {
		return err
	}
	defer dir.Close()
	defer func() {
		if sameDir(dir) {
			_ = os.RemoveAll(source)
		}
	}()
	// The second proof binds approval to exactly the signed indexes sent
	// over this connection. Those indexes in turn authenticate all blocks.
	var syncer importSync
	defer syncer.finish()
	indexes := sha256.New()
	var total uint64
	for n := 0; ; n++ {
		if _, err = fmt.Fprintln(l.writer, "OK"); err != nil {
			return err
		}
		fields, err = l.command(l.idle)
		if err != nil {
			return err
		}
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if len(fields) == 2 && fields[0] == "COMMIT" {
			if err := syncer.finish(); err != nil {
				return err
			}
			message := append([]byte(hello+" COMMIT "), indexes.Sum(nil)...)
			if n == 0 || !updateProof(public, fields[1], message) || !l.paired(key) || !sameDir(dir) {
				return errors.New("update authorization failed or expired")
			}
			if dashboard {
				err = c.importBoot(ctx, media, source, current)
			} else {
				err = c.importComponents(ctx, media, source, current)
			}
			if err == nil {
				l.staged()
			}
			return err
		}
		frame, err := parseTransfer(fields)
		if err != nil || n >= 1024 {
			return errors.New("invalid app transfer")
		}
		name, size := frame.name, frame.size
		if dashboard {
			// Authorize a boot transfer independently of app updates. Only
			// the exact board file and J13 fallback can reach the importer.
			if frame.reuse || !(n == 0 && name == "update.ctw" && size <= (30<<20)+384 ||
				n == 1 && c.id == 3 && name == "stock-boot.img" && size == stockSize) {
				return errors.New("invalid dashboard update file")
			}
			if err = save(filepath.Join(anchor(dir), name), func(out *os.File) error {
				return l.receiveFile(ctx, io.MultiWriter(out, indexes), frame)
			}); err != nil {
				return err
			}
			continue
		}
		if !updateFile(name, size) || total+size > 3<<30 {
			return errors.New("invalid app file or length")
		}
		total += size
		slug, file, _ := strings.Cut(name, "/")
		folder := filepath.Join(anchor(dir), slug)
		if file == componentIndex {
			if err := os.Mkdir(folder, 0700); err != nil {
				return err
			}
		}
		component, err := openDir(folder)
		if err != nil {
			return err
		}
		err = saveWithSync(filepath.Join(anchor(component), file), func(out *os.File) error {
			if file == componentIndex {
				var raw bytes.Buffer
				if err := l.receiveFile(ctx, io.MultiWriter(out, indexes, &raw), frame); err != nil {
					return err
				}
				// Authorize local copies against the signed index before touching
				// installed files. Import verifies everything again at commit.
				m, err := c.localIndex(slug, &raw)
				if err != nil {
					return err
				}
				reuse.indexes[slug] = m
				return nil
			}
			if frame.reuse {
				return reuse.receive(ctx, l, out, frame)
			}
			return l.receiveFile(ctx, out, frame)
		}, &syncer)
		component.Close()
		if err != nil {
			return err
		}
	}
}

func (c client) updateSession(ctx context.Context, current installed, in io.Reader, out updateOutput, deadline func(time.Time) error, idle time.Duration) {
	l := updateLink{
		reader: bufio.NewReaderSize(in, 4096), writer: out, deadline: deadline, idle: idle,
		paired: c.paired, media: updateMedia,
		// A one-shot notification for the dashboard, independent of
		// Internet reachability. Only the boot verifier installs updates.
		staged: func() { _ = os.Mkdir("/run/diamond-local-update-ready", 0700) },
	}
	if err := c.receiveUpdate(ctx, current, l); err != nil {
		fmt.Fprintf(out, "ERR %s\n", strings.Join(strings.Fields(err.Error()), " "))
		return
	}
	fmt.Fprintln(out, "DONE")
}

// Require a directly connected private IPv4 subnet, including after a Wi-Fi
// change. Never use a host supplied reply address.
func localPeer(ip net.IP) bool {
	if ip.To4() == nil || !ip.IsPrivate() {
		return false
	}
	interfaces, _ := net.Interfaces()
	for _, iface := range interfaces {
		if iface.Flags&(net.FlagUp|net.FlagLoopback|net.FlagPointToPoint) != net.FlagUp {
			continue
		}
		addrs, _ := iface.Addrs()
		for _, addr := range addrs {
			if subnet, ok := addr.(*net.IPNet); ok && subnet.IP.IsPrivate() && subnet.Contains(ip) {
				return true
			}
		}
	}
	return false
}

func (c client) discovery(conn net.PacketConn, allowed func(net.IP) bool) {
	var buf [128]byte
	for {
		n, src, err := conn.ReadFrom(buf[:])
		if err != nil {
			return
		}
		query := string(buf[:n])
		nonce, ok := strings.CutPrefix(query, updateProtocol+" FIND "+c.board+" "+c.arch+" ")
		if !ok || len(nonce) != 32 {
			continue
		}
		if _, err = hex.DecodeString(nonce); err != nil || !allowed(src.(*net.UDPAddr).IP) {
			continue
		}
		conn.WriteTo([]byte(strings.Replace(query, " FIND ", " HERE ", 1)), src)
	}
}

func localUpdate(ctx context.Context, mode string, c *client, current installed) error {
	if c.componentDir == "" {
		return errors.New("this installation lacks component update support")
	}
	if mode == "receive" {
		// A USB mode change can end the parent bridge while this receiver
		// is blocked in a read. Release the serial stream and clean up the
		// private import directory before another bridge starts.
		stop := context.AfterFunc(ctx, func() {
			_ = os.Stdin.SetReadDeadline(time.Now())
			_ = os.Stdout.SetWriteDeadline(time.Now())
		})
		defer stop()
		// The USB host waits eleven seconds after abandoning a binary frame.
		c.updateSession(ctx, current, os.Stdin, updateOutput{os.Stdout, os.Stdout.SetWriteDeadline},
			os.Stdin.SetReadDeadline, 10*time.Second)
		return nil
	}
	tcp, err := net.Listen("tcp4", updatePort)
	if err != nil {
		return err
	}
	defer tcp.Close()
	udp, err := net.ListenPacket("udp4", updatePort)
	if err != nil {
		return err
	}
	defer udp.Close()
	go c.discovery(udp, localPeer)
	if c.board == "j36-ultra" {
		streamCtx, cancel := context.WithCancel(ctx)
		defer cancel()
		go c.serveVideo(streamCtx)
	}
	stop := context.AfterFunc(ctx, func() { tcp.Close() })
	defer stop()
	slots := make(chan struct{}, 3)
	for {
		conn, err := tcp.Accept()
		if err != nil {
			return err
		}
		if !localPeer(conn.RemoteAddr().(*net.TCPAddr).IP) {
			conn.Close()
			continue
		}
		select {
		case slots <- struct{}{}:
			go func() {
				defer func() { conn.Close(); <-slots }()
				c.updateSession(ctx, current, conn, updateOutput{conn, conn.SetWriteDeadline},
					conn.SetReadDeadline, 2*time.Minute)
			}()
		default:
			conn.Close()
		}
	}
}
