package main

import (
	"context"
	"encoding/hex"
	"encoding/json"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"net/url"
	"os"
	"os/exec"
	"os/signal"
	"path/filepath"
	"runtime"
	"sort"
	"strconv"
	"strings"
	"sync"
	"syscall"
	"time"

	"powerengine/deployment/internal/mviinet"
)

type config struct {
	root          string
	listen        string
	discoveryPort int
	httpPort      int
	telemetryPort int
	servicePort   int
}

type serviceCommand struct {
	ID        uint64    `json:"id"`
	Command   string    `json:"command"`
	CreatedAt time.Time `json:"createdAt"`
}

type serviceState struct {
	mu                   sync.Mutex
	root                 string
	manifest             mviinet.Manifest
	fileIndex            map[string]mviinet.File
	nextID               uint64
	lastClient           string
	lastSeen             time.Time
	lastMessage          string
	lastTelemetry        string
	lastHeartbeatLog     time.Time
	lastHeartbeatMessage string
	lastVolumeQuery      time.Time
	volumeQueryInFlight  bool
	servicePort          int
	targetAddr           string
	volumes              []volumeEntry
	targetPath           string
	targetDirs           []volumeEntry
	pending              []serviceCommand
	events               []string
	telemetry            []string
}

type serviceSnapshot struct {
	Root          string           `json:"root"`
	LastClient    string           `json:"lastClient"`
	LastSeen      time.Time        `json:"lastSeen"`
	LastMessage   string           `json:"lastMessage"`
	LastTelemetry string           `json:"lastTelemetry"`
	Pending       []serviceCommand `json:"pending"`
	Events        []string         `json:"events"`
	Telemetry     []string         `json:"telemetry"`
	Volumes       []volumeEntry    `json:"volumes"`
	TargetPath    string           `json:"targetPath"`
	TargetDirs    []volumeEntry    `json:"targetDirs"`
	TargetAddr    string           `json:"targetAddr"`
	ServicePort   int              `json:"servicePort"`
}

type fileEntry struct {
	Name   string `json:"name"`
	Path   string `json:"path"`
	Dir    bool   `json:"dir"`
	Size   int64  `json:"size"`
	SHA256 string `json:"sha256,omitempty"`
}

type fileListResponse struct {
	Path    string      `json:"path"`
	Parent  string      `json:"parent"`
	Entries []fileEntry `json:"entries"`
}

type volumeEntry struct {
	Name string `json:"name"`
	Path string `json:"path"`
}

type transferRequest struct {
	Source      string `json:"source"`
	Destination string `json:"destination"`
}

type rootRequest struct {
	Root string `json:"root"`
}

type targetRequest struct {
	Target string `json:"target"`
}

type rootResponse struct {
	Root  string `json:"root"`
	Files int    `json:"files"`
}

const (
	maxEventHistory     = 2048
	maxTelemetryHistory = 8192
)

func main() {
	if err := run(); err != nil {
		log.Fatalf("sender: %v", err)
	}
}

func run() error {
	cfg, err := parseFlags()
	if err != nil {
		return err
	}
	manifest, err := mviinet.BuildManifest(cfg.root)
	if err != nil {
		return err
	}
	fileIndex := make(map[string]mviinet.File, len(manifest.Files))
	for _, file := range manifest.Files {
		fileIndex[file.Path] = file
	}
	svc := &serviceState{root: cfg.root, manifest: manifest, fileIndex: fileIndex, nextID: 1, servicePort: cfg.servicePort}

	mux := http.NewServeMux()
	mux.HandleFunc("/manifest.json", func(w http.ResponseWriter, r *http.Request) {
		data, err := svc.manifestData()
		if err != nil {
			http.Error(w, err.Error(), http.StatusInternalServerError)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_, _ = w.Write(data)
	})
	mux.HandleFunc("/files/", func(w http.ResponseWriter, r *http.Request) {
		name, err := mviinet.CleanRelativePath(strings.TrimPrefix(r.URL.Path, "/files/"))
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		http.ServeFile(w, r, filepath.Join(svc.currentRoot(), name))
	})
	mux.HandleFunc("/telemetry", func(w http.ResponseWriter, r *http.Request) {
		if r.Method != http.MethodPost {
			http.Error(w, "POST required", http.StatusMethodNotAllowed)
			return
		}
		body := http.MaxBytesReader(w, r.Body, 64*1024)
		defer body.Close()
		data, err := io.ReadAll(body)
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		line := strings.TrimSpace(string(data))
		if line == "" {
			line = "<empty>"
		}
		svc.recordTelemetry("http", r.RemoteAddr, line)
		log.Printf("telemetry http from %s: %s", r.RemoteAddr, line)
		w.WriteHeader(http.StatusNoContent)
	})
	mux.HandleFunc("/service", svc.handleHTTPStatus)
	mux.HandleFunc("/service/events", svc.handleHTTPEvents)
	mux.HandleFunc("/service/files", svc.handleHTTPFiles)
	mux.HandleFunc("/service/root", svc.handleHTTPRoot)
	mux.HandleFunc("/service/volumes", svc.handleHTTPVolumes)
	mux.HandleFunc("/service/transfer", svc.handleHTTPTransfer)
	mux.HandleFunc("/service/target", svc.handleHTTPTarget)
	mux.HandleFunc("/service/logs", svc.handleHTTPLogs)
	mux.HandleFunc("/service/command", svc.handleHTTPCommand)
	mux.HandleFunc("/ui", svc.handleUI)
	mux.HandleFunc("/ui/", svc.handleUI)
	mux.HandleFunc("/", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/" {
			http.Redirect(w, r, "/ui", http.StatusFound)
			return
		}
		http.NotFound(w, r)
	})

	server := &http.Server{
		Addr:              net.JoinHostPort(cfg.listen, strconv.Itoa(cfg.httpPort)),
		Handler:           mux,
		ReadHeaderTimeout: 5 * time.Second,
	}
	go func() {
		log.Printf("HTTP serving %s at http://%s", cfg.root, server.Addr)
		if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Printf("HTTP stopped: %v", err)
		}
	}()

	if err := startDiscovery(cfg); err != nil {
		return err
	}
	if err := startTelemetryUDP(cfg, svc); err != nil {
		return err
	}
	log.Printf("Discovery listening on UDP %s", net.JoinHostPort(cfg.listen, strconv.Itoa(cfg.discoveryPort)))
	log.Printf("Telemetry listening on UDP %s and HTTP /telemetry", net.JoinHostPort(cfg.listen, strconv.Itoa(cfg.telemetryPort)))
	log.Printf("Direct MVII servicing uses UDP target port %d", cfg.servicePort)
	log.Printf("Ready. Boot netloader on the target network.")

	stop := make(chan os.Signal, 1)
	signal.Notify(stop, os.Interrupt, syscall.SIGTERM)
	<-stop
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	return server.Shutdown(ctx)
}

func parseFlags() (config, error) {
	exe, err := os.Executable()
	if err != nil {
		return config{}, err
	}
	cfg := config{
		root:          filepath.Join(filepath.Dir(exe), "iso"),
		listen:        "0.0.0.0",
		discoveryPort: mviinet.DefaultDiscoveryPort,
		httpPort:      mviinet.DefaultHTTPPort,
		telemetryPort: mviinet.DefaultTelemetryPort,
		servicePort:   mviinet.DefaultServicePort,
	}
	flag.StringVar(&cfg.root, "root", cfg.root, "Minos VII package root or iso directory to send")
	flag.StringVar(&cfg.listen, "listen", cfg.listen, "IPv4 address to bind")
	flag.IntVar(&cfg.discoveryPort, "discovery-port", cfg.discoveryPort, "UDP discovery port")
	flag.IntVar(&cfg.httpPort, "http-port", cfg.httpPort, "HTTP file-serving port")
	flag.IntVar(&cfg.telemetryPort, "telemetry-port", cfg.telemetryPort, "UDP telemetry port")
	flag.IntVar(&cfg.servicePort, "service-port", cfg.servicePort, "MVII UDP servicing port")
	flag.Parse()

	root, err := filepath.Abs(cfg.root)
	if err != nil {
		return config{}, err
	}
	cfg.root = root
	return cfg, nil
}

func startTelemetryUDP(cfg config, svc *serviceState) error {
	addr, err := net.ResolveUDPAddr("udp4", net.JoinHostPort(cfg.listen, strconv.Itoa(cfg.telemetryPort)))
	if err != nil {
		return err
	}
	conn, err := net.ListenUDP("udp4", addr)
	if err != nil {
		return err
	}
	go func() {
		defer conn.Close()
		buf := make([]byte, 64*1024)
		for {
			n, client, err := conn.ReadFromUDP(buf)
			if err != nil {
				log.Printf("telemetry read: %v", err)
				return
			}
			line := strings.TrimSpace(string(buf[:n]))
			if line == "" {
				line = "<empty>"
			}
			if strings.HasPrefix(line, mviinet.ServiceMagic) {
				svc.handleUDP(conn, client, line)
				continue
			}
			if strings.HasPrefix(line, mviinet.HostExecReqMagic) {
				go svc.handleHostExecUDP(conn, client, line)
				continue
			}
			if strings.HasPrefix(line, mviinet.ServiceAckMagic) {
				svc.recordDirectService(client.String(), line)
				continue
			}
			if strings.HasPrefix(line, mviinet.FileAckMagic) {
				continue
			}
			svc.recordTelemetry("udp", client.String(), line)
			log.Printf("telemetry udp from %s: %s", client, line)
		}
	}()
	return nil
}

func (s *serviceState) handleHTTPStatus(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "GET required", http.StatusMethodNotAllowed)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(s.snapshot())
}

func (s *serviceState) handleHTTPRoot(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet:
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(s.rootResponse())
	case http.MethodPost:
		body := http.MaxBytesReader(w, r.Body, 4096)
		defer body.Close()
		data, err := io.ReadAll(body)
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		root := strings.TrimSpace(string(data))
		var req rootRequest
		if json.Unmarshal(data, &req) == nil && strings.TrimSpace(req.Root) != "" {
			root = strings.TrimSpace(req.Root)
		}
		if err := s.setRoot(root); err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(s.rootResponse())
	default:
		http.Error(w, "GET or POST required", http.StatusMethodNotAllowed)
	}
}

func (s *serviceState) handleHTTPTarget(w http.ResponseWriter, r *http.Request) {
	switch r.Method {
	case http.MethodGet:
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]string{"target": s.serviceAddress()})
	case http.MethodPost:
		body := http.MaxBytesReader(w, r.Body, 4096)
		defer body.Close()
		data, err := io.ReadAll(body)
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		target := strings.TrimSpace(string(data))
		var req targetRequest
		if json.Unmarshal(data, &req) == nil {
			target = strings.TrimSpace(req.Target)
		}
		addr, err := normalizeServiceAddr(target, s.servicePortValue())
		if err != nil {
			http.Error(w, err.Error(), http.StatusBadRequest)
			return
		}
		s.mu.Lock()
		s.targetAddr = addr
		s.mu.Unlock()
		s.recordEvent("service target set: " + addr)
		w.Header().Set("Content-Type", "application/json")
		_ = json.NewEncoder(w).Encode(map[string]string{"target": addr})
	default:
		http.Error(w, "GET or POST required", http.StatusMethodNotAllowed)
	}
}

func (s *serviceState) handleHTTPEvents(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "GET required", http.StatusMethodNotAllowed)
		return
	}
	flusher, ok := w.(http.Flusher)
	if !ok {
		http.Error(w, "streaming unsupported", http.StatusInternalServerError)
		return
	}
	w.Header().Set("Content-Type", "text/event-stream")
	w.Header().Set("Cache-Control", "no-store")
	w.Header().Set("Connection", "keep-alive")

	send := func() bool {
		data, err := json.Marshal(s.snapshot())
		if err != nil {
			return false
		}
		if _, err := fmt.Fprintf(w, "event: snapshot\ndata: %s\n\n", data); err != nil {
			return false
		}
		flusher.Flush()
		return true
	}
	if !send() {
		return
	}
	ticker := time.NewTicker(500 * time.Millisecond)
	defer ticker.Stop()
	for {
		select {
		case <-r.Context().Done():
			return
		case <-ticker.C:
			if !send() {
				return
			}
		}
	}
}

func (s *serviceState) handleHTTPVolumes(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "GET required", http.StatusMethodNotAllowed)
		return
	}
	if s.serviceAddress() != "" {
		go func() { _, _ = s.dispatchCommand("volumes") }()
	} else {
		s.requestVolumeRefresh()
	}
	s.mu.Lock()
	volumes := append([]volumeEntry(nil), s.volumes...)
	s.mu.Unlock()
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(volumes)
}

func (s *serviceState) handleHTTPFiles(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "GET required", http.StatusMethodNotAllowed)
		return
	}
	rel, err := cleanOptionalRelativePath(r.URL.Query().Get("path"))
	if err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	abs := filepath.Join(s.currentRoot(), filepath.FromSlash(rel))
	entries, err := os.ReadDir(abs)
	if err != nil {
		http.Error(w, err.Error(), http.StatusNotFound)
		return
	}
	result := fileListResponse{Path: rel, Parent: parentRelativePath(rel)}
	for _, entry := range entries {
		if strings.HasPrefix(entry.Name(), ".") {
			continue
		}
		entryRel := entry.Name()
		if rel != "" {
			entryRel = rel + "/" + entry.Name()
		}
		item := fileEntry{Name: entry.Name(), Path: entryRel, Dir: entry.IsDir()}
		if !entry.IsDir() {
			info, err := entry.Info()
			if err == nil {
				item.Size = info.Size()
			}
			s.mu.Lock()
			file, ok := s.fileIndex[entryRel]
			s.mu.Unlock()
			if ok {
				item.Size = file.Size
				item.SHA256 = file.SHA256
			}
		}
		result.Entries = append(result.Entries, item)
	}
	sort.Slice(result.Entries, func(i, j int) bool {
		if result.Entries[i].Dir != result.Entries[j].Dir {
			return result.Entries[i].Dir
		}
		return strings.ToLower(result.Entries[i].Name) < strings.ToLower(result.Entries[j].Name)
	})
	w.Header().Set("Content-Type", "application/json")
	_ = json.NewEncoder(w).Encode(result)
}

func (s *serviceState) handleHTTPTransfer(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "POST required", http.StatusMethodNotAllowed)
		return
	}
	body := http.MaxBytesReader(w, r.Body, 4096)
	defer body.Close()
	var req transferRequest
	if err := json.NewDecoder(body).Decode(&req); err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	rel, err := cleanOptionalRelativePath(req.Source)
	if err != nil || rel == "" {
		http.Error(w, "invalid source", http.StatusBadRequest)
		return
	}
	s.mu.Lock()
	file, ok := s.fileIndex[rel]
	s.mu.Unlock()
	if !ok {
		http.Error(w, "source must be a served file", http.StatusBadRequest)
		return
	}
	destIsDir := strings.HasSuffix(strings.TrimSpace(strings.ReplaceAll(req.Destination, "\\", "/")), "/")
	dest := sanitizeRemotePath(req.Destination)
	if dest == "" {
		http.Error(w, "invalid destination", http.StatusBadRequest)
		return
	}
	if destIsDir {
		dest += filepath.Base(rel)
	}
	if target := s.serviceAddress(); target != "" {
		if file.Size > 0xffffffff {
			http.Error(w, "MVII direct transfer supports files up to 4 GiB", http.StatusBadRequest)
			return
		}
		id := s.nextCommandID()
		if err := pushFileToMVII(target, id, filepath.Join(s.currentRoot(), filepath.FromSlash(rel)), dest, file.Size); err != nil {
			s.recordEvent(fmt.Sprintf("direct transfer to %s failed: %v", target, err))
			http.Error(w, err.Error(), http.StatusBadGateway)
			return
		}
		queued := serviceCommand{ID: id, Command: "transfer " + rel + " -> " + dest, CreatedAt: time.Now()}
		s.recordEvent(fmt.Sprintf("direct transfer complete #%d: %s -> %s", id, rel, dest))
		w.Header().Set("Content-Type", "application/json")
		w.WriteHeader(http.StatusAccepted)
		_ = json.NewEncoder(w).Encode(queued)
		return
	}
	fileURL := (&url.URL{Scheme: requestScheme(r), Host: r.Host, Path: "/files/" + rel}).String()
	cmd := fmt.Sprintf("fetch url=%s dest=%s size=%d sha256=%s", fileURL, dest, file.Size, file.SHA256)
	queued, err := s.dispatchCommand(cmd)
	if err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusAccepted)
	_ = json.NewEncoder(w).Encode(queued)
}

func (s *serviceState) handleHTTPCommand(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodPost {
		http.Error(w, "POST required", http.StatusMethodNotAllowed)
		return
	}
	body := http.MaxBytesReader(w, r.Body, 2048)
	defer body.Close()
	data, err := io.ReadAll(body)
	if err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	cmd := strings.TrimSpace(r.URL.Query().Get("op"))
	if cmd == "" {
		cmd = strings.TrimSpace(string(data))
	}
	queued, err := s.enqueue(cmd)
	if err != nil {
		http.Error(w, err.Error(), http.StatusBadRequest)
		return
	}
	w.Header().Set("Content-Type", "application/json")
	w.WriteHeader(http.StatusAccepted)
	_ = json.NewEncoder(w).Encode(queued)
}

func (s *serviceState) handleHTTPLogs(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "GET required", http.StatusMethodNotAllowed)
		return
	}
	s.mu.Lock()
	events := append([]string(nil), s.events...)
	telemetry := append([]string(nil), s.telemetry...)
	s.mu.Unlock()
	w.Header().Set("Content-Type", "text/plain; charset=utf-8")
	_, _ = w.Write([]byte("# MVII sender events\n"))
	for _, line := range events {
		_, _ = w.Write([]byte(line + "\n"))
	}
	_, _ = w.Write([]byte("\n# MVII telemetry\n"))
	for _, line := range telemetry {
		_, _ = w.Write([]byte(line + "\n"))
	}
}

func (s *serviceState) handleUI(w http.ResponseWriter, r *http.Request) {
	if r.Method != http.MethodGet {
		http.Error(w, "GET required", http.StatusMethodNotAllowed)
		return
	}
	w.Header().Set("Content-Type", "text/html; charset=utf-8")
	_, _ = w.Write([]byte(senderUIHTMLCompact))
}

func (s *serviceState) currentRoot() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.root
}

func (s *serviceState) manifestData() ([]byte, error) {
	s.mu.Lock()
	defer s.mu.Unlock()
	return mviinet.EncodeManifest(s.manifest)
}

func (s *serviceState) rootResponse() rootResponse {
	s.mu.Lock()
	defer s.mu.Unlock()
	return rootResponse{Root: s.root, Files: len(s.manifest.Files)}
}

func (s *serviceState) servicePortValue() int {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.servicePort > 0 {
		return s.servicePort
	}
	return mviinet.DefaultServicePort
}

func (s *serviceState) serviceAddress() string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return s.serviceAddressLocked()
}

func (s *serviceState) serviceAddressLocked() string {
	if s.targetAddr != "" {
		return s.targetAddr
	}
	if s.lastClient == "" {
		return ""
	}
	host, _, err := net.SplitHostPort(s.lastClient)
	if err != nil {
		host = s.lastClient
	}
	if host == "" {
		return ""
	}
	port := s.servicePort
	if port <= 0 {
		port = mviinet.DefaultServicePort
	}
	return net.JoinHostPort(host, strconv.Itoa(port))
}

func (s *serviceState) recordDirectService(target, line string) {
	volumes := parseServiceVolumes(line)
	targetPath, targetDirs := parseServiceDirs(line)
	servicePort := parseServicePort(line)
	s.mu.Lock()
	s.lastClient = target
	s.lastSeen = time.Now()
	s.lastMessage = line
	if servicePort > 0 {
		s.servicePort = servicePort
	}
	if volumes != nil {
		s.volumes = volumes
		s.volumeQueryInFlight = false
	}
	if targetPath != "" {
		s.targetPath = targetPath
		s.targetDirs = targetDirs
	}
	s.mu.Unlock()
}

func (s *serviceState) setRoot(root string) error {
	root = strings.TrimSpace(root)
	if root == "" {
		return fmt.Errorf("empty root")
	}
	abs, err := filepath.Abs(root)
	if err != nil {
		return err
	}
	info, err := os.Stat(abs)
	if err != nil {
		return err
	}
	if !info.IsDir() {
		return fmt.Errorf("%s is not a directory", abs)
	}
	manifest, err := mviinet.BuildManifest(abs)
	if err != nil {
		return err
	}
	fileIndex := make(map[string]mviinet.File, len(manifest.Files))
	for _, file := range manifest.Files {
		fileIndex[file.Path] = file
	}

	s.mu.Lock()
	s.root = abs
	s.manifest = manifest
	s.fileIndex = fileIndex
	s.events = append(s.events, time.Now().Format("15:04:05")+fmt.Sprintf(" sender root changed: %s", abs))
	if len(s.events) > maxEventHistory {
		s.events = append([]string(nil), s.events[len(s.events)-maxEventHistory:]...)
	}
	s.mu.Unlock()
	log.Printf("sender root changed: %s", abs)
	return nil
}

func (s *serviceState) snapshot() serviceSnapshot {
	s.mu.Lock()
	defer s.mu.Unlock()
	pending := append([]serviceCommand(nil), s.pending...)
	events := append([]string(nil), s.events...)
	telemetry := append([]string(nil), s.telemetry...)
	volumes := append([]volumeEntry(nil), s.volumes...)
	targetDirs := append([]volumeEntry(nil), s.targetDirs...)
	return serviceSnapshot{Root: s.root, LastClient: s.lastClient, LastSeen: s.lastSeen, LastMessage: s.lastMessage, LastTelemetry: s.lastTelemetry, Pending: pending, Events: events, Telemetry: telemetry, Volumes: volumes, TargetPath: s.targetPath, TargetDirs: targetDirs, TargetAddr: s.serviceAddressLocked(), ServicePort: s.servicePort}
}

func (s *serviceState) recordEvent(line string) {
	line = strings.TrimSpace(line)
	if line == "" {
		return
	}
	stamp := time.Now().Format("15:04:05")
	s.mu.Lock()
	defer s.mu.Unlock()
	s.events = append(s.events, stamp+" "+line)
	if len(s.events) > maxEventHistory {
		s.events = append([]string(nil), s.events[len(s.events)-maxEventHistory:]...)
	}
}

func (s *serviceState) recordTelemetry(source, client, line string) {
	line = strings.TrimSpace(line)
	if line == "" {
		line = "<empty>"
	}
	stamp := time.Now().Format("15:04:05")
	entry := stamp + " telemetry " + source + " " + client + ": " + line
	s.mu.Lock()
	defer s.mu.Unlock()
	s.lastTelemetry = line
	s.events = append(s.events, entry)
	s.telemetry = append(s.telemetry, entry)
	if len(s.events) > maxEventHistory {
		s.events = append([]string(nil), s.events[len(s.events)-maxEventHistory:]...)
	}
	if len(s.telemetry) > maxTelemetryHistory {
		s.telemetry = append([]string(nil), s.telemetry[len(s.telemetry)-maxTelemetryHistory:]...)
	}
}

func (s *serviceState) enqueue(cmd string) (serviceCommand, error) {
	cmd = sanitizeServiceCommand(cmd)
	if cmd == "" {
		return serviceCommand{}, fmt.Errorf("empty service command")
	}
	s.mu.Lock()
	defer s.mu.Unlock()
	queued := serviceCommand{ID: s.nextID, Command: cmd, CreatedAt: time.Now()}
	s.nextID++
	s.pending = append(s.pending, queued)
	s.events = append(s.events, queued.CreatedAt.Format("15:04:05")+fmt.Sprintf(" queued command #%d: %s", queued.ID, queued.Command))
	if len(s.events) > maxEventHistory {
		s.events = append([]string(nil), s.events[len(s.events)-maxEventHistory:]...)
	}
	log.Printf("service queued command #%d: %s", queued.ID, queued.Command)
	return queued, nil
}

func (s *serviceState) nextCommandID() uint64 {
	s.mu.Lock()
	defer s.mu.Unlock()
	id := s.nextID
	s.nextID++
	return id
}

func (s *serviceState) queueExisting(cmd serviceCommand) {
	s.mu.Lock()
	defer s.mu.Unlock()
	s.pending = append(s.pending, cmd)
	s.events = append(s.events, time.Now().Format("15:04:05")+fmt.Sprintf(" queued command #%d: %s", cmd.ID, cmd.Command))
	if len(s.events) > maxEventHistory {
		s.events = append([]string(nil), s.events[len(s.events)-maxEventHistory:]...)
	}
}

func (s *serviceState) dispatchCommand(cmd string) (serviceCommand, error) {
	cmd = sanitizeServiceCommand(cmd)
	if cmd == "" {
		return serviceCommand{}, fmt.Errorf("empty service command")
	}

	s.mu.Lock()
	queued := serviceCommand{ID: s.nextID, Command: cmd, CreatedAt: time.Now()}
	s.nextID++
	target := s.serviceAddressLocked()
	explicitTarget := s.targetAddr != ""
	if target == "" {
		s.pending = append(s.pending, queued)
		s.events = append(s.events, queued.CreatedAt.Format("15:04:05")+fmt.Sprintf(" queued command #%d: %s", queued.ID, queued.Command))
		if len(s.events) > maxEventHistory {
			s.events = append([]string(nil), s.events[len(s.events)-maxEventHistory:]...)
		}
		s.mu.Unlock()
		log.Printf("service queued command #%d: %s", queued.ID, queued.Command)
		return queued, nil
	}
	s.events = append(s.events, queued.CreatedAt.Format("15:04:05")+fmt.Sprintf(" direct command #%d -> %s: %s", queued.ID, target, queued.Command))
	if len(s.events) > maxEventHistory {
		s.events = append([]string(nil), s.events[len(s.events)-maxEventHistory:]...)
	}
	s.mu.Unlock()

	ack, err := sendDirectServiceCommand(target, queued)
	if err != nil {
		s.recordEvent(fmt.Sprintf("direct command #%d failed (%v)", queued.ID, err))
		if !explicitTarget {
			s.queueExisting(queued)
		}
		return queued, nil
	}
	s.recordDirectService(target, ack)
	s.recordEvent(fmt.Sprintf("direct command #%d acknowledged by %s", queued.ID, target))
	return queued, nil
}

func (s *serviceState) requestVolumeRefresh() {
	s.mu.Lock()
	defer s.mu.Unlock()
	if s.lastClient == "" || len(s.volumes) > 0 || s.volumeQueryInFlight || time.Since(s.lastVolumeQuery) < 30*time.Second {
		return
	}
	for _, pending := range s.pending {
		if pending.Command == "volumes" {
			s.volumeQueryInFlight = true
			return
		}
	}
	if s.lastSeen.IsZero() || time.Since(s.lastSeen) < 3*time.Second {
		return
	}
	queued := serviceCommand{ID: s.nextID, Command: "volumes", CreatedAt: time.Now()}
	s.nextID++
	s.lastVolumeQuery = queued.CreatedAt
	s.volumeQueryInFlight = true
	s.pending = append(s.pending, queued)
	s.events = append(s.events, queued.CreatedAt.Format("15:04:05")+fmt.Sprintf(" queued command #%d: %s", queued.ID, queued.Command))
	if len(s.events) > maxEventHistory {
		s.events = append([]string(nil), s.events[len(s.events)-maxEventHistory:]...)
	}
	log.Printf("service queued command #%d: %s", queued.ID, queued.Command)
}

func (s *serviceState) handleUDP(conn *net.UDPConn, client *net.UDPAddr, line string) {
	cmd := serviceCommand{}
	volumes := parseServiceVolumes(line)
	targetPath, targetDirs := parseServiceDirs(line)
	servicePort := parseServicePort(line)
	clientChanged := false
	s.mu.Lock()
	clientChanged = s.lastClient != "" && s.lastClient != client.String()
	if clientChanged {
		s.volumes = nil
		s.targetPath = ""
		s.targetDirs = nil
		s.volumeQueryInFlight = false
		s.lastVolumeQuery = time.Time{}
	}
	s.lastClient = client.String()
	s.lastSeen = time.Now()
	s.lastMessage = line
	if servicePort > 0 {
		s.servicePort = servicePort
	}
	if volumes != nil {
		s.volumes = volumes
		s.volumeQueryInFlight = false
	}
	if targetPath != "" {
		s.targetPath = targetPath
		s.targetDirs = targetDirs
	}
	if len(s.pending) > 0 {
		cmd = s.pending[0]
		s.pending = s.pending[1:]
	}
	s.mu.Unlock()

	if cmd.ID != 0 {
		reply := fmt.Sprintf("%s id=%d op=%s", mviinet.ServiceCommandMagic, cmd.ID, cmd.Command)
		_, _ = conn.WriteToUDP([]byte(reply), client)
		s.recordEvent(fmt.Sprintf("service %s -> command #%d %s", client, cmd.ID, cmd.Command))
		log.Printf("service %s -> command #%d %s", client, cmd.ID, cmd.Command)
		return
	}
	_, _ = conn.WriteToUDP([]byte(mviinet.ServiceCommandMagic+" id=0 op=none"), client)
	s.recordHeartbeat(client.String(), line)
}

func (s *serviceState) recordHeartbeat(client, line string) {
	now := time.Now()
	s.mu.Lock()
	defer s.mu.Unlock()
	s.lastHeartbeatMessage = line
	s.lastHeartbeatLog = now
}

func sanitizeServiceCommand(cmd string) string {
	cmd = strings.TrimSpace(cmd)
	cmd = strings.ReplaceAll(cmd, "\r", " ")
	cmd = strings.ReplaceAll(cmd, "\n", " ")
	cmd = strings.Join(strings.Fields(cmd), " ")
	if len(cmd) > 512 {
		cmd = cmd[:512]
	}
	return cmd
}

func parseServiceVolumes(line string) []volumeEntry {
	value := serviceToken(line, "volumes=")
	if value == "" {
		return nil
	}
	if value == "-" || value == "none" {
		return []volumeEntry{}
	}
	parts := strings.Split(value, ",")
	volumes := make([]volumeEntry, 0, len(parts))
	seen := map[string]bool{}
	for _, part := range parts {
		path := sanitizeRemotePath(part)
		if path == "" || !strings.HasPrefix(path, "/Volumes/") || seen[path] {
			continue
		}
		seen[path] = true
		volumes = append(volumes, volumeEntry{Name: filepath.Base(path), Path: path})
	}
	return volumes
}

func parseServiceDirs(line string) (string, []volumeEntry) {
	path := serviceToken(line, "dirpath=")
	if path == "" || path == "-" {
		return "", nil
	}
	path = sanitizeRemotePath(path)
	if path == "" {
		return "", nil
	}
	value := serviceToken(line, "dirs=")
	if value == "" || value == "-" || value == "none" {
		return path, []volumeEntry{}
	}
	parts := strings.Split(value, ",")
	dirs := make([]volumeEntry, 0, len(parts))
	seen := map[string]bool{}
	for _, part := range parts {
		name := strings.TrimSpace(part)
		if name == "" || strings.ContainsAny(name, "/\\\r\n\t ") {
			continue
		}
		dirPath := strings.TrimRight(path, "/") + "/" + name
		if seen[dirPath] {
			continue
		}
		seen[dirPath] = true
		dirs = append(dirs, volumeEntry{Name: name, Path: dirPath})
	}
	return path, dirs
}

func parseServicePort(line string) int {
	value := serviceToken(line, "service=")
	if value == "" {
		return 0
	}
	port, err := strconv.Atoi(value)
	if err != nil || port <= 0 || port > 65535 {
		return 0
	}
	return port
}

func serviceToken(line, token string) string {
	for _, field := range strings.Fields(line) {
		if strings.HasPrefix(field, token) {
			return strings.TrimPrefix(field, token)
		}
	}
	return ""
}

func decodeHostExecString(line, key string) (string, error) {
	raw := serviceToken(line, key+"=")
	if raw == "" {
		return "", nil
	}
	data, err := hex.DecodeString(raw)
	if err != nil {
		return "", fmt.Errorf("decode %s: %w", key, err)
	}
	return string(data), nil
}

func parseHostExecRequest(line string) (uint64, string, string, []string, error) {
	id, err := strconv.ParseUint(serviceToken(line, "id="), 10, 64)
	if err != nil || id == 0 {
		return 0, "", "", nil, fmt.Errorf("invalid host-exec id")
	}
	argc64, err := strconv.ParseUint(serviceToken(line, "argc="), 10, 32)
	if err != nil {
		return 0, "", "", nil, fmt.Errorf("invalid host-exec argc")
	}
	if argc64 > 128 {
		return 0, "", "", nil, fmt.Errorf("host-exec argc too large")
	}
	tool, err := decodeHostExecString(line, "tool")
	if err != nil {
		return 0, "", "", nil, err
	}
	tool = normalizeToolName(tool)
	if tool == "" {
		return 0, "", "", nil, fmt.Errorf("empty host-exec tool")
	}
	cwd, err := decodeHostExecString(line, "cwd")
	if err != nil {
		return 0, "", "", nil, err
	}
	if cwd == "" {
		cwd = "/"
	}
	args := make([]string, int(argc64))
	for i := range args {
		arg, err := decodeHostExecString(line, fmt.Sprintf("arg%d", i))
		if err != nil {
			return 0, "", "", nil, err
		}
		args[i] = arg
	}
	return id, tool, cwd, args, nil
}

func normalizeToolName(tool string) string {
	name := filepath.Base(strings.TrimSpace(tool))
	if strings.HasSuffix(strings.ToLower(name), ".virtua") {
		name = name[:len(name)-len(".virtua")]
	}
	return name
}

func executableFile(path string) bool {
	info, err := os.Stat(path)
	if err != nil || info.IsDir() {
		return false
	}
	if runtime.GOOS == "windows" {
		return true
	}
	return info.Mode()&0111 != 0
}

func uniqueCleanPaths(paths []string) []string {
	seen := make(map[string]bool, len(paths))
	out := make([]string, 0, len(paths))
	for _, path := range paths {
		if path == "" {
			continue
		}
		clean, err := filepath.Abs(filepath.Clean(path))
		if err != nil {
			clean = filepath.Clean(path)
		}
		if seen[clean] {
			continue
		}
		seen[clean] = true
		out = append(out, clean)
	}
	return out
}

func (s *serviceState) hostSearchBases() []string {
	root := s.currentRoot()
	exe, _ := os.Executable()
	exeDir := filepath.Dir(exe)
	bases := []string{
		root,
		filepath.Dir(root),
		filepath.Join(root, "..", "..", "..", "bin", "Release"),
		filepath.Join(root, "..", "..", "..", "bin", "Debug"),
		filepath.Join(filepath.Dir(root), "..", "..", "..", "bin", "Release"),
		filepath.Join(filepath.Dir(root), "..", "..", "..", "bin", "Debug"),
		exeDir,
		filepath.Dir(exeDir),
		filepath.Join(exeDir, "..", "..", "..", "bin", "Release"),
		filepath.Join(exeDir, "..", "..", "..", "bin", "Debug"),
		filepath.Join(exeDir, "..", "..", "..", "..", "stage", "External", "xbox"),
	}
	if cwd, err := os.Getwd(); err == nil {
		bases = append(bases, cwd)
	}
	return uniqueCleanPaths(bases)
}

func firstExistingDir(paths ...string) string {
	for _, path := range paths {
		if info, err := os.Stat(path); err == nil && info.IsDir() {
			return path
		}
	}
	return ""
}

func (s *serviceState) hostCompilerRoot() string {
	if env := os.Getenv("MVII_HOST_COMPILER_ROOT"); env != "" {
		if dir := firstExistingDir(env); dir != "" {
			return dir
		}
	}
	candidates := []string{}
	for _, base := range s.hostSearchBases() {
		candidates = append(candidates,
			filepath.Join(base, "host", "compiler"),
			filepath.Join(base, "bundles", "compiler"),
			filepath.Join(base, "compiler"))
	}
	return firstExistingDir(candidates...)
}

func (s *serviceState) hostBuilderRoot() string {
	if env := os.Getenv("MVII_HOST_BUILDER_ROOT"); env != "" {
		if dir := firstExistingDir(env); dir != "" {
			return dir
		}
	}
	candidates := []string{}
	for _, base := range s.hostSearchBases() {
		candidates = append(candidates,
			filepath.Join(base, "host", "builder"),
			filepath.Join(base, "bundles", "builder"),
			filepath.Join(base, "builder"))
	}
	return firstExistingDir(candidates...)
}

func (s *serviceState) hostConquerorRoot() string {
	if env := os.Getenv("MVII_HOST_CONQUEROR_ROOT"); env != "" {
		if dir := firstExistingDir(env); dir != "" {
			return dir
		}
	}
	candidates := []string{}
	for _, base := range s.hostSearchBases() {
		candidates = append(candidates,
			filepath.Join(base, "host", "conqueror"),
			filepath.Join(base, "conqueror-osx-x64"),
			filepath.Join(base, "conqueror-linux-x64"),
			filepath.Join(base, "conqueror"))
	}
	return firstExistingDir(candidates...)
}

func (s *serviceState) resolveHostTool(toolName string) (string, error) {
	toolName = normalizeToolName(toolName)
	if toolName == "" || strings.Contains(toolName, string(filepath.Separator)) {
		return "", os.ErrNotExist
	}

	if root := s.hostCompilerRoot(); root != "" {
		if candidate := filepath.Join(root, "bin", toolName); executableFile(candidate) {
			return candidate, nil
		}
	}
	if root := s.hostBuilderRoot(); root != "" {
		if candidate := filepath.Join(root, "bin", toolName); executableFile(candidate) {
			return candidate, nil
		}
		matches, _ := filepath.Glob(filepath.Join(root, "pkg", "tool", "*", toolName))
		for _, candidate := range matches {
			if executableFile(candidate) {
				return candidate, nil
			}
		}
	}
	if root := s.hostConquerorRoot(); root != "" {
		if candidate := filepath.Join(root, toolName); executableFile(candidate) {
			return candidate, nil
		}
	}
	if candidate, err := exec.LookPath(toolName); err == nil {
		return candidate, nil
	}
	return "", os.ErrNotExist
}

func (s *serviceState) virtualRoots() []string {
	root := s.currentRoot()
	roots := []string{
		root,
		filepath.Join(root, "usb-root"),
		filepath.Join(filepath.Dir(root), "usb-root"),
		filepath.Join(root, "..", "usb-root"),
		filepath.Join(root, "Contents", "Resources"),
	}
	return uniqueCleanPaths(roots)
}

func (s *serviceState) translateVirtualPath(value string) string {
	value = strings.ReplaceAll(value, "\\", "/")
	if strings.HasPrefix(value, "/Volumes/MVIIDATA/") ||
		strings.HasPrefix(value, "/Volumes/MINOSVII/") ||
		strings.HasPrefix(value, "/Volumes/USB/") {
		parts := strings.SplitN(strings.TrimPrefix(value, "/Volumes/"), "/", 2)
		if len(parts) == 2 {
			value = "/" + parts[1]
		}
	}
	if strings.HasPrefix(value, "/System/") || strings.HasPrefix(value, "/MVII/") {
		rel := strings.TrimPrefix(value, "/")
		roots := s.virtualRoots()
		for _, root := range roots {
			candidate := filepath.Join(root, filepath.FromSlash(rel))
			if _, err := os.Stat(candidate); err == nil {
				return candidate
			}
		}
		if len(roots) > 0 {
			return filepath.Join(roots[0], filepath.FromSlash(rel))
		}
	}
	if filepath.IsAbs(value) {
		return value
	}
	return value
}

func hostToolOptionTakesPath(arg string) bool {
	switch arg {
	case "-o", "-I", "-L", "-B", "-F", "-T", "-isystem", "-isysroot", "--sysroot", "--output", "--prefix":
		return true
	default:
		return false
	}
}

func (s *serviceState) translateHostToolArgument(arg string, forcePath bool) string {
	if arg == "" {
		return arg
	}
	if forcePath {
		return s.translateVirtualPath(arg)
	}
	if strings.HasPrefix(arg, "@") {
		return "@" + s.translateVirtualPath(strings.TrimPrefix(arg, "@"))
	}
	for _, prefix := range []string{"--sysroot=", "--gcc-toolchain=", "--prefix=", "--output="} {
		if strings.HasPrefix(arg, prefix) {
			return prefix + s.translateVirtualPath(strings.TrimPrefix(arg, prefix))
		}
	}
	for _, prefix := range []string{"-I", "-L", "-B", "-F", "-T"} {
		if strings.HasPrefix(arg, prefix+"/") && len(arg) > len(prefix) {
			return prefix + s.translateVirtualPath(arg[len(prefix):])
		}
	}
	return s.translateVirtualPath(arg)
}

func (s *serviceState) hostWorkingDirectory(cwd string) string {
	translated := s.translateVirtualPath(cwd)
	if info, err := os.Stat(translated); err == nil && info.IsDir() {
		return translated
	}
	for _, root := range s.virtualRoots() {
		if info, err := os.Stat(root); err == nil && info.IsDir() {
			return root
		}
	}
	return s.currentRoot()
}

func appendOrReplaceEnv(env []string, key, value string) []string {
	prefix := key + "="
	for i, entry := range env {
		if strings.HasPrefix(entry, prefix) {
			env[i] = prefix + value
			return env
		}
	}
	return append(env, prefix+value)
}

func (s *serviceState) hostExecEnvironment() []string {
	env := os.Environ()
	pathParts := []string{}
	if root := s.hostCompilerRoot(); root != "" {
		pathParts = append(pathParts, filepath.Join(root, "bin"))
	}
	if root := s.hostBuilderRoot(); root != "" {
		pathParts = append(pathParts, filepath.Join(root, "bin"))
		env = appendOrReplaceEnv(env, "GOROOT", root)
		env = appendOrReplaceEnv(env, "GOTOOLCHAIN", "local")
	}
	if root := s.hostConquerorRoot(); root != "" {
		pathParts = append(pathParts, root)
	}
	if existing := os.Getenv("PATH"); existing != "" {
		pathParts = append(pathParts, existing)
	}
	if len(pathParts) > 0 {
		env = appendOrReplaceEnv(env, "PATH", strings.Join(pathParts, string(os.PathListSeparator)))
	}
	env = appendOrReplaceEnv(env, "VIRTUA_SYSROOT",
		s.translateVirtualPath("/System/Applications/Compiler/sysroot/x86_64-unknown-none-elf"))
	env = appendOrReplaceEnv(env, "VIRTUA_RESOURCE_DIR",
		s.translateVirtualPath("/System/Applications/Compiler/lib/clang"))
	env = appendOrReplaceEnv(env, "VIRTUA_LINKER_SCRIPT",
		s.translateVirtualPath("/System/Applications/Compiler/share/virtua/linker_x86_64.ld"))
	return env
}

func sendHostExecDone(conn *net.UDPConn, client *net.UDPAddr, id uint64, code int, errno int) {
	line := fmt.Sprintf("%s id=%d code=%d errno=%d", mviinet.HostExecDoneMagic, id, code, errno)
	_, _ = conn.WriteToUDP([]byte(line), client)
}

func sendHostExecOutput(conn *net.UDPConn, client *net.UDPAddr, id uint64, stream string, data []byte) {
	const chunk = 480
	for len(data) > 0 {
		n := len(data)
		if n > chunk {
			n = chunk
		}
		line := fmt.Sprintf("%s id=%d stream=%s data=%s",
			mviinet.HostExecOutMagic, id, stream, hex.EncodeToString(data[:n]))
		_, _ = conn.WriteToUDP([]byte(line), client)
		data = data[n:]
	}
}

func pipeHostExecOutput(conn *net.UDPConn, client *net.UDPAddr, id uint64, stream string, r io.Reader, wg *sync.WaitGroup) {
	defer wg.Done()
	buf := make([]byte, 2048)
	for {
		n, err := r.Read(buf)
		if n > 0 {
			sendHostExecOutput(conn, client, id, stream, buf[:n])
		}
		if err != nil {
			return
		}
	}
}

func (s *serviceState) handleHostExecUDP(conn *net.UDPConn, client *net.UDPAddr, line string) {
	id, tool, cwd, args, err := parseHostExecRequest(line)
	if err != nil {
		if parsedID, parseErr := strconv.ParseUint(serviceToken(line, "id="), 10, 64); parseErr == nil {
			id = parsedID
		}
		sendHostExecDone(conn, client, id, 126, 22)
		log.Printf("host_exec parse from %s: %v", client, err)
		return
	}

	hostTool, err := s.resolveHostTool(tool)
	if err != nil {
		sendHostExecOutput(conn, client, id, "stderr", []byte(fmt.Sprintf("%s.virtua: host tool %q was not found by sender.\n", tool, tool)))
		sendHostExecDone(conn, client, id, 127, 2)
		return
	}

	forwarded := make([]string, 0, len(args))
	nextIsPath := false
	for i, arg := range args {
		if i == 0 {
			continue
		}
		forwarded = append(forwarded, s.translateHostToolArgument(arg, nextIsPath))
		nextIsPath = hostToolOptionTakesPath(arg)
	}

	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Minute)
	defer cancel()
	cmd := exec.CommandContext(ctx, hostTool, forwarded...)
	cmd.Dir = s.hostWorkingDirectory(cwd)
	cmd.Env = s.hostExecEnvironment()

	stdout, err := cmd.StdoutPipe()
	if err != nil {
		sendHostExecOutput(conn, client, id, "stderr", []byte(err.Error()+"\n"))
		sendHostExecDone(conn, client, id, 126, 0)
		return
	}
	stderr, err := cmd.StderrPipe()
	if err != nil {
		sendHostExecOutput(conn, client, id, "stderr", []byte(err.Error()+"\n"))
		sendHostExecDone(conn, client, id, 126, 0)
		return
	}
	if err := cmd.Start(); err != nil {
		errno := 0
		code := 126
		if errors.Is(err, os.ErrNotExist) {
			errno = 2
			code = 127
		}
		sendHostExecOutput(conn, client, id, "stderr", []byte(err.Error()+"\n"))
		sendHostExecDone(conn, client, id, code, errno)
		return
	}

	var wg sync.WaitGroup
	wg.Add(2)
	go pipeHostExecOutput(conn, client, id, "stdout", stdout, &wg)
	go pipeHostExecOutput(conn, client, id, "stderr", stderr, &wg)
	waitErr := cmd.Wait()
	wg.Wait()

	code := 0
	if waitErr != nil {
		code = 126
		if exitErr, ok := waitErr.(*exec.ExitError); ok {
			code = exitErr.ExitCode()
		}
		if ctx.Err() == context.DeadlineExceeded {
			code = 124
			sendHostExecOutput(conn, client, id, "stderr", []byte(tool+".virtua: host bridge timed out.\n"))
		}
	}
	sendHostExecDone(conn, client, id, code, 0)
	log.Printf("host_exec %s from %s -> %d", tool, client, code)
}

func cleanOptionalRelativePath(path string) (string, error) {
	path = strings.TrimSpace(strings.ReplaceAll(path, "\\", "/"))
	path = strings.TrimPrefix(path, "/")
	if path == "" || path == "." {
		return "", nil
	}
	clean, err := mviinet.CleanRelativePath(path)
	if err != nil {
		return "", err
	}
	return filepath.ToSlash(clean), nil
}

func parentRelativePath(path string) string {
	path = strings.Trim(strings.ReplaceAll(path, "\\", "/"), "/")
	if path == "" {
		return ""
	}
	parent := filepath.ToSlash(filepath.Dir(filepath.FromSlash(path)))
	if parent == "." {
		return ""
	}
	return parent
}

func sanitizeRemotePath(path string) string {
	path = strings.TrimSpace(strings.ReplaceAll(path, "\\", "/"))
	if path == "" || !strings.HasPrefix(path, "/") || strings.ContainsAny(path, "\r\n\t ") {
		return ""
	}
	clean := filepath.ToSlash(filepath.Clean(filepath.FromSlash(path)))
	if clean == "." || clean == "/" || strings.HasPrefix(clean, "../") {
		return ""
	}
	return clean
}

func requestScheme(r *http.Request) string {
	if r.TLS != nil || strings.EqualFold(r.Header.Get("X-Forwarded-Proto"), "https") {
		return "https"
	}
	return "http"
}

func normalizeServiceAddr(value string, defaultPort int) (string, error) {
	value = strings.TrimSpace(value)
	if value == "" {
		return "", nil
	}
	if defaultPort <= 0 {
		defaultPort = mviinet.DefaultServicePort
	}
	host, port, err := net.SplitHostPort(value)
	if err != nil {
		if strings.Contains(value, ":") && strings.Count(value, ":") == 1 {
			h, p, splitErr := net.SplitHostPort(value)
			if splitErr == nil {
				host, port = h, p
			} else {
				parts := strings.Split(value, ":")
				host, port = parts[0], parts[1]
			}
		} else {
			host = value
			port = strconv.Itoa(defaultPort)
		}
	}
	if host == "" {
		return "", fmt.Errorf("empty MVII service host")
	}
	p, err := strconv.Atoi(port)
	if err != nil || p <= 0 || p > 65535 {
		return "", fmt.Errorf("invalid MVII service port %q", port)
	}
	return net.JoinHostPort(host, strconv.Itoa(p)), nil
}

func sendDirectServiceCommand(target string, cmd serviceCommand) (string, error) {
	line := fmt.Sprintf("%s id=%d op=%s", mviinet.ServiceCommandMagic, cmd.ID, cmd.Command)
	return sendUDPWithAck(target, []byte(line), cmd.ID, mviinet.ServiceAckMagic, "", 0)
}

func pushFileToMVII(target string, id uint64, sourcePath, dest string, size int64) error {
	file, err := os.Open(sourcePath)
	if err != nil {
		return err
	}
	defer file.Close()

	const chunkSize = 1024
	chunks := int64(0)
	if size > 0 {
		chunks = (size + chunkSize - 1) / chunkSize
	}
	begin := fmt.Sprintf("%s id=%d dest=%s size=%d chunks=%d", mviinet.FileBeginMagic, id, dest, size, chunks)
	if _, err := sendUDPWithAck(target, []byte(begin), id, mviinet.FileAckMagic, "begin", 0); err != nil {
		return err
	}

	buf := make([]byte, chunkSize)
	offset := int64(0)
	index := uint32(0)
	for {
		n, readErr := file.Read(buf)
		if n > 0 {
			header := fmt.Sprintf("%s id=%d index=%d offset=%d size=%d\n", mviinet.FileChunkMagic, id, index, offset, n)
			packet := make([]byte, len(header)+n)
			copy(packet, header)
			copy(packet[len(header):], buf[:n])
			if _, err := sendUDPWithAck(target, packet, id, mviinet.FileAckMagic, "chunk", index); err != nil {
				_, _ = sendUDPWithAck(target, []byte(fmt.Sprintf("%s id=%d op=cancel-transfer", mviinet.ServiceCommandMagic, id)), id, mviinet.ServiceAckMagic, "", 0)
				return err
			}
			offset += int64(n)
			index++
		}
		if errors.Is(readErr, io.EOF) {
			break
		}
		if readErr != nil {
			return readErr
		}
	}
	if offset != size {
		return fmt.Errorf("read %d bytes from %s, expected %d", offset, sourcePath, size)
	}
	end := fmt.Sprintf("%s id=%d size=%d", mviinet.FileEndMagic, id, size)
	_, err = sendUDPWithAck(target, []byte(end), id, mviinet.FileAckMagic, "end", 0)
	return err
}

func sendUDPWithAck(target string, packet []byte, id uint64, magic, phase string, index uint32) (string, error) {
	addr, err := net.ResolveUDPAddr("udp4", target)
	if err != nil {
		return "", err
	}
	conn, err := net.DialUDP("udp4", nil, addr)
	if err != nil {
		return "", err
	}
	defer conn.Close()

	ack := make([]byte, 512)
	var lastErr error
	for attempt := 0; attempt < 5; attempt++ {
		if _, err := conn.Write(packet); err != nil {
			lastErr = err
			continue
		}
		_ = conn.SetReadDeadline(time.Now().Add(750 * time.Millisecond))
		n, err := conn.Read(ack)
		if err != nil {
			lastErr = err
			continue
		}
		line := strings.TrimSpace(string(ack[:n]))
		if !strings.HasPrefix(line, magic) {
			lastErr = fmt.Errorf("unexpected ack %q", line)
			continue
		}
		if serviceToken(line, "id=") != strconv.FormatUint(id, 10) {
			lastErr = fmt.Errorf("ack id mismatch: %s", line)
			continue
		}
		if phase != "" && serviceToken(line, "phase=") != phase {
			lastErr = fmt.Errorf("ack phase mismatch: %s", line)
			continue
		}
		if phase == "chunk" && serviceToken(line, "index=") != strconv.FormatUint(uint64(index), 10) {
			lastErr = fmt.Errorf("ack chunk mismatch: %s", line)
			continue
		}
		if ok := serviceToken(line, "ok="); ok != "" && ok != "1" {
			return line, fmt.Errorf("MVII rejected packet: %s", line)
		}
		return line, nil
	}
	if lastErr == nil {
		lastErr = fmt.Errorf("no ack from %s", target)
	}
	return "", lastErr
}

/*
const senderUIHTML = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MVII Servicing</title>
<style>
:root{color-scheme:dark;--bg:#080b12;--panel:#101827;--panel2:#0c1320;--line:#24344f;--text:#e6edf7;--muted:#90a2bd;--ok:#54e39e;--warn:#ffd166;--bad:#ff5f7e;--accent:#7cc7ff;--purple:#b69cff}*{box-sizing:border-box}body{margin:0;background:radial-gradient(circle at 20% -10%,#1f3455 0,#0b1020 38%,#080b12 100%);color:var(--text);font:14px/1.45 ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}header{display:flex;gap:18px;align-items:center;justify-content:space-between;padding:18px 22px;border-bottom:1px solid #23324a;background:rgba(8,11,18,.82);backdrop-filter:blur(12px);position:sticky;top:0;z-index:2}h1{font-size:18px;margin:0;letter-spacing:.08em;text-transform:uppercase}.pill{display:inline-flex;align-items:center;gap:8px;border:1px solid var(--line);border-radius:999px;padding:6px 10px;color:var(--muted);background:#0b1220}.dot{width:9px;height:9px;border-radius:50%;background:var(--bad);box-shadow:0 0 12px var(--bad)}.dot.online{background:var(--ok);box-shadow:0 0 12px var(--ok)}main{display:grid;grid-template-columns:360px minmax(0,1fr);gap:16px;padding:16px}.card{background:linear-gradient(180deg,rgba(18,28,46,.94),rgba(11,18,31,.94));border:1px solid var(--line);border-radius:18px;box-shadow:0 16px 48px rgba(0,0,0,.35);overflow:hidden}.card h2{font-size:13px;letter-spacing:.12em;text-transform:uppercase;margin:0;padding:13px 15px;border-bottom:1px solid var(--line);color:#bcd0ef}.body{padding:14px}.grid{display:grid;gap:10px}.kv{display:grid;grid-template-columns:92px 1fr;gap:8px;color:var(--muted)}.kv b{color:var(--text);font-weight:600;overflow-wrap:anywhere}button,input{font:inherit}button{border:0;border-radius:12px;padding:10px 12px;background:#1d87d8;color:white;cursor:pointer;font-weight:700;box-shadow:inset 0 -1px rgba(0,0,0,.25)}button:hover{filter:brightness(1.1)}button.secondary{background:#263852;color:#dbe8fb}button.warn{background:#bf7b13}button.bad{background:#b73552}.buttons{display:grid;grid-template-columns:1fr 1fr;gap:9px}.command{display:flex;gap:8px}.command input{flex:1;min-width:0;background:#07101e;color:var(--text);border:1px solid var(--line);border-radius:12px;padding:10px 12px}.stream{aspect-ratio:16/9;min-height:280px;display:flex;align-items:center;justify-content:center;background:repeating-linear-gradient(135deg,#07101d,#07101d 14px,#0a1424 14px,#0a1424 28px);border:1px solid #1c2a42;border-radius:14px;color:var(--muted);text-align:center;padding:24px}.log{height:360px;overflow:auto;background:#050a12;border:1px solid #1b2a43;border-radius:14px;padding:12px;font-family:ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:12px;white-space:pre-wrap}.log .svc{color:var(--accent)}.log .tel{color:#c6d4ea}.log .cmd{color:var(--purple)}.pending{display:flex;flex-wrap:wrap;gap:8px}.pending span{border:1px solid #314566;background:#121f34;border-radius:999px;padding:5px 9px;color:#cfe1ff}.hint{color:var(--muted);font-size:12px;margin-top:8px}.row{display:grid;grid-template-columns:1fr 1fr 1fr;gap:9px}@media(max-width:900px){main{grid-template-columns:1fr}.row{grid-template-columns:1fr}.buttons{grid-template-columns:1fr}}
</style>
</head>
<body>
<header><div><h1>MVII Servicing Console</h1><div class="hint">Control plane over sender HTTP + UDP heartbeat. Boot package and files are served by this same process.</div></div><div class="pill"><span id="dot" class="dot"></span><span id="online">offline</span></div></header>
<main>
<section class="grid">
  <div class="card"><h2>Device</h2><div class="body grid">
    <div class="kv"><span>Client</span><b id="client">-</b></div>
    <div class="kv"><span>Last seen</span><b id="seen">-</b></div>
    <div class="kv"><span>Status</span><b id="message">-</b></div>
    <div class="kv"><span>Telemetry</span><b id="lastTelemetry">-</b></div>
    <div class="kv"><span>Pending</span><b id="pendingCount">0</b></div>
    <div><a href="/service/logs" target="_blank" style="color:var(--accent)">Open copyable logs</a></div>
  </div></div>
  <div class="card"><h2>Commands</h2><div class="body grid">
    <div class="buttons">
      <button onclick="sendCmd('ping')">Ping</button>
      <button class="warn" onclick="sendCmd('reboot')">Reboot Updated MVII</button>
      <button class="bad" onclick="sendCmd('reboot')">Reboot</button>
      <button class="secondary" onclick="sendCmd('stream-start')">Start Stream</button>
      <button class="secondary" onclick="sendCmd('stream-stop')">Stop Stream</button>
      <button class="secondary" onclick="sendCmd('input-test')">Input Test</button>
    </div>
    <div class="command"><input id="cmd" placeholder="custom command, e.g. key A down"><button onclick="sendCustom()">Send</button></div>
    <div class="hint">Implemented on MVII now: ping, reboot, restart, update-reboot, ota-reboot. Stream/input/OTA commands are queued and visible while we wire their MVII handlers.</div>
  </div></div>
  <div class="card"><h2>Pending Queue</h2><div class="body"><div id="pending" class="pending"></div></div></div>
</section>
<section class="grid">
  <div class="card"><h2>Stream</h2><div class="body"><div id="stream" class="stream"><div><b>MVII stream not connected yet</b><br>Next step: target sends framebuffer/audio packets to sender; this panel will render them.</div></div></div></div>
  <div class="card"><h2>Telemetry</h2><div class="body"><div id="telemetry" class="log"></div></div></div>
  <div class="card"><h2>Live Log</h2><div class="body"><div id="log" class="log"></div></div></div>
</section>
</main>
<script>
const $=id=>document.getElementById(id);
function age(ts){ if(!ts||ts.startsWith('0001-')) return '-'; const d=new Date(ts); const s=Math.max(0,Math.round((Date.now()-d.getTime())/1000)); return s<2?'now':s+'s ago'; }
function esc(s){ return String(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
async function refresh(){
  try{
    const r=await fetch('/service',{cache:'no-store'}); const s=await r.json();
    const online=s.lastSeen && !String(s.lastSeen).startsWith('0001-') && (Date.now()-new Date(s.lastSeen).getTime()<5000);
    $('dot').className='dot '+(online?'online':''); $('online').textContent=online?'online':'offline';
    $('client').textContent=s.lastClient||'-'; $('seen').textContent=age(s.lastSeen); $('message').textContent=s.lastMessage||'-'; $('lastTelemetry').textContent=s.lastTelemetry||'-';
    const pending=s.pending||[]; $('pendingCount').textContent=pending.length;
    $('pending').innerHTML=pending.length?pending.map(p=>'<span>#'+p.id+' '+esc(p.command)+'</span>').join(''):'<span>empty</span>';
    const events=s.events||[]; $('log').innerHTML=events.map(e=>'<div class="'+(e.includes('command')?'cmd':e.includes('telemetry')?'tel':'svc')+'">'+esc(e)+'</div>').join('');
    const telemetry=s.telemetry||[]; $('telemetry').innerHTML=telemetry.map(e=>'<div class="tel">'+esc(e)+'</div>').join(''); $('telemetry').scrollTop=$('telemetry').scrollHeight;
    $('log').scrollTop=$('log').scrollHeight;
  }catch(e){ $('online').textContent='sender unreachable'; $('dot').className='dot'; }
}
async function sendCmd(cmd){
  await fetch('/service/command',{method:'POST',body:cmd});
  refresh();
}
function sendCustom(){ const v=$('cmd').value.trim(); if(!v) return; $('cmd').value=''; sendCmd(v); }
$('cmd').addEventListener('keydown',e=>{ if(e.key==='Enter') sendCustom(); });
refresh(); setInterval(refresh,1000);
</script>
</body>
</html>`
*/

const senderUIHTMLCompact = `<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>MVII Sender</title>
<style media="not all">
:root{color-scheme:dark;--bg:#070a10;--panel:#101827;--panel2:#0b111d;--line:#253551;--text:#e8f0fb;--muted:#90a2bd;--ok:#54e39e;--bad:#ff5f7e;--accent:#7cc7ff;--warn:#ffd166}*{box-sizing:border-box}body{height:100vh;margin:0;overflow:hidden;background:radial-gradient(circle at 20% -20%,#213b62,#090d16 42%,#070a10);color:var(--text);font:13px/1.35 ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}header{height:54px;display:flex;align-items:center;justify-content:space-between;gap:12px;padding:8px 12px;border-bottom:1px solid var(--line);background:rgba(7,10,16,.9)}h1{margin:0;font-size:14px;letter-spacing:.12em;text-transform:uppercase}.sub{color:var(--muted);font-size:11px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;max-width:52vw}.status{display:flex;align-items:center;gap:8px;color:var(--muted)}.dot{width:9px;height:9px;border-radius:50%;background:var(--bad);box-shadow:0 0 12px var(--bad)}.dot.online{background:var(--ok);box-shadow:0 0 12px var(--ok)}.tools{display:flex;gap:7px;align-items:center}.icon{width:34px;height:34px;border:1px solid #33486b;border-radius:50%;display:grid;place-items:center;background:#15233a;color:var(--text);font-weight:800;cursor:pointer}.icon:hover{filter:brightness(1.18)}.icon.on{background:#0f6d47;border-color:#54e39e}.icon.bad{background:#522033;border-color:#9a3651}.icon.primary{background:#145d91;border-color:#2e9cec}main{height:calc(100vh - 54px);display:grid;grid-template-columns:minmax(460px,1.1fr) minmax(360px,.9fr);grid-template-rows:minmax(0,1fr) auto;gap:10px;padding:10px}.card{min-height:0;background:linear-gradient(180deg,rgba(17,27,45,.96),rgba(9,15,27,.96));border:1px solid var(--line);border-radius:14px;overflow:hidden;box-shadow:0 12px 34px rgba(0,0,0,.32)}.card h2{margin:0;padding:8px 10px;border-bottom:1px solid var(--line);font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:#bcd0ef;display:flex;align-items:center;justify-content:space-between}.body{padding:9px}.commander{display:grid;grid-template-columns:1fr 1fr;gap:8px;height:100%}.pane{min-height:0;display:grid;grid-template-rows:auto auto minmax(0,1fr);gap:7px}.bar{display:flex;gap:6px}.path,.dest{width:100%;min-width:0;border:1px solid #2b3d5d;border-radius:10px;background:#090f1a;color:var(--text);padding:7px 9px;font:inherit}.list{min-height:0;overflow:auto;border:1px solid #21314d;border-radius:11px;background:rgba(6,10,18,.58)}.row{display:grid;grid-template-columns:20px 1fr auto;gap:7px;align-items:center;padding:6px 8px;border-bottom:1px solid rgba(37,53,81,.55);cursor:pointer}.row:hover,.row.sel{background:#16253d}.row .name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.size{color:var(--muted);font-size:11px}.muted{color:var(--muted)}.small{font-size:11px}.transfer{display:grid;grid-template-columns:1fr 38px;gap:6px}.mini{border:1px solid #33486b;border-radius:10px;background:#15233a;color:var(--text);font-weight:800;cursor:pointer}.stream{height:100%;min-height:260px;display:grid;place-items:center;border-radius:12px;border:1px solid #20314d;background:linear-gradient(135deg,#05070c,#111b2d);color:#92a7c4;text-align:center;outline:none}.stream.on{border-color:#2e9cec;box-shadow:inset 0 0 0 1px rgba(124,199,255,.25)}.device{display:grid;grid-template-columns:72px 1fr;gap:4px 8px}.device span{color:var(--muted)}.device b{font-weight:600;overflow:hidden;text-overflow:ellipsis;white-space:nowrap}.telemetry{grid-column:1/3}.telemetry .body{padding:0}.telemetry summary{cursor:pointer;padding:8px 10px;color:#bcd0ef;list-style:none}.telemetry summary::-webkit-details-marker{display:none}.telemetry .log{height:145px;overflow:auto;border-top:1px solid var(--line);padding:8px 10px;background:rgba(4,7,12,.62);font:11px/1.35 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace}.tel{color:#88ffcb}.cmd{color:#ffd166}.svc{color:#9fc4ff}@media(max-width:860px){body{overflow:auto;height:auto}main{height:auto;display:block}.card{margin:10px}.commander{grid-template-columns:1fr}.telemetry{grid-column:auto}.sub{display:none}}
</style>
<style>
:root{--bg0:#050812;--bg1:#0a1220;--glass:rgba(14,24,42,.86);--glass2:rgba(9,16,29,.92);--edge:rgba(111,158,226,.28);--edge2:rgba(82,123,184,.42);--text:#eef6ff;--muted:#9fb2d0;--soft:#c7d8f5;--blue:#3bb2ff;--cyan:#59e1ff;--green:#59e3a5;--red:#ff6381;--amber:#ffd36a;--shadow:0 20px 60px rgba(0,0,0,.42)}*{box-sizing:border-box}html{height:100%;overflow:hidden}
body{height:100dvh;min-height:100vh;margin:0;overflow:hidden;display:grid;grid-template-rows:auto minmax(0,1fr);background:radial-gradient(circle at 14% -12%,rgba(73,119,190,.35),transparent 34%),radial-gradient(circle at 82% 4%,rgba(72,205,255,.15),transparent 30%),linear-gradient(145deg,#050812,#0a1020 52%,#05070d);color:var(--text);font:13px/1.4 Inter,ui-sans-serif,system-ui,-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif}
header{height:60px;display:flex;align-items:center;justify-content:space-between;gap:14px;padding:9px 16px;border-bottom:1px solid var(--edge);background:rgba(5,8,18,.78);backdrop-filter:blur(18px);box-shadow:0 12px 40px rgba(0,0,0,.22)}
h1{margin:0;font-size:15px;letter-spacing:.16em;text-transform:uppercase}.sub{margin-top:3px;color:var(--muted);font-size:12px;max-width:58vw;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}.tools{display:flex;align-items:center;gap:9px}.status{height:34px;display:flex;align-items:center;gap:8px;color:var(--soft);border:1px solid var(--edge);border-radius:999px;padding:0 11px;background:rgba(13,25,45,.7)}.dot{width:8px;height:8px;border-radius:50%;background:var(--red);box-shadow:0 0 14px var(--red)}.dot.online{background:var(--green);box-shadow:0 0 14px var(--green)}
.icon{width:36px;height:36px;border:1px solid var(--edge2);border-radius:50%;display:grid;place-items:center;background:linear-gradient(180deg,#172743,#0d1a30);color:#f3f8ff;font-weight:800;cursor:pointer;box-shadow:inset 0 1px rgba(255,255,255,.08),0 8px 20px rgba(0,0,0,.28)}.icon:hover{transform:translateY(-1px);filter:brightness(1.12)}.icon.primary{background:linear-gradient(180deg,#1069a6,#0c4775);border-color:#35acff}.icon.on{box-shadow:0 0 0 3px rgba(59,178,255,.14),inset 0 1px rgba(255,255,255,.1)}.icon.bad{background:linear-gradient(180deg,#6c2140,#431528);border-color:#a23a5f}
main{min-height:0;height:100%;display:grid;grid-template-columns:minmax(600px,1.15fr) minmax(360px,.85fr);grid-template-rows:minmax(0,1fr) 64px 36px;grid-template-areas:"commander stream" "device stream" "telemetry telemetry";gap:7px;padding:7px;overflow:hidden}.card{min-height:0;background:linear-gradient(180deg,var(--glass),var(--glass2));border:1px solid var(--edge);border-radius:14px;overflow:hidden;box-shadow:var(--shadow)}.card:nth-child(1){grid-area:commander}.card:nth-child(2){grid-area:stream}.card:nth-child(3){grid-area:device}.card:nth-child(4){grid-area:telemetry}.card h2{height:30px;margin:0;padding:0 12px;border-bottom:1px solid rgba(111,158,226,.22);font-size:10px;letter-spacing:.18em;text-transform:uppercase;color:#d7e7ff;display:flex;align-items:center;justify-content:space-between;background:rgba(7,14,27,.38)}.body{padding:7px;height:calc(100% - 30px)}
.commander{height:100%;display:grid;grid-template-columns:minmax(0,1fr) minmax(280px,.58fr);gap:8px}.pane{min-width:0;min-height:0;display:grid;grid-template-rows:34px minmax(0,1fr);gap:7px}.bar{display:grid;grid-template-columns:auto auto minmax(0,1fr);gap:7px}.pane:nth-child(2) .bar{grid-template-columns:auto minmax(0,1fr)}.path,.dest,.target{width:100%;min-width:0;border:1px solid rgba(116,161,225,.36);border-radius:11px;background:rgba(4,9,18,.75);color:var(--text);padding:7px 10px;outline:none}.path:focus,.dest:focus,.target:focus{border-color:var(--blue);box-shadow:0 0 0 3px rgba(59,178,255,.16)}.target{height:28px;padding:4px 8px;border-radius:9px}.small{font-size:11px}.muted{color:var(--muted)}.mini{height:32px;min-width:32px;border:1px solid rgba(116,161,225,.38);border-radius:11px;background:linear-gradient(180deg,#14243e,#0b1729);color:#eaf4ff;font-weight:800;cursor:pointer}.mini:hover{border-color:var(--blue);filter:brightness(1.12)}
.list{min-height:0;overflow:auto;border:1px solid rgba(116,161,225,.24);border-radius:14px;background:rgba(3,8,16,.62)}.row{display:grid;grid-template-columns:28px minmax(0,1fr) auto;gap:9px;align-items:center;min-height:38px;padding:8px 10px;border-bottom:1px solid rgba(116,161,225,.12);cursor:pointer}.row:last-child{border-bottom:0}.row:hover{background:rgba(59,178,255,.1)}.row.sel{background:linear-gradient(90deg,rgba(59,178,255,.22),rgba(89,225,255,.08));box-shadow:inset 3px 0 var(--blue)}.row .name{overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#edf6ff}.size{color:#8fa5c5;font-size:11px;margin-left:12px;white-space:nowrap}
.stream{height:100%;min-height:0;display:grid;place-items:center;border-radius:16px;border:1px solid rgba(59,178,255,.75);background:radial-gradient(circle at 50% 42%,rgba(59,178,255,.1),transparent 35%),linear-gradient(145deg,#050912,#0b1424);color:#acc2df;text-align:center;outline:none;box-shadow:inset 0 0 0 1px rgba(89,225,255,.1)}.stream b{color:#eff7ff}.stream.on{box-shadow:0 0 0 3px rgba(59,178,255,.12),inset 0 0 0 1px rgba(89,225,255,.18)}.device{height:100%;display:grid;grid-template-columns:70px minmax(90px,1fr) 52px minmax(70px,.5fr) 60px minmax(140px,1fr) 58px minmax(90px,1fr);gap:8px 10px;align-items:center}.device span{color:var(--muted);font-size:10px;text-transform:uppercase;letter-spacing:.08em}.device b{font-weight:700;overflow:hidden;text-overflow:ellipsis;white-space:nowrap;color:#f1f7ff}
.telemetry summary{height:36px;display:flex;align-items:center;gap:8px;cursor:pointer;padding:0 12px;list-style:none;color:#d7e7ff}.telemetry summary::-webkit-details-marker{display:none}.telemetry .body{height:180px;padding:0}.telemetry .log{height:180px;overflow:auto;border-top:1px solid rgba(111,158,226,.22);padding:10px 12px;background:rgba(3,8,16,.82);font:11px/1.45 ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;user-select:text}.tel{color:#93ffd0}.cmd{color:var(--amber)}.svc{color:#a8ccff}#selection{max-width:56%;white-space:nowrap;overflow:hidden;text-overflow:ellipsis;text-align:right}
@media(max-width:920px){body{height:auto;overflow:auto}header{position:sticky;top:0;z-index:3}.sub{display:none}main{height:auto;display:grid;grid-template-columns:1fr;grid-template-rows:auto;grid-template-areas:"commander" "stream" "device" "telemetry"}.commander{grid-template-columns:1fr}.stream{min-height:260px}.telemetry .body,.telemetry .log{height:220px}}
</style>
</head>
<body>
<header>
  <div><h1>MVII Sender</h1><div class="sub" id="subtitle">enter MVII IP or wait for heartbeat</div></div>
  <div class="tools">
    <button class="icon" title="Ping" aria-label="Ping" onclick="sendCmd('ping')">P</button>
    <button class="icon primary" id="streamBtn" title="Toggle stream" aria-label="Toggle stream" onclick="toggleStream()">S</button>
    <button class="icon" title="Transfer selected file" aria-label="Transfer selected file" onclick="transferSelected()">&rarr;</button>
    <button class="icon bad" title="Reboot MVII" aria-label="Reboot MVII" onclick="confirmReboot()">R</button>
    <div class="status"><span id="dot" class="dot"></span><span id="online">offline</span></div>
  </div>
</header>
<main>
  <section class="card"><h2>File Commander <span id="selection" class="muted small">no file selected</span></h2><div class="body commander">
    <div class="pane">
      <div class="bar"><button class="mini" title="Change sender root" onclick="chooseRoot()">O</button><button class="mini" title="Up" onclick="openLocal(parentPath(localPath))">..</button><input id="localPath" class="path" value="" aria-label="Sender path" placeholder="sender path"></div>
      <div id="localList" class="list"></div>
    </div>
    <div class="pane">
      <div class="bar"><button class="mini" title="Append selected filename" onclick="applyDestPath()">=</button><input id="destPath" class="dest" value="/Volumes/Data/" aria-label="Target destination"></div>
      <div id="volumeList" class="list"></div>
    </div>
  </div></section>
  <section class="card"><h2>Stream <span id="streamState" class="muted small">auto</span></h2><div class="body"><div id="stream" class="stream" tabindex="0"><div><b>Waiting for MVII</b><br>Stream starts automatically when the service heartbeat connects.<br>Pointer and keyboard input are captured here while streaming.</div></div></div></section>
  <section class="card"><h2>Device</h2><div class="body device"><span>Client</span><b id="client">-</b><span>Seen</span><b id="seen">-</b><span>Target</span><b><input id="targetAddr" class="target" placeholder="MVII IP:17775"></b><span>Status</span><b id="message">-</b></div></section>
  <details class="card telemetry" id="telemetryDetails"><summary>Telemetry <span id="telemetryCount" class="muted small">0</span> <button class="mini" onclick="copyTelemetry(event)">Copy</button> <button class="mini" id="followBtn" onclick="toggleTelemetryFollow(event)">Follow</button></summary><div class="body"><div id="telemetry" class="log"></div></div></details>
</main>
<script>
const $=id=>document.getElementById(id);
let localPath='';
let senderRoot='';
let selectedFile=null;
let mountedVolumes=[];
let targetPath='';
let targetDirs=[];
let serviceTarget='';
let lastProbeAt=0;
let telemetryFollow=true;
let streamWanted=true;
let streamStartedFor='';
let lastSnapshot=null;
function age(ts){ if(!ts||String(ts).startsWith('0001-')) return '-'; const d=new Date(ts); const s=Math.max(0,Math.round((Date.now()-d.getTime())/1000)); return s<2?'now':s+'s ago'; }
function esc(s){ return String(s||'').replace(/[&<>]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[c])); }
function fmtSize(n){ if(!n) return ''; if(n<1024) return n+' b'; if(n<1048576) return Math.round(n/1024)+' kb'; return (n/1048576).toFixed(1)+' mb'; }
function baseName(p){ p=String(p||'').replace(/\/+$/,''); const i=p.lastIndexOf('/'); return i>=0?p.slice(i+1):p; }
function extName(p){ const b=baseName(p); const i=b.lastIndexOf('.'); return i>0?b.slice(i+1):''; }
function parentPath(p){ p=String(p||'').replace(/^\/+|\/+$/g,''); const i=p.lastIndexOf('/'); return i<0?'':p.slice(0,i); }
function parentRemote(p){ p=String(p||'').replace(/\/+$/,''); const i=p.lastIndexOf('/'); const parent=i>0?p.slice(0,i):''; return parent==='/Volumes'?'':parent; }
function addRow(list,icon,name,size,selected,onClick){ const row=document.createElement('div'); row.className='row'+(selected?' sel':''); row.innerHTML='<span>'+esc(icon)+'</span><span class="name">'+esc(name)+'</span><span class="size">'+esc(size||'')+'</span>'; row.addEventListener('click',onClick); list.appendChild(row); }
async function chooseRoot(){ const next=prompt('Sender directory path',senderRoot||''); if(!next) return; const r=await fetch('/service/root',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({root:next})}); if(!r.ok){ alert(await r.text()); return; } const data=await r.json(); senderRoot=data.root||next; selectedFile=null; localPath=''; await openLocal(''); }
async function openLocal(path){ localPath=String(path||'').replace(/^\/+|\/+$/g,''); $('localPath').value=localPath; const r=await fetch('/service/files?path='+encodeURIComponent(localPath),{cache:'no-store'}); const data=await r.json(); localPath=data.path||''; $('localPath').value=localPath; const list=$('localList'); list.innerHTML=''; if(localPath) addRow(list,'..','Parent','',false,()=>openLocal(parentPath(localPath))); for(const e of data.entries||[]){ if(e.dir) addRow(list,'D',e.name,'',false,()=>openLocal(e.path)); else addRow(list,'F',e.name,fmtSize(e.size),selectedFile&&selectedFile.path===e.path,()=>selectFile(e)); } if(!list.children.length) addRow(list,'','empty','',false,()=>{}); }
function selectFile(e){ selectedFile=e; $('selection').textContent=e.path+' -> '+$('destPath').value; openLocal(localPath); }
function renderTarget(){ const list=$('volumeList'); list.innerHTML=''; if(targetPath){ addRow(list,'..','Parent','',false,()=>{ const parent=parentRemote(targetPath); if(parent) browseTarget(parent); else { targetPath=''; targetDirs=[]; renderTarget(); } }); addRow(list,'T',baseName(targetPath)||targetPath,'selected directory',true,()=>setDest(targetPath)); for(const d of targetDirs) addRow(list,'D',d.name,extName(d.name)||'dir',false,()=>browseTarget(d.path)); if(list.children.length===2) addRow(list,'','empty directory list','',false,()=>{}); return; } if(mountedVolumes&&mountedVolumes.length){ for(const v of mountedVolumes) addRow(list,'V',v.name||baseName(v.path),'volume',false,()=>browseTarget(v.path)); } else addRow(list,'','waiting for MVII mounted volumes','',false,()=>{}); }
function renderVolumes(vols){ mountedVolumes=vols||[]; renderTarget(); }
async function loadVolumes(){ const r=await fetch('/service/volumes',{cache:'no-store'}); renderVolumes(await r.json()); }
function setDest(path){ $('destPath').value=path.endsWith('/')?path:path+'/'; if(selectedFile) $('selection').textContent=selectedFile.path+' -> '+$('destPath').value; }
function browseTarget(path){ targetPath=path; targetDirs=[]; setDest(path); renderTarget(); sendCmd('list path='+path); }
function applyDestPath(){ if(selectedFile) $('destPath').value=$('destPath').value.replace(/\/$/,'')+'/'+selectedFile.name; }
async function transferSelected(){ if(!selectedFile){ alert('Select a sender file first.'); return; } const r=await fetch('/service/transfer',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({source:selectedFile.path,destination:$('destPath').value})}); if(!r.ok){ alert(await r.text()); return; } $('selection').textContent='queued '+selectedFile.path; }
async function sendCmd(cmd){ await fetch('/service/command',{method:'POST',body:cmd}); }
async function saveTarget(){ const v=$('targetAddr').value.trim(); const r=await fetch('/service/target',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({target:v})}); if(!r.ok){ alert(await r.text()); return; } const data=await r.json(); serviceTarget=data.target||''; $('targetAddr').value=serviceTarget; if(serviceTarget){ await sendCmd('ping'); await loadVolumes(); } }
function confirmReboot(){ if(confirm('Reboot MVII now?')) sendCmd('reboot'); }
function toggleStream(){ streamWanted=!streamWanted; updateStreamUI(); if(lastSnapshot&&lastSnapshot.lastClient) sendCmd(streamWanted?'stream-start':'stream-stop'); }
function updateStreamUI(){ $('streamBtn').className='icon primary '+(streamWanted?'on':''); $('streamState').textContent=streamWanted?'auto/on':'paused'; $('stream').className='stream '+(streamWanted?'on':''); }
function renderTelemetry(t){ $('telemetryCount').textContent=t.length; if(!$('telemetryDetails').open||!telemetryFollow) return; $('telemetry').innerHTML=t.slice(-120).map(e=>'<div class="tel">'+esc(e)+'</div>').join(''); $('telemetry').scrollTop=$('telemetry').scrollHeight; }
function copyTelemetry(e){ e.stopPropagation(); const text=((lastSnapshot&&lastSnapshot.telemetry)||[]).join('\n'); navigator.clipboard.writeText(text); }
function toggleTelemetryFollow(e){ e.stopPropagation(); telemetryFollow=!telemetryFollow; $('followBtn').textContent=telemetryFollow?'Follow':'Free'; if(telemetryFollow&&lastSnapshot) renderTelemetry(lastSnapshot.telemetry||[]); }
function renderSnapshot(s){ lastSnapshot=s; senderRoot=s.root||senderRoot; const online=s.lastSeen&&!String(s.lastSeen).startsWith('0001-')&&(Date.now()-new Date(s.lastSeen).getTime()<5000); $('dot').className='dot '+(online?'online':''); $('online').textContent=online?'online':'offline'; $('client').textContent=s.lastClient||'-'; $('seen').textContent=age(s.lastSeen); serviceTarget=s.targetAddr||serviceTarget; if(document.activeElement!==$('targetAddr')) $('targetAddr').value=serviceTarget||''; $('message').textContent=s.lastMessage||'-'; $('subtitle').textContent=serviceTarget?'servicing '+serviceTarget:(online?'heartbeat from '+(s.lastClient||'MVII'):'enter MVII IP or wait for heartbeat'); mountedVolumes=s.volumes||[]; if(s.targetPath){ targetPath=s.targetPath; targetDirs=s.targetDirs||[]; } renderTarget(); renderTelemetry(s.telemetry||[]); if(serviceTarget&&Date.now()-lastProbeAt>3000){ lastProbeAt=Date.now(); sendCmd('ping'); } if(online&&streamWanted&&s.lastClient&&streamStartedFor!==s.lastClient){ streamStartedFor=s.lastClient; sendCmd('stream-start'); } updateStreamUI(); }
function connectEvents(){ const es=new EventSource('/service/events'); es.addEventListener('snapshot',e=>renderSnapshot(JSON.parse(e.data))); es.onerror=()=>{ $('online').textContent='sender reconnecting'; $('dot').className='dot'; }; }
function captureInput(kind,e){ if(!streamWanted||!lastSnapshot||!lastSnapshot.lastClient) return; const r=$('stream').getBoundingClientRect(); const x=Math.max(0,Math.round((e.clientX-r.left)/r.width*1280)); const y=Math.max(0,Math.round((e.clientY-r.top)/r.height*720)); sendCmd('input type='+kind+' x='+x+' y='+y); }
$('localPath').addEventListener('keydown',e=>{ if(e.key==='Enter') openLocal($('localPath').value); });
$('destPath').addEventListener('input',()=>{ if(selectedFile) $('selection').textContent=selectedFile.path+' -> '+$('destPath').value; });
$('targetAddr').addEventListener('keydown',e=>{ if(e.key==='Enter') saveTarget(); });
$('targetAddr').addEventListener('blur',saveTarget);
$('telemetryDetails').addEventListener('toggle',()=>{ if($('telemetryDetails').open&&lastSnapshot) renderTelemetry(lastSnapshot.telemetry||[]); });
$('stream').addEventListener('pointerdown',e=>{ $('stream').focus(); captureInput('down',e); });
$('stream').addEventListener('pointerup',e=>captureInput('up',e));
$('stream').addEventListener('keydown',e=>{ if(streamWanted){ sendCmd('input key='+encodeURIComponent(e.key)+' state=down'); e.preventDefault(); } });
$('stream').addEventListener('keyup',e=>{ if(streamWanted){ sendCmd('input key='+encodeURIComponent(e.key)+' state=up'); e.preventDefault(); } });
loadVolumes(); openLocal(''); connectEvents(); updateStreamUI();
</script>
</body>
</html>`

func startDiscovery(cfg config) error {
	addr, err := net.ResolveUDPAddr("udp4", net.JoinHostPort(cfg.listen, strconv.Itoa(cfg.discoveryPort)))
	if err != nil {
		return err
	}
	conn, err := net.ListenUDP("udp4", addr)
	if err != nil {
		return err
	}
	go func() {
		defer conn.Close()
		buf := make([]byte, 2048)
		for {
			n, client, err := conn.ReadFromUDP(buf)
			if err != nil {
				log.Printf("discovery read: %v", err)
				return
			}
			if strings.TrimSpace(string(buf[:n])) != mviinet.DiscoveryMagic {
				continue
			}
			host := advertisedHost(cfg, client)
			reply := fmt.Sprintf("%s\nhttp://%s/manifest.json\n", mviinet.ResponseMagic, net.JoinHostPort(host, strconv.Itoa(cfg.httpPort)))
			if _, err := conn.WriteToUDP([]byte(reply), client); err != nil {
				log.Printf("discovery reply to %s: %v", client, err)
				continue
			}
			log.Printf("netloader ping from %s -> %s", client, strings.TrimSpace(reply))
		}
	}()
	return nil
}

func advertisedHost(cfg config, client *net.UDPAddr) string {
	if cfg.listen != "" && cfg.listen != "0.0.0.0" {
		return cfg.listen
	}
	conn, err := net.DialUDP("udp4", nil, client)
	if err != nil {
		return "127.0.0.1"
	}
	defer conn.Close()
	if local, ok := conn.LocalAddr().(*net.UDPAddr); ok && local.IP != nil {
		return local.IP.String()
	}
	return "127.0.0.1"
}
