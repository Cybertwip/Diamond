// Desktop app launcher. The generated file embeds the complete worker and UI.
package main

import (
	"context"
	"encoding/json"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"sync/atomic"
	"time"

	"github.com/grandcat/zeroconf"
)

type endpoint struct {
	IP   string `json:"ip"`
	Port int    `json:"port"`
}

func discover(parent context.Context) []endpoint {
	list := []endpoint{}
	ctx, cancel := context.WithTimeout(parent, 2300*time.Millisecond)
	defer cancel()
	resolver, err := zeroconf.NewResolver(zeroconf.SelectIPTraffic(zeroconf.IPv4))
	entries := make(chan *zeroconf.ServiceEntry, 32)
	if err != nil || resolver.Browse(ctx, "_power-ram64._tcp", "local.", entries) != nil {
		return list
	}
	for {
		select {
		case <-ctx.Done():
			return list
		case e, ok := <-entries:
			if !ok {
				return list
			}
			for _, ip := range e.AddrIPv4 {
				if ip.IsPrivate() && e.Port >= 1024 && e.Port <= 65535 {
					list = append(list, endpoint{ip.String(), e.Port})
					if len(list) >= 32 {
						return list
					}
				}
			}
		}
	}
}

func open(url string) error {
	browsers := []string{"chromium", "chromium-browser", "google-chrome", "microsoft-edge"}
	if runtime.GOOS == "windows" {
		browsers = nil
		for _, base := range []string{"ProgramFiles", "ProgramFiles(x86)", "LocalAppData"} {
			path := os.Getenv(base)
			if filepath.IsAbs(path) {
				browsers = append(browsers, filepath.Join(path, "Microsoft", "Edge", "Application", "msedge.exe"),
					filepath.Join(path, "Google", "Chrome", "Application", "chrome.exe"))
			}
		}
	}
	for _, browser := range browsers {
		if path, err := exec.LookPath(browser); err == nil {
			if err := exec.Command(path, "--app="+url, "--window-size=1180,850").Start(); err == nil {
				return nil
			}
		}
	}
	if runtime.GOOS == "windows" {
		return exec.Command("rundll32", "url.dll,FileProtocolHandler", url).Start()
	}
	return exec.Command("xdg-open", url).Start()
}

func main() {
	listener, err := net.Listen("tcp", "127.0.0.1:0")
	if err != nil {
		panic(err)
	}
	var seen atomic.Int64
	seen.Store(time.Now().Unix())
	server := http.Server{ReadHeaderTimeout: 3 * time.Second, IdleTimeout: 30 * time.Second}
	server.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != listener.Addr().String() || r.Method != "GET" {
			http.NotFound(w, r)
			return
		}
		switch r.URL.Path {
		case "/":
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			w.Header().Set("Cache-Control", "no-store")
			w.Header().Set("X-Frame-Options", "DENY")
			w.Write(page)
		case "/alive":
			seen.Store(time.Now().Unix())
			w.WriteHeader(204)
		case "/discover":
			if r.Header.Get("X-RAM64") != "1" {
				http.Error(w, "Unavailable", 403)
				return
			}
			w.Header().Set("Cache-Control", "no-store")
			w.Header().Set("Content-Type", "application/json")
			json.NewEncoder(w).Encode(discover(r.Context()))
		default:
			http.NotFound(w, r)
		}
	})
	url := "http://" + listener.Addr().String() + "/"
	fmt.Println("RAM64", url)
	if err := open(url); err != nil {
		fmt.Println("Open this address in a browser.", err)
	}
	go func() {
		for range time.Tick(30 * time.Second) {
			if time.Now().Unix()-seen.Load() > 180 {
				server.Close()
				return
			}
		}
	}()
	if err = server.Serve(listener); err != http.ErrServerClosed {
		panic(err)
	}
}
