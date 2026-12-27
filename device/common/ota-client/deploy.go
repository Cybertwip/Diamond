// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"crypto/rand"
	"crypto/subtle"
	"crypto/tls"
	"encoding/base64"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"net"
	"time"
)

// Only the paired USB bridge can associate this pipe with an open package.
// The ephemeral listener accepts bytes for that package. It has no path,
// command, pairing, discovery, or installation protocol of its own.
func deployData(ctx context.Context, dest io.Writer) error {
	ifaces, err := net.Interfaces()
	if err != nil {
		return err
	}
	for _, iface := range ifaces {
		if iface.Flags&(net.FlagUp|net.FlagLoopback|net.FlagPointToPoint) != net.FlagUp {
			continue
		}
		addrs, _ := iface.Addrs()
		for _, addr := range addrs {
			subnet, ok := addr.(*net.IPNet)
			if !ok || subnet.IP.To4() == nil || !subnet.IP.IsPrivate() {
				continue
			}
			listener, err := net.ListenTCP("tcp4", &net.TCPAddr{IP: subnet.IP})
			if err != nil {
				continue
			}
			return receiveDeployment(ctx, listener, dest, func(ip net.IP) bool {
				return subnet.Contains(ip) && localPeer(ip)
			})
		}
	}
	return errors.New("no local deployment interface")
}

func receiveDeployment(ctx context.Context, listener *net.TCPListener, dest io.Writer, allowed func(net.IP) bool) error {
	defer listener.Close()
	stop := context.AfterFunc(ctx, func() { listener.Close() })
	defer stop()
	config, err := localCertificate("diamond-deploy.local")
	if err != nil {
		return err
	}
	var token [32]byte
	if _, err := rand.Read(token[:]); err != nil {
		return err
	}
	addr := listener.Addr().(*net.TCPAddr)
	cert := base64.StdEncoding.EncodeToString(config.Certificates[0].Certificate[0])
	offer := fmt.Sprintf("%s %d %x %s", addr.IP, addr.Port, token, cert)
	if err := listener.SetDeadline(time.Now().Add(6 * time.Second)); err != nil {
		return err
	}
	// The bridge reads this length-prefixed offer privately before any file
	// data. Send credentials only over the already authenticated USB link.
	if _, err := dest.Write(append(binary.BigEndian.AppendUint16(nil, uint16(len(offer))), offer...)); err != nil {
		return err
	}
	raw, err := listener.AcceptTCP()
	if err != nil {
		return err
	}
	listener.Close()
	defer raw.Close()
	cancel := context.AfterFunc(ctx, func() { raw.Close() })
	defer cancel()
	if !allowed(raw.RemoteAddr().(*net.TCPAddr).IP) {
		return errors.New("deployment peer outside local network")
	}
	if err := raw.SetDeadline(time.Now().Add(5 * time.Second)); err != nil {
		return err
	}
	conn := tls.Server(raw, config)
	var proof [32]byte
	if _, err := io.ReadFull(conn, proof[:]); err != nil {
		return err
	}
	if subtle.ConstantTimeCompare(proof[:], token[:]) != 1 {
		return errors.New("deployment session mismatch")
	}
	if _, err := conn.Write([]byte("OK")); err != nil {
		return err
	}
	// USB controls the lifetime and has its own per-block progress deadline.
	if err := raw.SetDeadline(time.Time{}); err != nil {
		return err
	}
	_, err = io.Copy(dest, conn)
	return err
}
