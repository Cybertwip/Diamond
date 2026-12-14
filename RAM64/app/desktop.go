// Desktop app launcher. The generated file embeds the complete worker and UI.
package main

import (
	"bytes"
	"context"
	"fmt"
	"net"
	"net/http"
	"os"
	"os/exec"
	"path/filepath"
	"runtime"
	"strconv"
	"time"

	"diamond/ram64/lan"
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
			if err := exec.Command(path, "--app="+url, "--window-size=710,715").Start(); err == nil {
				return nil
			}
		}
	}
	if runtime.GOOS == "windows" {
		return exec.Command("rundll32", "url.dll,FileProtocolHandler", url).Start()
	}
	return exec.Command("xdg-open", url).Start()
}

// A streaming response remains open when the window is minimized. The UI
// only reads telemetry. No JavaScript heartbeats drive discovery or work.
type desktopWorker struct{ worker lan.Worker }

func (app *desktopWorker) watch(w http.ResponseWriter, r *http.Request) {
	q := r.URL.Query()
	cpus, _ := strconv.Atoi(q.Get("cpus"))
	mib, _ := strconv.Atoi(q.Get("mib"))
	l := lan.Limits{CPUs: cpus, MiB: mib}
	if r.Header.Get("X-RAM64") != "1" || !l.Valid() {
		http.Error(w, "Invalid worker limits", 400)
		return
	}
	app.worker.Configure(l)
	w.Header().Set("Content-Type", "application/x-ndjson")
	w.Header().Set("Cache-Control", "no-store")
	ticker := time.NewTicker(time.Second)
	defer ticker.Stop()
	ctl := http.NewResponseController(w)
	for {
		ctl.SetWriteDeadline(time.Now().Add(10 * time.Second))
		if _, err := fmt.Fprintln(w, app.worker.JSON()); err != nil || ctl.Flush() != nil {
			return
		}
		select {
		case <-r.Context().Done():
			return
		case <-ticker.C:
		}
	}
}

func (app *desktopWorker) browse(ctx context.Context) {
	for {
		if s := app.worker.Snapshot(); s.Running && s.Peer == "" {
			for _, e := range discover(ctx) {
				app.worker.Found(e.IP, e.Port)
			}
		}
		select {
		case <-ctx.Done():
			return
		case <-time.After(2 * time.Second):
		}
	}
}

// The same loopback origin retains slider preferences across launches.
// A second launch opens the graph for the existing worker.
const address = "127.0.0.1:47665"
const url = "http://" + address + "/"

func main() {
	listener, err := net.Listen("tcp4", address)
	if err != nil {
		client := http.Client{Timeout: 2 * time.Second, Transport: &http.Transport{}, CheckRedirect: func(*http.Request, []*http.Request) error { return http.ErrUseLastResponse }}
		if response, e := client.Get(url + "identity"); e == nil {
			response.Body.Close()
			if response.Header.Get("X-RAM64") == "worker-v1" {
				open(url)
				return
			}
		}
		fmt.Fprintln(os.Stderr, "RAM64 could not start:", err)
		return
	}
	app := new(desktopWorker)
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	defer app.worker.Stop()
	go app.browse(ctx)
	server := http.Server{ReadHeaderTimeout: 3 * time.Second, IdleTimeout: 30 * time.Second}
	quit := func() { cancel() }
	server.Handler = http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Host != address {
			http.NotFound(w, r)
			return
		}
		if r.URL.Path == "/quit" && r.Method == "POST" && r.Header.Get("X-RAM64") == "1" && r.Header.Get("Origin") == "http://"+address {
			w.WriteHeader(http.StatusNoContent)
			http.NewResponseController(w).Flush()
			quit()
			return
		}
		if r.Method != "GET" {
			http.NotFound(w, r)
			return
		}
		switch r.URL.Path {
		case "/identity":
			w.Header().Set("X-RAM64", "worker-v1")
			w.WriteHeader(204)
		case "/":
			w.Header().Set("Content-Type", "text/html; charset=utf-8")
			w.Header().Set("Cache-Control", "no-store")
			w.Header().Set("X-Frame-Options", "DENY")
			caps := fmt.Sprintf("<script>window.ram64Capacity={cpus:%d}</script></head>", runtime.NumCPU())
			w.Write(bytes.Replace(page, []byte("</head>"), []byte(caps), 1))
		case "/worker":
			app.watch(w, r)
		default:
			http.NotFound(w, r)
		}
	})
	go func() { <-ctx.Done(); server.Close() }()
	go statusIcon(ctx, func() { open(url) }, quit)
	fmt.Println("RAM64", url)
	if err := open(url); err != nil {
		fmt.Println("Open this address in a browser.", err)
	}
	if err = server.Serve(listener); err != nil && err != http.ErrServerClosed {
		panic(err)
	}
}
