// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"crypto/ed25519"
	"crypto/sha256"
	"encoding/binary"
	"encoding/hex"
	"encoding/json"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
)

// DMAPP003 images are independent of the board release. Only the host tools
// supply the programmer and the destination. Nothing in the apps archive can
// redirect the write to another partition or select a different loader.
func prepareSharedApps(root string, o boardOptions, board *boardFlashPlan) (*boardFlashPlan, error) {
	dir := o.packageDir
	if dir == "" {
		dir = filepath.Join(root, "build/package/arm")
	} else if board == nil && regularBoardMarker(filepath.Join(dir, "release.json")) {
		// An explicitly selected board package retains its boot pins.
		return nil, nil
	}
	path := o.imagePath
	if path == "" {
		path = filepath.Join(dir, sharedAppsName)
	}
	path, err := filepath.Abs(path)
	if err != nil {
		return nil, err
	}
	dir = filepath.Dir(path)
	// Pre-split and untagged releases use the existing board verifier.
	if !hasAppsMetadata(path) && o.packageDir == "" && regularBoardMarker(filepath.Join(root, "build/package/arm", o.board, "release.json")) {
		return nil, nil
	}
	info, err := os.Lstat(path)
	if err != nil {
		return nil, fmt.Errorf("shared ARM32 apps unavailable, run make apps: %w", err)
	}
	if !info.Mode().IsRegular() || info.Size() <= 0 || info.Size()%(1<<20) != 0 {
		return nil, errors.New("expected a regular, whole-MiB shared apps image")
	}
	p := &boardFlashPlan{root: root, directory: dir, options: o, image: path, imageInfo: info,
		files: map[string]string{}, bytes: uint64(info.Size())}
	p.release = boardRelease{Board: o.board, Role: "shared-apps", KernelArch: "arm", Architecture: 32}
	p.selected = boardImageRecord{Filename: sharedAppsName, SizeBytes: p.bytes, SectorSize: 512}
	var loader string
	switch o.board {
	case "alcatel-pixi7":
		base := boardSupportDir(root, "alcatel-9006w", "device.json")
		if err := p.pixiAppsLayout(filepath.Join(base, "device.json")); err != nil {
			return nil, err
		}
		p.release.Loader.Filename = "prog_firehose.mbn"
		p.release.Loader.SHA256 = alcatelProgrammerSHA256
		p.release.Loader.Kind = "firehose"
		p.release.Loader.ReadMode = "direct"
		loader = filepath.Join(base, "firehose", p.release.Loader.Filename)
	case "j36-ultra":
		p.selected.StartSector = j36AppsStart / 512
		p.selected.Partition, p.selected.PartitionSectors = "ANDROID", j36AppsSize/512
		if p.bytes > j36AppsSize {
			p.selected.Partition, p.selected.PartitionSectors = "DIAMOND_APPS", j36DiamondAppsSize/512
		}
		if board != nil {
			// Full installs use one loader pinned by the board release.
			p.release.Loader, loader = board.release.Loader, board.payload
		} else {
			p.release.Loader.Filename, p.release.Loader.Kind = "MVIIFlash.bin", "mvii-feed"
			loader = filepath.Join(boardSupportDir(root, o.board, p.release.Loader.Filename), p.release.Loader.Filename)
			if p.release.Loader.SHA256, err = readSidecar(loader); err != nil {
				return nil, fmt.Errorf("J36 loader unavailable, run make tools: %w", err)
			}
		}
	default:
		return nil, errors.New("unsupported shared apps board")
	}
	p.capacity = p.selected.PartitionSectors * 512
	if p.bytes > p.capacity {
		return nil, fmt.Errorf("apps image is %d MiB, exceeding the %d MiB %s limit", p.bytes>>20, p.capacity>>20, p.selected.Partition)
	}
	if p.imageHash, err = sharedAppsDigest(path, p.bytes); err != nil {
		return nil, err
	}
	p.files[path] = p.imageHash
	p.selected.SHA256 = p.imageHash
	p.release.Images = map[string]boardImageRecord{"apps": p.selected}
	if o.board == "alcatel-pixi7" {
		if err := validateBoardDeviceModel(p.release); err != nil {
			return nil, err
		}
	}
	if err := p.validateApps(nil); err != nil {
		return nil, err
	}
	digest, _, err := hashBoardFile(loader, 16<<20)
	if err != nil {
		return nil, fmt.Errorf("missing apps programmer, run make tools: %w", err)
	}
	if digest != p.release.Loader.SHA256 {
		return nil, errors.New("apps programmer checksum mismatch")
	}
	p.files[loader] = digest
	return p.finishPlan(loader)
}

func boardSupportDir(root, board, marker string) string {
	if exe, err := os.Executable(); err == nil {
		dir := filepath.Join(boardSupportRoot(exe), board)
		if regularBoardMarker(filepath.Join(dir, marker)) {
			return dir
		}
	}
	dir := filepath.Join(root, "device", board)
	if regularBoardMarker(filepath.Join(dir, marker)) {
		return dir
	}
	return filepath.Join(root, "build/package/tools/support/device", board)
}

func (p *boardFlashPlan) pixiAppsLayout(path string) error {
	data, _, err := readBoardFile(path, boardMetadataLimit)
	if err != nil {
		return fmt.Errorf("Pixi model unavailable, run make tools: %w", err)
	}
	var model struct {
		ID       string             `json:"id"`
		Identity boardModelIdentity `json:"identity"`
		Storage  json.RawMessage    `json:"storage"`
	}
	if err := json.Unmarshal(data, &model); err != nil {
		return err
	}
	l := &p.release.Layout
	if err := json.Unmarshal(model.Storage, l); err != nil {
		return err
	}
	l.Schema, l.Validation = "diamond.device-layout.v1", "model-gpt-crc"
	l.ModelID, l.Identity = model.ID, model.Identity
	l.Primary = boardGPTRecord{NumSectors: 11}
	l.Backup = boardGPTRecord{StartSector: 15269855, NumSectors: 33}
	sum := sha256.Sum256(data)
	l.ProfileSHA = hex.EncodeToString(sum[:])
	p.files[path] = l.ProfileSHA
	for _, part := range l.Partitions {
		if part.Name == "system" {
			p.selected.Partition, p.selected.StartSector, p.selected.PartitionSectors = part.Name, part.Start, part.Count
			return nil
		}
	}
	return errors.New("Pixi profile has no system partition")
}

func hasAppsMetadata(path string) bool {
	for _, file := range []string{path + ".sha256", filepath.Join(filepath.Dir(path), "SHA256SUMS")} {
		if _, err := os.Lstat(file); !os.IsNotExist(err) {
			return true
		}
	}
	index, err := sharedAppsIndexPath(filepath.Dir(path))
	return index != "" || err != nil
}

// A malformed or linked full index must not select an older release.
func sharedAppsIndexPath(dir string) (string, error) {
	update := filepath.Join(dir, "update")
	full := filepath.Join(update, "full")
	for _, base := range []string{update, full} {
		info, err := os.Lstat(base)
		if os.IsNotExist(err) {
			break
		}
		if err != nil {
			return "", err
		}
		if !info.IsDir() {
			return "", fmt.Errorf("expected a real update directory: %s", base)
		}
	}
	for _, base := range []string{full, update} {
		path := filepath.Join(base, "apps.ctw")
		info, err := os.Lstat(path)
		if os.IsNotExist(err) {
			continue
		}
		if err != nil {
			return "", err
		}
		if !info.Mode().IsRegular() {
			return "", fmt.Errorf("expected a regular apps.ctw index: %s", path)
		}
		return path, nil
	}
	return "", nil
}

func readSidecar(path string) (string, error) {
	data, _, err := readBoardFile(path+".sha256", 4096)
	if err != nil {
		return "", err
	}
	sum, name, ok := strings.Cut(strings.TrimSuffix(string(data), "\n"), "  ")
	if !ok || name != filepath.Base(path) || !validBoardSHA(sum) {
		return "", fmt.Errorf("invalid SHA-256 file for %s", path)
	}
	return sum, nil
}

func sharedAppsDigest(path string, size uint64) (string, error) {
	image, err := os.Open(path)
	if err != nil {
		return "", err
	}
	defer image.Close()
	version, err := readSharedAppsVersion(image)
	if err != nil {
		return "", err
	}
	dir := filepath.Dir(path)
	if _, err := os.Lstat(path + ".sha256"); !os.IsNotExist(err) {
		return readSidecar(path)
	}
	if filepath.Base(path) == sharedAppsName {
		index, err := sharedAppsIndexPath(dir)
		if err != nil {
			return "", err
		}
		if index != "" {
			data, _, err := readBoardFile(index, boardMetadataLimit)
			if err != nil {
				return "", err
			}
			// This is the same public release key as device/common/ota-client.
			key, _ := hex.DecodeString("88e781db24f522c4d9f5c60462e3465fe25389afc0f65f846c119597e4267839")
			return verifyAppsIndex(data, size, version, key)
		}
	}
	inventory, err := readBoardInventory(dir)
	if err != nil || inventory[filepath.Base(path)] == "" {
		return "", fmt.Errorf("missing or invalid apps checksum for %s, run make apps", path)
	}
	return inventory[filepath.Base(path)], nil
}

func verifyAppsIndex(index []byte, size, version uint64, key ed25519.PublicKey) (string, error) {
	const block = 4 << 20
	end := 64 + int((size+block-1)/block)*sha256.Size
	le := binary.LittleEndian
	if len(index) != end+ed25519.SignatureSize || !ed25519.Verify(key, index[:end], index[end:]) {
		return "", errors.New("invalid signed apps.ctw index")
	}
	if string(index[:8]) != "DMCTW003" || index[8] != 1 || index[9] != 32 || le.Uint16(index[10:]) != 0 ||
		le.Uint64(index[12:]) != version || le.Uint64(index[20:]) != size || le.Uint32(index[28:]) != block {
		return "", errors.New("apps.ctw does not describe this ARM32 apps image")
	}
	return hex.EncodeToString(index[32:64]), nil
}
