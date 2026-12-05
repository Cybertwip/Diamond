package main

import (
	"context"
	"crypto/sha256"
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
	"path/filepath"
	"strconv"
	"strings"
	"time"

	"powerengine/deployment/internal/mviinet"
)

type config struct {
	configPath    string
	dest          string
	sender        string
	discoveryPort int
	timeout       time.Duration
	boot          bool
}

func main() {
	if err := run(); err != nil {
		log.Fatalf("netloader: %v", err)
	}
}

func run() error {
	cfg, err := parseFlags()
	if err != nil {
		return err
	}
	if cfg.sender == "" {
		cfg.sender, err = discoverSender(cfg)
		if err != nil {
			return err
		}
	}
	manifest, err := fetchManifest(cfg.sender)
	if err != nil {
		return err
	}
	if err := os.MkdirAll(cfg.dest, 0755); err != nil {
		return err
	}
	for _, file := range manifest.Files {
		if err := fetchFile(cfg.sender, cfg.dest, file); err != nil {
			return err
		}
	}
	fmt.Printf("MVII package loaded into %s\n", cfg.dest)
	if cfg.boot {
		fmt.Printf("Boot handoff requested. Chainload %s after platform integration.\n", filepath.Join(cfg.dest, "boot", "MinosVii.elf"))
	}
	return nil
}

func parseFlags() (config, error) {
	cfg := config{
		configPath:    "MVII/NETLOADER.CFG",
		dest:          "mvii-ota",
		discoveryPort: mviinet.DefaultDiscoveryPort,
		timeout:       10 * time.Second,
		boot:          true,
	}
	flag.StringVar(&cfg.configPath, "config", cfg.configPath, "USB netloader config path")
	flag.StringVar(&cfg.dest, "dest", cfg.dest, "destination directory for the received MVII package")
	flag.StringVar(&cfg.sender, "sender", "", "sender manifest URL; skips UDP discovery")
	flag.IntVar(&cfg.discoveryPort, "discovery-port", cfg.discoveryPort, "UDP discovery port")
	flag.DurationVar(&cfg.timeout, "timeout", cfg.timeout, "network discovery/fetch timeout")
	flag.BoolVar(&cfg.boot, "boot", cfg.boot, "print boot handoff after download")
	flag.Parse()

	if cfg.sender == "" {
		values, err := readKVFile(cfg.configPath)
		if err == nil {
			cfg.sender = values["SENDER"]
			if port := values["DISCOVERY_PORT"]; port != "" {
				n, err := strconv.Atoi(port)
				if err == nil && n > 0 {
					cfg.discoveryPort = n
				}
			}
		}
	}
	return cfg, nil
}

func readKVFile(path string) (map[string]string, error) {
	data, err := os.ReadFile(path)
	if err != nil {
		return nil, err
	}
	values := make(map[string]string)
	for _, line := range strings.Split(string(data), "\n") {
		line = strings.TrimSpace(line)
		if line == "" || strings.HasPrefix(line, "#") {
			continue
		}
		key, value, ok := strings.Cut(line, "=")
		if !ok {
			continue
		}
		values[strings.ToUpper(strings.TrimSpace(key))] = strings.TrimSpace(value)
	}
	return values, nil
}

func discoverSender(cfg config) (string, error) {
	addr := &net.UDPAddr{IP: net.IPv4bcast, Port: cfg.discoveryPort}
	conn, err := net.ListenUDP("udp4", nil)
	if err != nil {
		return "", err
	}
	defer conn.Close()
	if err := conn.SetDeadline(time.Now().Add(cfg.timeout)); err != nil {
		return "", err
	}
	if _, err := conn.WriteToUDP([]byte(mviinet.DiscoveryMagic), addr); err != nil {
		return "", err
	}
	buf := make([]byte, 2048)
	for {
		n, _, err := conn.ReadFromUDP(buf)
		if err != nil {
			return "", fmt.Errorf("sender discovery timed out on UDP port %d: %w", cfg.discoveryPort, err)
		}
		lines := strings.Split(strings.TrimSpace(string(buf[:n])), "\n")
		if len(lines) >= 2 && lines[0] == mviinet.ResponseMagic {
			return strings.TrimSpace(lines[1]), nil
		}
	}
}

func fetchManifest(manifestURL string) (mviinet.Manifest, error) {
	ctx, cancel := context.WithTimeout(context.Background(), 30*time.Second)
	defer cancel()
	req, err := http.NewRequestWithContext(ctx, http.MethodGet, manifestURL, nil)
	if err != nil {
		return mviinet.Manifest{}, err
	}
	resp, err := http.DefaultClient.Do(req)
	if err != nil {
		return mviinet.Manifest{}, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return mviinet.Manifest{}, fmt.Errorf("%s returned %s", manifestURL, resp.Status)
	}
	var manifest mviinet.Manifest
	if err := json.NewDecoder(resp.Body).Decode(&manifest); err != nil {
		return mviinet.Manifest{}, err
	}
	return manifest, nil
}

func fetchFile(manifestURL, dest string, file mviinet.File) error {
	rel, err := mviinet.CleanRelativePath(file.Path)
	if err != nil {
		return err
	}
	fileURL, err := resolveFileURL(manifestURL, rel)
	if err != nil {
		return err
	}
	target := filepath.Join(dest, rel)
	if ok, err := alreadyHave(target, file); err != nil {
		return err
	} else if ok {
		log.Printf("ok %s", rel)
		return nil
	}
	if err := os.MkdirAll(filepath.Dir(target), 0755); err != nil {
		return err
	}
	tmp := target + ".tmp"
	if err := downloadTo(tmp, fileURL, file); err != nil {
		_ = os.Remove(tmp)
		return err
	}
	return os.Rename(tmp, target)
}

func resolveFileURL(manifestURL, rel string) (string, error) {
	u, err := url.Parse(manifestURL)
	if err != nil {
		return "", err
	}
	u.Path = "/files/" + strings.ReplaceAll(rel, string(filepath.Separator), "/")
	u.RawQuery = ""
	return u.String(), nil
}

func alreadyHave(path string, file mviinet.File) (bool, error) {
	st, err := os.Stat(path)
	if errors.Is(err, os.ErrNotExist) {
		return false, nil
	}
	if err != nil {
		return false, err
	}
	if st.Size() != file.Size {
		return false, nil
	}
	sum, _, err := mviinet.HashFile(path)
	return sum == file.SHA256, err
}

func downloadTo(path, fileURL string, file mviinet.File) error {
	resp, err := http.Get(fileURL)
	if err != nil {
		return err
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return fmt.Errorf("%s returned %s", fileURL, resp.Status)
	}
	out, err := os.OpenFile(path, os.O_CREATE|os.O_TRUNC|os.O_WRONLY, 0644)
	if err != nil {
		return err
	}
	hash := sha256.New()
	written, err := io.Copy(io.MultiWriter(out, hash), resp.Body)
	closeErr := out.Close()
	if err != nil {
		return err
	}
	if closeErr != nil {
		return closeErr
	}
	if written != file.Size {
		return fmt.Errorf("%s: expected %d bytes, got %d", file.Path, file.Size, written)
	}
	sum := hex.EncodeToString(hash.Sum(nil))
	if sum != file.SHA256 {
		return fmt.Errorf("%s: sha256 mismatch: expected %s got %s", file.Path, file.SHA256, sum)
	}
	log.Printf("downloaded %s", file.Path)
	return nil
}
