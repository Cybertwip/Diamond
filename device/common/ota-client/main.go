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
	"strconv"
	"strings"
	"syscall"
)

const (
	releaseKey  = "88e781db24f522c4d9f5c60462e3465fe25389afc0f65f846c119597e4267839"
	bootVersion = "/etc/diamond-ctw-version"
	appsVersion = "/run/diamond-apps-version"
	appsDevice  = "/run/diamond-apps-device"
	maxJSON     = 2048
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
	Apps *image `json:"apps"`
	Boot *image `json:"boot"`
}

type client struct {
	target
	http     *http.Client
	key      ed25519.PublicKey
	progress io.Writer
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

// Bound all lengths before computing the signed header size on 32-bit systems.
func decodeOffer(data []byte) (offer, error) {
	var o offer
	var fields map[string]json.RawMessage
	if len(data) > maxJSON || json.Unmarshal(data, &fields) != nil || len(fields) != 2 || fields["apps"] == nil || fields["boot"] == nil {
		return o, errors.New("invalid update offer")
	}
	dec := json.NewDecoder(bytes.NewReader(data))
	dec.DisallowUnknownFields()
	if dec.Decode(&o) != nil {
		return o, errors.New("invalid update metadata")
	}
	for kind, img := range map[byte]*image{apps: o.Apps, boot: o.Boot} {
		if img == nil {
			continue
		}
		v, err := decimal(img.Version)
		if err != nil || v == 0 || len(img.SHA256) != 64 || strings.ToLower(img.SHA256) != img.SHA256 {
			return o, errors.New("invalid update version or digest")
		}
		if _, err := hex.DecodeString(img.SHA256); err != nil {
			return o, errors.New("invalid update digest")
		}
		if kind == apps && (img.Bytes < 1024 || img.Bytes > 2<<30) ||
			kind == boot && (img.Bytes < 8 || img.Bytes > 32<<20) {
			return o, errors.New("update image length is outside the supported range")
		}
	}
	return o, nil
}

func (c *client) latest(ctx context.Context, local installed) (offer, error) {
	path := "/updates?board=" + c.board + "&arch=" + c.arch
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
	// These are the usable slots in ctw-boot.h. Pixi reserves 2 MiB for
	// the console, while the J13 uses the stock kernel and a 16 MiB ramdisk.
	bootLimit := map[uint16]int64{1: 30 << 20, 2: 9 << 20, 3: 8962048 + 16<<20}
	if o.Boot != nil && o.Boot.Bytes > bootLimit[c.id] ||
		o.Apps != nil && c.id == 2 && !j36AppsFit(o.Apps.Bytes, appsDevice, "/sys/class/block") {
		return offer{}, errors.New("update exceeds this board's available space")
	}
	return o, nil
}

func (c *client) check(ctx context.Context, local installed) error {
	o, err := c.latest(ctx, local)
	if err != nil {
		return err
	}
	// Authenticate both offers without downloading the boot body or any app parts.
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
	if requested.Apps == nil && requested.Boot == nil {
		return offer{}, errors.New("no updates selected")
	}
	fresh, err := c.latest(ctx, local)
	if err != nil {
		return offer{}, err
	}
	if !same(requested.Apps, fresh.Apps) || !same(requested.Boot, fresh.Boot) {
		return offer{}, errors.New("the update offer changed, check again before downloading")
	}
	return fresh, nil
}

func run(ctx context.Context, args []string) error {
	if !(len(args) == 3 && args[0] == "check" || len(args) == 5 && args[0] == "stage") {
		return errors.New("usage: diamond-ota check BOARD ARCH | diamond-ota stage BOARD ARCH MEDIA OFFER")
	}
	target, err := boardTarget(args[1], args[2])
	if err != nil {
		return err
	}
	av, err := readDecimal(appsVersion)
	if err != nil {
		return fmt.Errorf("installed apps version: %w", err)
	}
	bv, err := readDecimal(bootVersion)
	if err != nil {
		return fmt.Errorf("installed boot version: %w", err)
	}
	local := installed{av, bv}
	transport, err := downloadClient()
	if err != nil {
		return err
	}
	defer transport.CloseIdleConnections()
	key, err := hex.DecodeString(releaseKey)
	if err != nil {
		return err
	}
	c := client{target, transport, key, os.Stdout}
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
