// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/hex"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"syscall"
)

type installedComponent struct {
	Version uint64 `json:"version,string"`
	Content string `json:"content"`
}

type componentInventory struct {
	Board      string                        `json:"board"`
	Arch       string                        `json:"arch"`
	Base       uint64                        `json:"base,string"`
	High       uint64                        `json:"high,string"`
	Components map[string]installedComponent `json:"components"`
	// Keep raw bundle floors separate. A legacy usr-lib update does not
	// imply that usr-bin, or any other legacy sibling, was updated too.
	bundleVersions map[string]uint64
}

// The signature protects the version too, but a release timestamp is not
// part of the file stream. Only call this on an authenticated DMCMP001 index.
func (m *manifest) componentContent() string {
	digest := sha256.Sum256(m.signed[24 : len(m.signed)-ed25519.SignatureSize])
	return hex.EncodeToString(digest[:])
}

func componentMetadata(path string, limit int64) (string, error) {
	f, err := os.OpenFile(path, os.O_RDONLY|syscall.O_NOFOLLOW|syscall.O_NONBLOCK, 0)
	if os.IsNotExist(err) {
		return "", nil // Existing full images and older installers have no content IDs.
	}
	if err != nil {
		return "", err
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil || !st.Mode().IsRegular() || st.Size() <= 0 || st.Size() > limit {
		return "", errors.New("invalid installed component metadata")
	}
	b, err := io.ReadAll(io.LimitReader(f, limit+1))
	if err != nil || int64(len(b)) != st.Size() || b[len(b)-1] != '\n' {
		return "", errors.New("invalid installed component metadata")
	}
	return string(b[:len(b)-1]), nil
}

func splitContent(line string) (string, string, error) {
	name, digest, ok := strings.Cut(line, " ")
	if !ok || len(digest) != sha256.Size*2 || strings.ToLower(digest) != digest {
		return "", "", errors.New("invalid installed component content ID")
	}
	if _, err := hex.DecodeString(digest); err != nil {
		return "", "", errors.New("invalid installed component content ID")
	}
	return name, digest, nil
}

// The factory inventory lives outside the component-owned paths. An override
// supersedes the factory ID even when an older boot verifier recorded only a
// version number. Never infer that an untracked update kept the original files.
func (c *client) installedComponents(high uint64) (*componentInventory, error) {
	base, err := c.componentFloor("", high)
	if err != nil {
		return nil, err
	}
	state := &componentInventory{
		Board: c.board, Arch: c.arch, Base: base, High: high,
		Components: make(map[string]installedComponent), bundleVersions: make(map[string]uint64),
	}
	for slug := range dependencies {
		state.Components[slug] = installedComponent{Version: base}
	}
	for _, slug := range runtimes {
		state.Components[slug] = installedComponent{Version: base}
	}
	etc := filepath.Join(filepath.Dir(c.componentDir), "etc")
	if info, err := os.Lstat(etc); !os.IsNotExist(err) && (err != nil || !info.IsDir()) {
		return nil, errors.New("invalid installed apps inventory directory")
	}
	text, err := componentMetadata(filepath.Join(etc, "diamond-component-content"), maxComponents*129)
	if err != nil {
		return nil, err
	}
	if text != "" {
		prev := ""
		for _, line := range strings.Split(text, "\n") {
			slug, digest, err := splitContent(line)
			if err != nil || !validSlug(slug) || slug <= prev {
				return nil, errors.New("invalid factory component inventory")
			}
			state.Components[slug] = installedComponent{base, digest}
			prev = slug
		}
	}

	dir, err := openDir(c.componentDir)
	if os.IsNotExist(err) {
		return state, nil
	}
	if err != nil {
		return nil, err
	}
	defer dir.Close()
	entries, err := dir.ReadDir(2*maxComponents + 4)
	if err != nil && err != io.EOF || len(entries) >= 2*maxComponents+4 {
		return nil, errors.New("invalid installed component state")
	}
	for _, entry := range entries {
		slug := entry.Name()
		if !validSlug(slug) {
			continue // base, .stage, and the .content sidecars
		}
		floor, err := c.componentFloor(slug, high)
		if err != nil {
			return nil, err
		}
		part := installedComponent{Version: floor}
		line, err := componentMetadata(filepath.Join(anchor(dir), slug+".content"), 86)
		if err != nil {
			return nil, err
		}
		if line != "" {
			raw, digest, err := splitContent(line)
			v, badVersion := decimal(raw)
			if err != nil || badVersion != nil || v == 0 {
				return nil, fmt.Errorf("invalid installed content marker for %s", slug)
			}
			// A crash between marker renames, or installation by an older
			// verifier, can leave a stale sidecar. Treat the ID as unknown.
			if v == floor {
				part.Content = digest
			}
		}
		state.Components[slug] = part
	}
	if len(state.Components) > maxComponents {
		return nil, errors.New("too many installed components")
	}
	for _, group := range runtimes {
		state.bundleVersions[group] = state.Components[group].Version
	}
	for slug, part := range state.Components {
		if slug == "android-runtime" && part.Content != "" {
			continue
		}
		for _, group := range legacyRuntimes(slug) {
			if part.Version > state.Components[group].Version {
				state.Components[group] = installedComponent{Version: part.Version}
			}
		}
	}
	return state, nil
}
