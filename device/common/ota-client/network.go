// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"crypto/tls"
	"crypto/x509"
	"errors"
	"fmt"
	"net"
	"net/http"
	"os"
	"strings"
	"sync/atomic"
	"time"
)

const (
	api     = "https://cybertwip.com/api/diamond"
	caPath  = "/opt/diamond/runtime/etc/ssl/certs/ca-certificates.crt"
	dnsPath = "/run/diamond-services/resolv.conf"
)

func noRedirect(*http.Request, []*http.Request) error {
	return errors.New("the update service redirected the request")
}

// The downloader runs outside the apps chroot. Use the network service's
// DNS servers when present, leaving J36's normal resolver as the fallback.
func runtimeResolver(data string) *net.Resolver {
	var servers []string
	for _, line := range strings.Split(data, "\n") {
		f := strings.Fields(line)
		if len(f) >= 2 && f[0] == "nameserver" && net.ParseIP(f[1]) != nil {
			servers = append(servers, net.JoinHostPort(f[1], "53"))
		}
	}
	if len(servers) == 0 {
		return nil
	}
	var turn atomic.Uint32
	return &net.Resolver{PreferGo: true, Dial: func(ctx context.Context, network, addr string) (net.Conn, error) {
		var d net.Dialer
		server := servers[(turn.Add(1)-1)%uint32(len(servers))]
		return d.DialContext(ctx, network, server)
	}}
}

func downloadClient() (*http.Client, error) {
	ca, err := os.ReadFile(caPath)
	if err != nil {
		return nil, err
	}
	roots := x509.NewCertPool()
	if !roots.AppendCertsFromPEM(ca) {
		return nil, errors.New("invalid Diamond CA bundle")
	}
	dns, _ := os.ReadFile(dnsPath)
	dialer := &net.Dialer{Timeout: 15 * time.Second, Resolver: runtimeResolver(string(dns))}
	transport := &http.Transport{
		DialContext:           dialer.DialContext,
		TLSClientConfig:       &tls.Config{RootCAs: roots, MinVersion: tls.VersionTLS12},
		DisableCompression:    true,
		TLSHandshakeTimeout:   15 * time.Second,
		ResponseHeaderTimeout: 25 * time.Second,
		IdleConnTimeout:       45 * time.Second,
	}
	return &http.Client{Transport: transport, CheckRedirect: noRedirect, Timeout: 5 * time.Minute}, nil
}

// All URLs use the same HTTPS origin. Paths contain only validated board
// names, lowercase hexadecimal SHA-256 digests, and the fixed CTW filenames.
func (c *client) get(ctx context.Context, path string, prefix int64) (*http.Response, error) {
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, api+path, nil)
	if err != nil {
		return nil, err
	}
	if prefix > 0 {
		req.Header.Set("Range", fmt.Sprintf("bytes=0-%d", prefix-1))
	}
	res, err := c.http.Do(req)
	if err != nil {
		return nil, err
	}
	if res.StatusCode != http.StatusOK && !(prefix > 0 && res.StatusCode == http.StatusPartialContent) {
		res.Body.Close()
		return nil, fmt.Errorf("update server returned HTTP %d", res.StatusCode)
	}
	return res, nil
}

func (i *image) path(name string) string {
	return "/files/" + i.SHA256 + "/" + name
}
