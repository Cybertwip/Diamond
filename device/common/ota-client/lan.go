// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Local app updates use a separate protocol. Neither the debug shell nor raw
// image writes are network accessible. Both transports finish in importComponents.
package main

import (
	"bufio"
	"context"
	"crypto/ed25519"
	"crypto/rand"
	"crypto/sha256"
	"crypto/sha512"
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
			store = "/mnt/private/.diamond-settings/paired-hosts"
		}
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
	if err != nil || len(public) != ed25519.PublicKeySize {
		return false
	}
	digest := sha512.Sum512(message)
	prefix := []byte("SSHSIG\x00\x00\x00\x0bdiamond-ota\x00\x00\x00\x00\x00\x00\x00\x06sha512\x00\x00\x00\x40")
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
	return nil, errors.New("insert a writable SD card or USB drive for app staging")
}

func updateFile(name string, size uint64) bool {
	slug, file, ok := strings.Cut(name, "/")
	if !ok || size == 0 || dependencies[slug] == nil && !slices.Contains(runtimes, slug) {
		return false
	}
	if file == componentIndex {
		return size <= maxJSON
	}
	if len(file) != 68 || !strings.HasSuffix(file, ".ctw") || size > blockSize+24 {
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
	if err = json.NewEncoder(l.writer).Encode(inventory); err != nil {
		return err
	}
	fields, err = l.command(2 * time.Minute)
	if err != nil {
		return err
	}
	if slices.Equal(fields, []string{"QUIT"}) {
		return nil
	}
	if !slices.Equal(fields, []string{"BEGIN"}) {
		return errors.New("expected BEGIN")
	}
	media, err := l.media()
	if err != nil {
		return err
	}
	defer media.Close()
	source, err := os.MkdirTemp(anchor(media), ".diamond-import-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(source)
	dir, err := openDir(source)
	if err != nil {
		return err
	}
	defer dir.Close()
	// The second proof binds approval to exactly the signed indexes sent
	// over this connection. Those indexes in turn authenticate all blocks.
	indexes := sha256.New()
	var total uint64
	for n := 0; ; n++ {
		if _, err = fmt.Fprintln(l.writer, "OK"); err != nil {
			return err
		}
		fields, err = l.command(30 * time.Second)
		if err != nil {
			return err
		}
		if ctx.Err() != nil {
			return ctx.Err()
		}
		if len(fields) == 2 && fields[0] == "COMMIT" {
			message := append([]byte(hello+" COMMIT "), indexes.Sum(nil)...)
			if n == 0 || !updateProof(public, fields[1], message) || !l.paired(key) || !sameDir(dir) {
				return errors.New("update authorization failed or expired")
			}
			return c.importComponents(ctx, media, source, current)
		}
		if len(fields) != 3 || fields[0] != "FILE" || n >= 1024 {
			return errors.New("invalid app transfer")
		}
		name := fields[1]
		size, err := decimal(fields[2])
		if err != nil || !updateFile(name, size) || total+size > 3<<30 {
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
		err = save(filepath.Join(anchor(component), file), func(out *os.File) error {
			var dest io.Writer = out
			if file == componentIndex {
				dest = io.MultiWriter(out, indexes)
			}
			_, err := io.CopyN(dest, l.reader, int64(size))
			return err
		})
		component.Close()
		if err != nil {
			return err
		}
	}
}

func (c client) updateSession(ctx context.Context, current installed, in io.Reader, out io.Writer, deadline func(time.Time) error) {
	l := updateLink{bufio.NewReaderSize(in, 4096), out, deadline, c.paired, updateMedia}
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

func (c client) discovery(conn net.PacketConn) {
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
		if _, err = hex.DecodeString(nonce); err != nil || !localPeer(src.(*net.UDPAddr).IP) {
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
		c.updateSession(ctx, current, os.Stdin, os.Stdout, os.Stdin.SetReadDeadline)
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
	go c.discovery(udp)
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
				conn.SetWriteDeadline(time.Now().Add(30 * time.Minute))
				c.updateSession(ctx, current, conn, conn, conn.SetReadDeadline)
			}()
		default:
			conn.Close()
		}
	}
}
