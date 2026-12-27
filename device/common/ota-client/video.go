// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// J36 LAN display service. There is no network enrollment or debug console.
package main

import (
	"context"
	"crypto/ecdsa"
	"crypto/ed25519"
	"crypto/elliptic"
	"crypto/rand"
	"crypto/tls"
	"crypto/x509"
	"encoding/binary"
	"encoding/hex"
	"errors"
	"io"
	"math/big"
	"net"
	"os"
	"os/exec"
	"strings"
	"time"
)

const (
	streamPort     = ":47785"
	streamProtocol = "DIAMOND-STREAM/1"
	padProtocol    = "diamond-pad/1"
	avProtocol     = "diamond-av/1"
	duplexProtocol = "diamond-av/2"
	mirrorTool     = "/usb/system/bin/diamond-mirror"
	maxPacket      = 16 + 600*1028
	maxAVPacket    = 8 + maxPacket + 32768
	// Viewers pace their pulls at 24, 30 or 60 FPS. Limit faster clients
	// to one panel refresh without delaying a slower viewer.
	minFrameInterval = time.Second / 60
)

func videoDiscovery(conn net.PacketConn, allowed func(net.IP) bool) {
	var buf [96]byte
	for {
		n, peer, err := conn.ReadFrom(buf[:])
		if err != nil {
			return
		}
		nonce, ok := strings.CutPrefix(string(buf[:n]), streamProtocol+" FIND ")
		if !ok || len(nonce) != 32 {
			continue
		}
		if _, err := hex.DecodeString(nonce); err == nil && allowed(peer.(*net.UDPAddr).IP) {
			conn.WriteTo([]byte(streamProtocol+" HERE "+nonce), peer)
		}
	}
}

// The short-lived service key is scoped to one daemon. Handheld clocks may
// be unset, so avoid depending on their wall time for certificate validity.
func videoCertificate() (*tls.Config, error) {
	config, err := localCertificate("diamond-stream.local")
	if err != nil {
		return nil, err
	}
	config.NextProtos = []string{avProtocol, padProtocol}
	return config, nil
}

func localCertificate(name string) (*tls.Config, error) {
	// Android's platform TLS stack supports P-256 server signatures.
	// The paired host still signs the session proof with its Ed25519 key.
	key, err := ecdsa.GenerateKey(elliptic.P256(), rand.Reader)
	if err != nil {
		return nil, err
	}
	cert := &x509.Certificate{
		SerialNumber: big.NewInt(1), DNSNames: []string{name},
		NotBefore: time.Unix(0, 0), NotAfter: time.Date(2100, 1, 1, 0, 0, 0, 0, time.UTC),
		KeyUsage:    x509.KeyUsageDigitalSignature,
		ExtKeyUsage: []x509.ExtKeyUsage{x509.ExtKeyUsageServerAuth},
	}
	der, err := x509.CreateCertificate(rand.Reader, cert, cert, &key.PublicKey, key)
	if err != nil {
		return nil, err
	}
	return &tls.Config{
		MinVersion: tls.VersionTLS13, SessionTicketsDisabled: true,
		Certificates: []tls.Certificate{{Certificate: [][]byte{der}, PrivateKey: key}},
	}, nil
}

type videoService struct {
	config   *tls.Config
	paired   func(string) bool
	occupied chan struct{}
	capture  func(context.Context) *exec.Cmd
}

func (v videoService) session(ctx context.Context, raw net.Conn) error {
	ctx, cancel := context.WithCancel(ctx)
	defer cancel()
	stop := context.AfterFunc(ctx, func() { raw.Close() })
	defer stop()
	if err := raw.SetDeadline(time.Now().Add(5 * time.Second)); err != nil {
		return err
	}
	// The first two bytes frame the public TLS certificate. This is
	// opportunistic device identity. The host's signature covers the TLS
	// exporter so an intermediary cannot replay it on another connection.
	der := v.config.Certificates[0].Certificate[0]
	if _, err := raw.Write(append(binary.BigEndian.AppendUint16(nil, uint16(len(der))), der...)); err != nil {
		return err
	}
	conn := tls.Server(raw, v.config)
	if err := conn.HandshakeContext(ctx); err != nil {
		return err
	}
	state := conn.ConnectionState()
	nonce, err := state.ExportKeyingMaterial("EXPORTER-Diamond-Stream", nil, 32)
	if err != nil {
		return err
	}
	var auth [ed25519.PublicKeySize + ed25519.SignatureSize]byte
	if _, err = io.ReadFull(conn, auth[:]); err != nil {
		return err
	}
	key := hex.EncodeToString(auth[:32])
	if !hostProof("diamond-stream", auth[:32], auth[32:], nonce) || !v.paired(key) {
		conn.Write([]byte{1})
		return errors.New("stream host not paired")
	}
	select {
	case v.occupied <- struct{}{}:
		defer func() { <-v.occupied }()
	default:
		conn.Write([]byte{2})
		return errors.New("stream busy")
	}

	cmd := v.capture(ctx)
	request, err := cmd.StdinPipe()
	if err != nil {
		return err
	}
	response, err := cmd.StdoutPipe()
	if err != nil {
		return err
	}
	if err = cmd.Start(); err != nil {
		return err
	}
	defer func() { cancel(); cmd.Wait() }()
	if _, err = conn.Write([]byte{0}); err != nil {
		return err
	}

	if state.NegotiatedProtocol == duplexProtocol {
		return v.duplex(ctx, cancel, key, conn, request, response)
	}
	frame := make([]byte, 4+maxAVPacket)
	var next time.Time
	idle := 5 * time.Second
	for {
		if err = raw.SetDeadline(time.Now().Add(idle)); err != nil {
			return err
		}
		if _, err = io.ReadFull(conn, frame[:1]); err != nil {
			return err
		}
		if !v.paired(key) {
			return errors.New("stream stopped")
		}
		requestSize := 1
		idle = 5 * time.Second
		av := state.NegotiatedProtocol == avProtocol && (frame[0] == 'A' || frame[0] == 'B')
		if (frame[0] == 'P' && state.NegotiatedProtocol == padProtocol) || (av && frame[0] == 'B') {
			if _, err = io.ReadFull(conn, frame[1:9]); err != nil {
				return err
			}
			if !validPad(frame[:9]) {
				return errors.New("invalid controller report")
			}
			requestSize = 9
			idle = time.Second
		} else if frame[0] != 'F' && !av {
			return errors.New("stream stopped")
		}
		time.Sleep(time.Until(next))
		next = next.Add(minFrameInterval)
		if now := time.Now(); next.Before(now) {
			next = now.Add(minFrameInterval)
		}
		if _, err = request.Write(frame[:requestSize]); err != nil {
			return err
		}
		if err = relayFrame(conn, response, frame, av); err != nil {
			return err
		}
	}
}

func validPad(msg []byte) bool {
	return len(msg) == 9 && msg[3] <= 1 && msg[4] == 0 &&
		msg[5] != 128 && msg[6] != 128 && msg[7] != 128 && msg[8] != 128
}

func relayFrame(conn io.Writer, response io.Reader, frame []byte, av bool) error {
	if _, err := io.ReadFull(response, frame[:4]); err != nil {
		return err
	}
	n := binary.LittleEndian.Uint32(frame)
	if av && (n < 8 || n > maxAVPacket) || !av && (n > maxPacket || (n > 0 && n < 16)) {
		return errors.New("invalid panel frame")
	}
	if _, err := io.ReadFull(response, frame[4:4+n]); err != nil {
		return err
	}
	if av && !validAV(frame[4:4+n]) {
		return errors.New("invalid audio/video frame")
	}
	_, err := conn.Write(frame[:4+n])
	return err
}

// AV/2 multiplexes one-way controller changes with paced video pulls.
// The paired session still owns exactly one helper and one virtual pad.
// Each command is one small, atomic pipe write. Never sleep on the input path.
func (v videoService) readControls(ctx context.Context, key string, conn net.Conn, pipe io.Writer, pulls chan<- struct{}) error {
	var msg [9]byte
	idle := 5 * time.Second
	for {
		if err := conn.SetReadDeadline(time.Now().Add(idle)); err != nil {
			return err
		}
		if _, err := io.ReadFull(conn, msg[:1]); err != nil {
			return err
		}
		if !v.paired(key) {
			return errors.New("stream stopped")
		}
		switch msg[0] {
		case 'V':
			select {
			case pulls <- struct{}{}:
			case <-ctx.Done():
				return ctx.Err()
			}
		case 'I':
			if _, err := io.ReadFull(conn, msg[1:]); err != nil {
				return err
			}
			if !validPad(msg[:]) {
				return errors.New("invalid controller report")
			}
			if _, err := pipe.Write(msg[:]); err != nil {
				return err
			}
			idle = time.Second
		case 'R':
			if _, err := pipe.Write(msg[:1]); err != nil {
				return err
			}
			idle = 5 * time.Second
		default:
			return errors.New("invalid stream command")
		}
	}
}

func (v videoService) duplex(ctx context.Context, cancel context.CancelFunc, key string, conn net.Conn, pipe io.Writer, response io.Reader) error {
	pulls := make(chan struct{})
	done := make(chan struct{})
	var readErr error
	go func() {
		readErr = v.readControls(ctx, key, conn, pipe, pulls)
		cancel() // A disconnect also unblocks helper reads and socket writes.
		close(done)
	}()
	defer func() { cancel(); <-done }()
	frame := make([]byte, 4+maxAVPacket)
	var next time.Time
	for {
		select {
		case <-done:
			return readErr
		case <-pulls:
		}
		time.Sleep(time.Until(next))
		next = next.Add(minFrameInterval)
		if now := time.Now(); next.Before(now) {
			next = now.Add(minFrameInterval)
		}
		if err := conn.SetWriteDeadline(time.Now().Add(5 * time.Second)); err != nil {
			return err
		}
		if _, err := pipe.Write([]byte{'V'}); err != nil {
			return err
		}
		if err := relayFrame(conn, response, frame, true); err != nil {
			return err
		}
	}
}

func validAV(frame []byte) bool {
	if len(frame) < 8 {
		return false
	}
	video := binary.LittleEndian.Uint32(frame)
	rate := binary.LittleEndian.Uint32(frame[4:])
	if video > maxPacket || (video > 0 && video < 16) || video > uint32(len(frame)-8) {
		return false
	}
	audio := len(frame) - 8 - int(video)
	return (audio == 0 && rate == 0) || (audio > 0 && audio <= 32768 && audio%4 == 0 && rate >= 8000 && rate <= 48000)
}

func (c *client) serveVideo(ctx context.Context) {
	if _, err := os.Stat(mirrorTool); err != nil {
		return
	}
	config, err := videoCertificate()
	if err != nil {
		return
	}
	// Apps OTA and dashboard OTA can be installed in either order.
	// Only offer duplex input with a helper that can consume it.
	if out, err := exec.CommandContext(ctx, mirrorTool, "-q").Output(); err == nil && strings.TrimSpace(string(out)) == duplexProtocol {
		config.NextProtos = append([]string{duplexProtocol}, config.NextProtos...)
	}
	tcp, err := net.Listen("tcp4", streamPort)
	if err != nil {
		return
	}
	defer tcp.Close()
	udp, err := net.ListenPacket("udp4", streamPort)
	if err != nil {
		return
	}
	defer udp.Close()
	go videoDiscovery(udp, localPeer)
	stop := context.AfterFunc(ctx, func() { tcp.Close() })
	defer stop()
	v := videoService{config, c.paired, make(chan struct{}, 1), func(ctx context.Context) *exec.Cmd {
		return exec.CommandContext(ctx, mirrorTool, "-p")
	}}
	// Keep one active capture, with room for a bounded number of handshakes.
	slots := make(chan struct{}, 3)
	for {
		conn, err := tcp.Accept()
		if err != nil {
			return
		}
		if !localPeer(conn.RemoteAddr().(*net.TCPAddr).IP) {
			conn.Close()
			continue
		}
		select {
		case slots <- struct{}{}:
			go func() {
				defer func() { conn.Close(); <-slots }()
				v.session(ctx, conn)
			}()
		default:
			conn.Close()
		}
	}
}
