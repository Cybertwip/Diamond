// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// diamond-ota prepares removable media. Only the boot verifier installs it.
package main

import (
	"bytes"
	"context"
	"crypto/ed25519"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"os"
	"os/signal"
	"slices"
	"strconv"
	"strings"
	"syscall"
)

const (
	releaseKey  = "88e781db24f522c4d9f5c60462e3465fe25389afc0f65f846c119597e4267839"
	bootVersion = "/etc/diamond-ctw-version"
	appsVersion = "/run/diamond-apps-version"
	appsDevice  = "/run/diamond-apps-device"
	maxJSON     = 32 << 10
)

type target struct {
	board, arch string
	id          uint16
	bits        byte
}

func boardTarget(board, arch string) (target, error) {
	id := map[string]uint16{"alcatel-pixi7": 1, "j36-ultra": 2, "joinet-j13": 3}[board]
	bits := map[string]byte{"arm": 32, "arm64": 64}[arch]
	if id == 0 || bits == 0 || bits == 64 && id != 1 {
		return target{}, errors.New("unsupported update board or architecture")
	}
	return target{board, arch, id, bits}, nil
}

type image struct {
	Version string `json:"version"`
	Bytes   int64  `json:"bytes"`
	SHA256  string `json:"sha256"`
}

type offer struct {
	Apps       *image      `json:"apps"`
	Boot       *image      `json:"boot"`
	Components []component `json:"components,omitempty"`
}

type client struct {
	target
	http         *http.Client
	key          ed25519.PublicKey
	progress     io.Writer
	local        *localSource
	componentDir string // empty when the running boot verifier only handles whole images
}

type installed struct {
	apps, boot uint64
}

func decimal(s string) (uint64, error) {
	v, err := strconv.ParseUint(s, 10, 64)
	if err != nil || strconv.FormatUint(v, 10) != s {
		return 0, errors.New("invalid update version")
	}
	return v, nil
}

func readDecimal(path string) (uint64, error) {
	b, err := os.ReadFile(path)
	if err != nil {
		return 0, err
	}
	return decimal(strings.TrimSuffix(string(b), "\n"))
}

func validImage(img *image, minBytes, maxBytes int64) bool {
	v, err := decimal(img.Version)
	if err != nil || v == 0 || len(img.SHA256) != 64 || strings.ToLower(img.SHA256) != img.SHA256 {
		return false
	}
	_, err = hex.DecodeString(img.SHA256)
	return err == nil && img.Bytes >= minBytes && img.Bytes <= maxBytes
}

// Bound all lengths before computing the signed header size on 32-bit systems.
func decodeOffer(data []byte) (offer, error) {
	var o offer
	var fields map[string]json.RawMessage
	if len(data) > maxJSON || json.Unmarshal(data, &fields) != nil || fields["apps"] == nil || fields["boot"] == nil ||
		len(fields) != 2 && (len(fields) != 3 || fields["components"] == nil) {
		return o, errors.New("invalid update offer")
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if dec.Decode(&o) != nil || len(o.Components) > maxComponents ||
		fields["components"] != nil && o.Components == nil {
		return o, errors.New("invalid update metadata")
	}
	if o.Apps != nil && !validImage(o.Apps, 1024, 2<<30) ||
		o.Boot != nil && !validImage(o.Boot, 8, 32<<20) {
		return o, errors.New("invalid update image")
	}
	seen := make(map[string]bool)
	for _, part := range o.Components {
		if !validSlug(part.Slug) || seen[part.Slug] || !validImage(&part.image, 17, 2<<30) {
			return o, errors.New("invalid or duplicate component")
		}
		seen[part.Slug] = true
	}
	return o, nil
}

func (c *client) feedRequest(marker, blockRoot string) (string, int64) {
	path := "/updates?board=" + c.board + "&arch=" + c.arch
	limit := int64(2 << 30)
	if c.id == 2 {
		limit = j36AppsCapacity(marker, blockRoot)
	}
	if c.componentDir != "" {
		path += "&components=1"
		if c.id == 2 && limit == j36ExpandedBytes {
			path += "&appsMiB=1712"
		}
	}
	return path, limit
}

func (c *client) latest(ctx context.Context, local installed) (offer, error) {
	path, limit := c.feedRequest(appsDevice, "/sys/class/block")
	response, err := c.get(ctx, path, 0)
	if err != nil {
		return offer{}, err
	}
	defer response.Body.Close()
	data, err := io.ReadAll(io.LimitReader(response.Body, maxJSON+1))
	if err != nil {
		return offer{}, err
	}
	o, err := decodeOffer(data)
	if err != nil {
		return offer{}, err
	}
	if o.Apps != nil {
		if v, _ := decimal(o.Apps.Version); v <= local.apps {
			o.Apps = nil
		}
	}
	if o.Boot != nil {
		if v, _ := decimal(o.Boot.Version); v <= local.boot {
			o.Boot = nil
		}
	}
	if err := c.selectComponents(ctx, &o, local.apps); err != nil {
		return offer{}, err
	}
	if o.Boot != nil && o.Boot.Bytes > c.bootLimit() ||
		o.Apps != nil && o.Apps.Bytes > limit {
		return offer{}, errors.New("update exceeds this board's available space")
	}
	return o, nil
}

func (c *client) check(ctx context.Context, local installed) error {
	o, err := c.latest(ctx, local)
	if err != nil {
		return err
	}
	// Authenticate the selected manifests before offering any downloads.
	for kind, img := range map[byte]*image{apps: o.Apps, boot: o.Boot} {
		if img != nil {
			if _, err := c.readManifest(ctx, kind, img, true); err != nil {
				return err
			}
		}
	}
	return json.NewEncoder(c.progress).Encode(o)
}

func same(a, b *image) bool {
	return a == nil && b == nil || a != nil && b != nil && *a == *b
}

func (c *client) confirm(ctx context.Context, local installed, raw string) (offer, error) {
	requested, err := decodeOffer([]byte(raw))
	if err != nil {
		return offer{}, err
	}
	if requested.Apps == nil && requested.Boot == nil && len(requested.Components) == 0 {
		return offer{}, errors.New("no updates selected")
	}
	fresh, err := c.latest(ctx, local)
	if err != nil {
		return offer{}, err
	}
	if !same(requested.Apps, fresh.Apps) || !same(requested.Boot, fresh.Boot) ||
		!slices.Equal(requested.Components, fresh.Components) {
		return offer{}, errors.New("the update offer changed, check again before downloading")
	}
	return fresh, nil
}

func run(ctx context.Context, args []string) error {
	if len(args) == 1 && args[0] == "deploy-data" {
		return deployData(ctx, os.Stdout)
	}
	argc := map[string]int{"check": 3, "inventory": 3, "serve": 3, "receive": 3, "cleanup": 4, "stage": 5, "import": 5}
	if len(args) == 0 || len(args) != argc[args[0]] {
		return errors.New("usage: diamond-ota check|inventory|serve|receive BOARD ARCH | diamond-ota cleanup BOARD ARCH MEDIA | diamond-ota stage BOARD ARCH MEDIA OFFER | diamond-ota import BOARD ARCH MEDIA SOURCE")
	}
	target, err := boardTarget(args[1], args[2])
	if err != nil {
		return err
	}
	av, err := readDecimal(appsVersion)
	if err != nil {
		return fmt.Errorf("installed apps version: %w", err)
	}
	key, err := hex.DecodeString(releaseKey)
	if err != nil {
		return err
	}
	c := client{target: target, key: key, progress: os.Stdout}
	if flag, err := os.Lstat("/etc/diamond-ctw-components"); av > 0 && err == nil && flag.Mode().IsRegular() {
		c.componentDir = "/run/diamond-apps/.diamond-ctw"
		if target.board == "joinet-j13" {
			c.componentDir = "/mnt/apps/.diamond-ctw"
		}
	}
	bv, err := readDecimal(bootVersion)
	if err != nil {
		return fmt.Errorf("installed boot version: %w", err)
	}
	local := installed{av, bv}
	if args[0] == "inventory" {
		state, err := c.installedComponents(av)
		if err != nil {
			return err
		}
		return json.NewEncoder(c.progress).Encode(localInventory{state, local.boot})
	}
	switch args[0] {
	case "cleanup":
		media, err := openMedia(args[3])
		if err != nil {
			return err
		}
		defer media.Close()
		return c.cleanupInstalled(ctx, media, local)
	case "serve", "receive":
		c.progress = io.Discard
		return localUpdate(ctx, args[0], &c, local)
	case "import":
		media, err := openMedia(args[3])
		if err != nil {
			return err
		}
		defer media.Close()
		return c.importComponents(ctx, media, args[4], local)
	}
	transport, err := downloadClient()
	if err != nil {
		return err
	}
	defer transport.CloseIdleConnections()
	c.http = transport
	if args[0] == "check" {
		return c.check(ctx, local)
	}
	media, err := openMedia(args[3])
	if err != nil {
		return err
	}
	defer media.Close()
	o, err := c.confirm(ctx, local, args[4])
	if err != nil {
		return err
	}
	current := openInstalled()
	if current != nil {
		defer current.Close()
	}
	return c.stage(ctx, media, o, current, local)
}

func main() {
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	if err := run(ctx, os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, "diamond-ota:", err)
		os.Exit(1)
	}
}
