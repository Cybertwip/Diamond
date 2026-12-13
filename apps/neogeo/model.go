package main

import (
	"bytes"
	"crypto/rand"
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	_ "golang.org/x/image/webp"
	"image"
	_ "image/jpeg"
	"io"
	"net/http"
	"net/url"
	"os"
	"path/filepath"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"time"
)

const origin = "https://cybertwip.com"
const chunk = 2 << 20

type release struct {
	ID                                                         int
	Slug, Title, Studio, Blurb, Cover, Version, Format, SHA256 string
	Size                                                       int64
	Owned                                                      bool
}
type feed struct {
	Target string
	Linked bool
	Games  []release
	Hub    *release
}
type hit struct {
	rect   image.Rectangle
	action string
}
type appState struct {
	sync.Mutex
	target, root, token, code, status, progress              string
	generation                                               int
	page, selected, offset, focus                            int
	dirty, loading, linked, preview, busy, confirm, showCode bool
	catalog, list                                            []release
	hub                                                      *release
	installed                                                map[string]release
	covers                                                   map[string]image.Image
	hits                                                     []hit
	width, height                                            int
}

var app = appState{dirty: true, focus: -1, covers: map[string]image.Image{}}
var actions = make(chan string, 4)
var targets = []string{"virtua-arm32", "virtua-arm64", "windows", "android"}
var client = &http.Client{Timeout: 30 * time.Second, CheckRedirect: func(r *http.Request, via []*http.Request) error {
	if r.URL.Scheme != "https" || r.URL.Host != "cybertwip.com" || len(via) > 2 {
		return errors.New("unexpected store redirect")
	}
	return nil
}}

func target() string {
	switch runtime.GOOS {
	case "windows", "android":
		return runtime.GOOS
	case "linux":
		if runtime.GOARCH == "arm64" {
			return targets[1]
		}
	}
	return targets[0]
}
func isVirtua() bool { return runtime.GOOS == "linux" }
func start(root string) {
	app.Lock()
	defer app.Unlock()
	app.target = target()
	app.root = root
	app.installed = map[string]release{}
	if runtime.GOOS == "darwin" {
		app.catalog = previewGames()
		app.preview = true
	}
	app.scan()
	app.relist()
	app.refresh()
}
func get(method, p, token string, max int64) ([]byte, error) {
	if !strings.HasPrefix(p, "/") || strings.HasPrefix(p, "//") {
		return nil, errors.New("invalid store path")
	}
	req, err := http.NewRequest(method, origin+p, nil)
	if err != nil {
		return nil, err
	}
	req.Header.Set("User-Agent", "NeoGeo/"+storeVersion)
	if token != "" {
		req.Header.Set("Authorization", "Bearer "+token)
	}
	resp, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer resp.Body.Close()
	if resp.StatusCode != 200 {
		return nil, fmt.Errorf("store returned HTTP %d", resp.StatusCode)
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, max+1))
	if err != nil || int64(len(data)) > max {
		return nil, errors.New("invalid store response")
	}
	return data, nil
}
func decode(data []byte) image.Image {
	cfg, _, err := image.DecodeConfig(bytes.NewReader(data))
	if err != nil || cfg.Width > 4096 || cfg.Height > 4096 {
		return nil
	}
	img, _, _ := image.Decode(bytes.NewReader(data))
	return img
}
func (s *appState) scan() {
	if s.root == "" {
		return
	}
	dirs, _ := os.ReadDir(s.root)
	for _, d := range dirs {
		slug := d.Name()
		if isVirtua() {
			m, dir, err := current(s.root, slug, runtimeArch(), signingPublic)
			if err != nil {
				continue
			}
			s.installed[slug] = release{Slug: slug, Title: m.Title, Version: m.Version, Format: "cti", Owned: true}
			if data, err := readSmall(filepath.Join(dir, "cover.png"), 4<<20); err == nil {
				s.covers[slug] = decode(data)
			}
		} else if strings.HasSuffix(slug, ".json") {
			data, err := readSmall(filepath.Join(s.root, slug), 8192)
			var item release
			if err == nil && json.Unmarshal(data, &item) == nil && slugPattern.MatchString(item.Slug) && validFormat(s.target, item.Format) {
				s.installed[item.Slug] = item
			}
		}
	}
}
func runtimeArch() string {
	if runtime.GOARCH == "arm64" {
		return "arm64"
	}
	return "arm32"
}
func validFormat(t, f string) bool {
	return t == "windows" && (f == "msi" || f == "exe") || t == "android" && f == "apk" || (t == "virtua-arm32" || t == "virtua-arm64") && f == "cti"
}
func (s *appState) refresh() {
	if s.loading {
		return
	}
	s.loading = true
	s.generation++
	gen, t, token := s.generation, s.target, s.token
	s.dirty = true
	go func() {
		data, err := get("GET", "/api/neogeo?target="+t, token, 2<<20)
		var f feed
		s.Lock()
		if gen != s.generation {
			s.Unlock()
			return
		}
		s.loading = false
		s.dirty = true
		if err != nil || json.Unmarshal(data, &f) != nil || f.Target != t {
			if s.preview {
				s.status = "Catalog preview"
			} else {
				s.status = "Store unavailable · Retry with Refresh"
			}
			s.Unlock()
			return
		}
		s.catalog = nil
		s.hub = nil
		s.linked = f.Linked
		s.preview = false
		s.status = ""
		if f.Linked {
			s.showCode = false
			s.code = ""
		}
		for _, g := range f.Games {
			if slugPattern.MatchString(g.Slug) && g.Slug != "neogeo" && g.ID > 0 && validFormat(t, g.Format) && g.Title != "" {
				s.catalog = append(s.catalog, g)
			}
		}
		if f.Hub != nil && isVirtua() && f.Hub.Slug == "neogeo" && f.Hub.Format == "cti" && newer(f.Hub.Version, storeVersion) {
			if old, ok := s.installed["neogeo"]; !ok || newer(f.Hub.Version, old.Version) {
				s.hub = f.Hub
			}
		}
		s.relist()
		games := s.catalog
		s.Unlock()
		for _, g := range games {
			s.Lock()
			skip := s.covers[g.Slug] != nil
			expired := gen != s.generation
			s.Unlock()
			if expired {
				return
			}
			if skip || g.Cover == "" {
				continue
			}
			if raw, err := get("GET", g.Cover, "", 5<<20); err == nil {
				if img := decode(raw); img != nil {
					s.Lock()
					if gen == s.generation {
						s.covers[g.Slug] = img
						s.dirty = true
					}
					s.Unlock()
				}
			}
		}
	}()
}
func (s *appState) update(g release) bool {
	if g.Slug == "neogeo" {
		return true
	}
	old, ok := s.installed[g.Slug]
	if !ok {
		return false
	}
	if g.Format == "cti" {
		return newer(g.Version, old.Version)
	}
	return g.ID > old.ID && g.Version != old.Version
}
func (s *appState) relist() {
	s.list = nil
	if s.page == 2 && s.hub != nil {
		s.list = append(s.list, *s.hub)
	}
	seen := map[string]bool{}
	for _, g := range s.catalog {
		_, local := s.installed[g.Slug]
		seen[g.Slug] = true
		if s.page == 0 || s.page == 1 && (local || g.Owned) || s.page == 2 && s.update(g) {
			s.list = append(s.list, g)
		}
	}
	if s.page == 1 {
		for k, g := range s.installed {
			if k != "neogeo" && !seen[k] {
				s.list = append(s.list, g)
			}
		}
	}
	if s.selected >= len(s.list) {
		s.selected = 0
		s.offset = 0
	}
	s.dirty = true
}
func (s *appState) link() {
	if s.linked {
		token := s.token
		s.token = ""
		s.linked = false
		s.code = ""
		s.loading = false
		for j := range s.catalog {
			s.catalog[j].Owned = false
		}
		s.relist()
		go get("DELETE", "/api/neogeo/link", token, 4096)
		s.refresh()
		return
	}
	s.showCode = true
	s.dirty = true
	s.code = ""
	var rnd [32]byte
	rand.Read(rnd[:])
	s.token = hex.EncodeToString(rnd[:])
	token := s.token
	go func() {
		data, err := get("POST", "/api/neogeo/link", token, 4096)
		var result struct{ Code string }
		s.Lock()
		if token != s.token {
			s.Unlock()
			return
		}
		if err != nil || json.Unmarshal(data, &result) != nil || len(result.Code) != 8 {
			s.status = "Cannot link right now"
			s.showCode = false
			s.dirty = true
			s.Unlock()
			return
		}
		s.code = result.Code
		s.dirty = true
		s.Unlock()
		for i := 0; i < 75; i++ {
			time.Sleep(4 * time.Second)
			s.Lock()
			if s.token != token || s.linked || !s.showCode {
				s.Unlock()
				return
			}
			s.refresh()
			s.Unlock()
		}
		s.Lock()
		defer s.Unlock()
		if s.token == token && !s.linked {
			s.showCode = false
			s.status = "Code expired"
			s.dirty = true
		}
	}()
}
func (s *appState) primary(g release) (string, string) {
	if s.preview || runtime.GOOS == "darwin" {
		return "View on Cybertwip", "web"
	}
	old, local := s.installed[g.Slug]
	if local && !s.update(g) {
		if isVirtua() {
			return "Play", "play"
		}
		if _, err := os.Stat(s.filename(old)); err == nil {
			return "Run installer", "run"
		}
	}
	if !s.linked && g.Slug != "neogeo" {
		return "Link account", "link"
	}
	if !g.Owned || g.Size == 0 {
		if isVirtua() {
			return "View game link", "web"
		}
		return "View on Cybertwip", "web"
	}
	if s.update(g) {
		return "Update", "install"
	}
	return "Install", "install"
}
func (s *appState) filename(g release) string {
	return filepath.Join(s.root, g.Slug+"-"+strconv.Itoa(g.ID)+"."+g.Format)
}
func (s *appState) download(g release) {
	if s.busy || !validFormat(s.target, g.Format) || g.Size <= 0 || g.Size > limit || len(g.SHA256) != 64 || runtime.GOOS == "darwin" {
		return
	}
	if s.root == "" {
		s.status = "Insert an SD card and reopen NeoGeo"
		return
	}
	s.busy = true
	s.progress = "Starting download"
	s.dirty = true
	token, t := s.token, s.target
	go func() {
		err := s.transfer(g, t, token)
		s.Lock()
		defer s.Unlock()
		s.busy = false
		s.progress = ""
		s.dirty = true
		if err != nil {
			s.status = "Install failed · " + err.Error()
			return
		}
		s.installed[g.Slug] = g
		s.status = "Installed · " + g.Title
		if g.Slug == "neogeo" {
			s.hub = nil
			s.status = "Updated · Reopen NeoGeo"
		}
		if !isVirtua() {
			s.status = "Opening system installer"
			actions <- s.filename(g)
		}
		s.selected = 0
		s.offset = 0
		s.relist()
	}()
}
func (s *appState) transfer(g release, t, token string) error {
	f, err := os.CreateTemp(s.root, ".download-")
	if err != nil {
		return err
	}
	defer os.Remove(f.Name())
	defer f.Close()
	h := sha256.New()
	for offset := int64(0); offset < g.Size; {
		p := fmt.Sprintf("/api/neogeo/file?id=%d&target=%s&offset=%d", g.ID, url.QueryEscape(t), offset)
		block, err := get("GET", p, token, chunk)
		if err != nil {
			return err
		}
		if int64(len(block)) != min(g.Size-offset, chunk) {
			return errors.New("incomplete download")
		}
		if _, err = f.Write(block); err != nil {
			return err
		}
		h.Write(block)
		offset += int64(len(block))
		s.Lock()
		s.progress = fmt.Sprintf("Downloading · %d%%", offset*100/g.Size)
		s.dirty = true
		s.Unlock()
	}
	if hex.EncodeToString(h.Sum(nil)) != g.SHA256 {
		return errors.New("download checksum mismatch")
	}
	if _, err = f.Seek(0, 0); err != nil {
		return err
	}
	if isVirtua() {
		s.Lock()
		s.progress = "Verifying package"
		s.dirty = true
		s.Unlock()
		return install(s.root, f, g, runtimeArch(), signingPublic)
	}
	if err = f.Close(); err != nil {
		return err
	}
	if err = os.Rename(f.Name(), s.filename(g)); err != nil {
		return err
	}
	data, _ := json.Marshal(g)
	return os.WriteFile(filepath.Join(s.root, g.Slug+".json"), data, 0600)
}
