package main

import (
	"bytes"
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/base64"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"golang.org/x/image/draw"
	"image"
	"image/color"
	"image/png"
	"io"
	"os"
	"path"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

const limit = 512 << 20
const storeVersion = "1.0.0"

var signingPublic, _ = base64.StdEncoding.DecodeString("iOeB2yT1IsTZ9cYEYuNGX+JTia/A9l+EbBGVl+QmeDk=")
var slugPattern = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,62}$`)
var versionPattern = regexp.MustCompile(`^(0|[1-9][0-9]{0,7})(\.(0|[1-9][0-9]{0,7})){2}$`)
var assetPattern = regexp.MustCompile(`^assets/([A-Za-z0-9_-][A-Za-z0-9._ -]*/)*[A-Za-z0-9_-][A-Za-z0-9._ -]*$`)
var invalid = errors.New("invalid NeoGeo package")

type entry struct {
	Path   string
	Size   int64
	SHA256 string
}
type manifest struct {
	Kind, Slug, Title, Version string
	Targets                    []string
	Files                      []entry
}

func newer(a, b string) bool {
	if !versionPattern.MatchString(a) || !versionPattern.MatchString(b) {
		return false
	}
	old := strings.Split(b, ".")
	for i, s := range strings.Split(a, ".") {
		x, _ := strconv.Atoi(s)
		y, _ := strconv.Atoi(old[i])
		if x != y {
			return x > y
		}
	}
	return false
}
func header(r io.Reader, arch string, key ed25519.PublicKey) (m manifest, raw []byte, err error) {
	prefix := make([]byte, 12)
	if _, err = io.ReadFull(r, prefix); err != nil || string(prefix[:8]) != "NGCTI001" {
		return m, nil, invalid
	}
	n := binary.LittleEndian.Uint32(prefix[8:])
	if n == 0 || n > 900000 {
		return m, nil, invalid
	}
	raw = make([]byte, 12+int(n)+64)
	copy(raw, prefix)
	if _, err = io.ReadFull(r, raw[12:]); err != nil || !ed25519.Verify(key, raw[:12+n], raw[12+n:]) {
		return m, nil, errors.New("CTI signature mismatch")
	}
	if err = json.Unmarshal(raw[12:12+n], &m); err != nil || !slugPattern.MatchString(m.Slug) || !versionPattern.MatchString(m.Version) ||
		(m.Kind != "game" && m.Kind != "neogeo") || (m.Kind == "neogeo") != (m.Slug == "neogeo") || m.Title == "" || len(m.Title) > 128 || strings.ContainsAny(m.Title, "\r\n\x00") || len(m.Files) > 4096 {
		return m, nil, invalid
	}
	total := int64(len(raw))
	seen := map[string]bool{}
	for _, e := range m.Files {
		if seen[e.Path] || e.Size < 0 || e.Size > limit-total || len(e.Path) > 240 || len(e.SHA256) != 64 ||
			(e.Path != "cover.png" && e.Path != "bin/arm32" && e.Path != "bin/arm64" && !assetPattern.MatchString(e.Path)) ||
			(e.Path == "cover.png" && e.Size > 4<<20) {
			return m, nil, invalid
		}
		seen[e.Path] = true
		total += e.Size
	}
	if !seen["cover.png"] || !seen["bin/"+arch] || len(m.Targets) == 0 || len(m.Targets) > 2 {
		return m, nil, errors.New("package is unavailable for this device")
	}
	for _, a := range m.Targets {
		if (a != "arm32" && a != "arm64") || !seen["bin/"+a] {
			return m, nil, invalid
		}
		delete(seen, "bin/"+a)
	}
	if seen["bin/arm32"] || seen["bin/arm64"] || (m.Kind == "neogeo" && len(m.Targets) != 2) {
		return m, nil, invalid
	}
	return m, raw, nil
}
func digestOK(r io.Reader, w io.Writer, e entry) error {
	h := sha256.New()
	if _, err := io.CopyN(io.MultiWriter(w, h), r, e.Size); err != nil {
		return err
	}
	if hex.EncodeToString(h.Sum(nil)) != e.SHA256 {
		return fmt.Errorf("checksum mismatch for %s", e.Path)
	}
	return nil
}
func readSmall(p string, max int64) ([]byte, error) {
	st, err := os.Lstat(p)
	if err != nil || !st.Mode().IsRegular() || st.Size() > max {
		return nil, invalid
	}
	return os.ReadFile(p)
}
func current(root, slug, arch string, key ed25519.PublicKey) (manifest, string, error) {
	if !slugPattern.MatchString(slug) || root == "" {
		return manifest{}, "", invalid
	}
	base := filepath.Join(root, slug)
	info, err := os.Lstat(base)
	if err != nil || !info.IsDir() {
		return manifest{}, "", invalid
	}
	text, err := readSmall(filepath.Join(base, "current"), 256)
	fields := strings.Split(string(text), "\n")
	if err != nil || len(fields) != 2 || !versionPattern.MatchString(fields[0]) {
		return manifest{}, "", invalid
	}
	dir := filepath.Join(base, fields[0])
	info, err = os.Lstat(dir)
	if err != nil || !info.IsDir() {
		return manifest{}, "", invalid
	}
	raw, err := readSmall(filepath.Join(dir, "receipt"), 1<<20)
	if err != nil {
		return manifest{}, "", err
	}
	m, _, err := header(bytes.NewReader(raw), arch, key)
	if err != nil || m.Slug != slug || m.Version != fields[0] || m.Title != fields[1] {
		return manifest{}, "", invalid
	}
	return m, dir, nil
}

// The dashboard receives length-prefixed IDs and titles, then 40x40 RGB.
func writeLibrary(out io.Writer, root, arch string, key ed25519.PublicKey) {
	dirs, _ := os.ReadDir(root)
	for _, d := range dirs {
		if !d.IsDir() || d.Name() == "neogeo" {
			continue
		}
		m, dir, err := current(root, d.Name(), arch, key)
		if err != nil {
			continue
		}
		info, err := os.Lstat(filepath.Join(dir, "bin", arch))
		if err != nil || !info.Mode().IsRegular() {
			continue
		}
		tile, err := readSmall(filepath.Join(dir, "tile.rgb"), 4800)
		if err != nil || len(tile) != 4800 {
			continue
		}
		record := []byte{byte(len(m.Slug)), byte(len(m.Title))}
		record = append(record, m.Slug...)
		record = append(record, m.Title...)
		if _, err = out.Write(append(record, tile...)); err != nil {
			return
		}
	}
}

// The dashboard only sees a title, slug and fixed-size RGB thumbnail.
// It passes a slug to this launcher, never an executable from the card.
func executable(root, slug, arch string) (string, error) {
	m, dir, err := current(root, slug, arch, signingPublic)
	if err != nil {
		return "", err
	}
	for _, e := range m.Files {
		if strings.HasPrefix(e.Path, "bin/") && e.Path != "bin/"+arch {
			continue
		}
		p := filepath.Join(dir, e.Path)
		resolved, err := filepath.EvalSymlinks(p)
		if err != nil || resolved != p {
			return "", invalid
		}
		st, err := os.Stat(p)
		if err != nil || !st.Mode().IsRegular() || st.Size() != e.Size {
			return "", invalid
		}
		f, err := os.Open(p)
		if err != nil {
			return "", err
		}
		err = digestOK(f, io.Discard, e)
		f.Close()
		if err != nil {
			return "", err
		}
	}
	return filepath.Join(dir, "bin", arch), nil
}
func thumbnail(dir string) error {
	data, err := readSmall(filepath.Join(dir, "cover.png"), 4<<20)
	if err != nil {
		return err
	}
	cfg, err := png.DecodeConfig(bytes.NewReader(data))
	if err != nil || cfg.Width > 2048 || cfg.Height > 2048 {
		return invalid
	}
	img, err := png.Decode(bytes.NewReader(data))
	if err != nil {
		return err
	}
	out := image.NewRGBA(image.Rect(0, 0, 40, 40))
	draw.Draw(out, out.Bounds(), image.NewUniform(color.RGBA{18, 24, 32, 255}), image.Point{}, draw.Src)
	draw.ApproxBiLinear.Scale(out, out.Bounds(), img, img.Bounds(), draw.Over, nil)
	rgb := make([]byte, 0, 4800)
	for j := 0; j < len(out.Pix); j += 4 {
		rgb = append(rgb, out.Pix[j:j+3]...)
	}
	return os.WriteFile(filepath.Join(dir, "tile.rgb"), rgb, 0600)
}

// Only called with a verified response body. There is no local CTI open action.
func install(root string, r io.Reader, want release, arch string, key ed25519.PublicKey) error {
	if root == "" {
		return errors.New("insert a writable SD card")
	}
	m, raw, err := header(r, arch, key)
	if err != nil {
		return err
	}
	if m.Slug != want.Slug || m.Version != want.Version {
		return errors.New("package does not match this release")
	}
	if m.Kind == "neogeo" && !newer(m.Version, storeVersion) {
		return errors.New("NeoGeo is current")
	}
	base := filepath.Join(root, m.Slug)
	if err = os.Mkdir(base, 0700); err != nil && !os.IsExist(err) {
		return err
	}
	if st, err := os.Lstat(base); err != nil || !st.IsDir() {
		return invalid
	}
	old, _, readErr := current(root, m.Slug, arch, key)
	if readErr == nil && !newer(m.Version, old.Version) {
		return errors.New("already installed or newer")
	}
	if _, err := os.Lstat(filepath.Join(base, "current")); !os.IsNotExist(err) && readErr != nil {
		return errors.New("damaged installation record")
	}
	tmp, err := os.MkdirTemp(base, ".pending-")
	if err != nil {
		return err
	}
	defer os.RemoveAll(tmp)
	for _, e := range m.Files {
		program := path.Dir(e.Path) == "bin"
		if program && e.Path != "bin/"+arch {
			if err = digestOK(r, io.Discard, e); err != nil {
				return err
			}
			continue
		}
		p := filepath.Join(tmp, e.Path)
		if err = os.MkdirAll(filepath.Dir(p), 0700); err != nil {
			return err
		}
		mode := os.FileMode(0600)
		if program {
			mode = 0700
		}
		f, err := os.OpenFile(p, os.O_CREATE|os.O_EXCL|os.O_WRONLY, mode)
		if err != nil {
			return err
		}
		err = digestOK(r, f, e)
		if err == nil {
			err = f.Sync()
		}
		closeErr := f.Close()
		if err != nil {
			return err
		}
		if closeErr != nil {
			return closeErr
		}
		if program {
			f, err := os.Open(p)
			if err != nil {
				return err
			}
			var elf [20]byte
			_, err = io.ReadFull(f, elf[:])
			f.Close()
			class, machine := byte(1), uint16(40)
			if arch == "arm64" {
				class, machine = 2, 183
			}
			if err != nil || string(elf[:4]) != "\x7fELF" || elf[4] != class || elf[5] != 1 || binary.LittleEndian.Uint16(elf[18:]) != machine {
				return invalid
			}
		}
	}
	if n, err := r.Read(make([]byte, 1)); n != 0 || err != io.EOF {
		return invalid
	}
	if err = thumbnail(tmp); err != nil {
		return err
	}
	if err = os.WriteFile(filepath.Join(tmp, "receipt"), raw, 0600); err != nil {
		return err
	}
	next, err := os.CreateTemp(base, ".current-")
	if err != nil {
		return err
	}
	defer os.Remove(next.Name())
	_, err = io.WriteString(next, m.Version+"\n"+m.Title)
	if err == nil {
		err = next.Sync()
	}
	next.Close()
	if err != nil {
		return err
	}
	dest := filepath.Join(base, m.Version)
	if err = os.Rename(tmp, dest); err != nil {
		return err
	}
	if err = os.Rename(next.Name(), filepath.Join(base, "current")); err != nil {
		os.RemoveAll(dest)
		return err
	}
	if old.Version != "" {
		os.RemoveAll(filepath.Join(base, old.Version))
	}
	return nil
}
