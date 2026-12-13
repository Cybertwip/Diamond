// SPDX-License-Identifier: BSD-3-Clause
// Copyright (c) 2016-2017, Linaro Ltd.
// Copyright (c) Qualcomm Technologies, Inc. and/or its subsidiaries.
// Copyright (c) 2026, Cybertwip contributors.

package qdl

import (
	"crypto/sha256"
	"encoding/hex"
	"encoding/json"
	"encoding/xml"
	"errors"
	"fmt"
	"io"
	"math"
	"os"
	"path/filepath"
	"regexp"
	"strconv"
	"strings"
)

// Operation is one validated on-device action. Sparse files are expanded into
// RAW/FILL operations and DONT_CARE holes are omitted, leaving them untouched.
type Operation struct {
	Kind              string  `json:"kind"`
	Label             string  `json:"label,omitempty"`
	Filename          string  `json:"filename,omitempty"`
	SectorSize        uint64  `json:"sector_size"`
	PhysicalPartition uint32  `json:"physical_partition"`
	StartSector       string  `json:"start_sector"`
	NumSectors        uint64  `json:"num_sectors,omitempty"`
	FileOffset        uint64  `json:"file_offset,omitempty"`
	DataBytes         uint64  `json:"data_bytes,omitempty"`
	FillValue         *uint32 `json:"fill_value,omitempty"`
	ByteOffset        uint64  `json:"byte_offset,omitempty"`
	SizeInBytes       uint64  `json:"size_in_bytes,omitempty"`
	Value             string  `json:"value,omitempty"`
}

// Plan is a local-only, preflighted flash plan. TotalBytes includes final-sector
// padding, but not preserved sparse holes. Execute refuses a plan whose public
// operations or local source files changed after LoadPlan.
type Plan struct {
	Operations []Operation `json:"operations"`
	TotalBytes uint64      `json:"total_bytes"`
	Skipped    []string    `json:"skipped,omitempty"`
	files      map[string]os.FileInfo
	seal       string
}

type xmlElement struct {
	XMLName  xml.Name
	Attrs    []xml.Attr   `xml:",any,attr"`
	Children []xmlElement `xml:",any"`
}

var sectorExpression = regexp.MustCompile(`^(?:[0-9]+\.?|0[xX][0-9a-fA-F]+|NUM_DISK_SECTORS(?:[+-][0-9]+\.?)?)$`)

func cleanExpression(s string, allowCRC bool) (string, error) {
	s = strings.ReplaceAll(strings.TrimSpace(s), " ", "")
	if len(s) == 0 || len(s) > 256 {
		return "", errors.New("missing or oversized sector/value expression")
	}
	if sectorExpression.MatchString(s) {
		part := strings.TrimPrefix(s, "NUM_DISK_SECTORS")
		part = strings.TrimLeft(part, "+-")
		if part != "" {
			if _, err := unsigned(strings.TrimSuffix(part, "."), "numeric expression", true); err != nil {
				return "", err
			}
		}
		return s, nil
	}
	if allowCRC && strings.HasPrefix(s, "CRC32(") && strings.HasSuffix(s, ")") {
		args := strings.Split(s[6:len(s)-1], ",")
		if len(args) == 2 {
			if _, err := cleanExpression(args[0], false); err != nil {
				return "", err
			}
			if _, err := cleanExpression(args[1], false); err != nil {
				return "", err
			}
			return s, nil
		}
	}
	return "", fmt.Errorf("unsupported target expression %q", s)
}

func unsigned(s, name string, required bool) (uint64, error) {
	s = strings.TrimSpace(s)
	if s == "" {
		if required {
			return 0, fmt.Errorf("missing %s", name)
		}
		return 0, nil
	}
	base := 10
	if strings.HasPrefix(s, "0x") || strings.HasPrefix(s, "0X") {
		base = 16
		s = s[2:]
	}
	v, err := strconv.ParseUint(s, base, 64)
	if err != nil {
		return 0, fmt.Errorf("invalid %s %q", name, s)
	}
	return v, nil
}

func numericSector(s string) (uint64, bool) {
	if strings.Contains(s, "NUM_DISK_SECTORS") {
		return 0, false
	}
	n, err := unsigned(strings.TrimSuffix(s, "."), "start_sector", true)
	return n, err == nil
}

func attrsOf(e xmlElement) (map[string]string, error) {
	a := make(map[string]string)
	for _, attr := range e.Attrs {
		if attr.Name.Space != "" {
			return nil, errors.New("XML namespaces are unsupported in flash descriptors")
		}
		if _, ok := a[attr.Name.Local]; ok {
			return nil, fmt.Errorf("duplicate XML attribute %s", attr.Name.Local)
		}
		a[attr.Name.Local] = attr.Value
	}
	if len(e.Children) != 0 {
		return nil, fmt.Errorf("nested elements in %s are unsupported", e.XMLName.Local)
	}
	return a, nil
}

func parseBase(a map[string]string, kind string) (Operation, error) {
	op := Operation{Kind: kind, Label: a["label"]}
	var err error
	op.SectorSize, err = unsigned(a["SECTOR_SIZE_IN_BYTES"], "SECTOR_SIZE_IN_BYTES", true)
	if err != nil {
		return op, err
	}
	if op.SectorSize != 512 && op.SectorSize != 4096 {
		return op, fmt.Errorf("unsupported sector size %d (expected 512 or 4096)", op.SectorSize)
	}
	p, err := unsigned(a["physical_partition_number"], "physical_partition_number", true)
	if err != nil {
		return op, err
	}
	if p > 255 {
		return op, errors.New("physical partition number exceeds 255")
	}
	op.PhysicalPartition = uint32(p)
	op.StartSector, err = cleanExpression(a["start_sector"], false)
	if err != nil {
		return op, err
	}
	if a["PAGES_PER_BLOCK"] != "" || a["last_sector"] != "" {
		return op, errors.New("NAND/OOB programming is not supported by this Go port")
	}
	return op, nil
}

func checkedBytes(sectors, sectorSize uint64) (uint64, error) {
	if sectors == 0 || sectorSize == 0 || sectors > math.MaxInt64/sectorSize {
		return 0, errors.New("zero or overflowing sector range")
	}
	return sectors * sectorSize, nil
}

func resolveImage(filename, xmlPath string, searchPaths []string) (string, os.FileInfo, error) {
	filename = strings.ReplaceAll(filename, "\\", string(filepath.Separator))
	if filename == "" {
		return "", nil, errors.New("empty image filename")
	}
	candidates := []string{}
	if filepath.IsAbs(filename) {
		candidates = append(candidates, filename)
	} else {
		// Prefer the descriptor's package over an unrelated current directory.
		candidates = append(candidates, filepath.Join(filepath.Dir(xmlPath), filename))
		for _, dir := range searchPaths {
			candidates = append(candidates, filepath.Join(dir, filename))
		}
	}
	for _, candidate := range candidates {
		path, err := filepath.Abs(candidate)
		if err != nil {
			continue
		}
		f, err := os.Open(path)
		if err != nil {
			continue
		}
		st, err := f.Stat()
		f.Close()
		if err != nil {
			continue
		}
		if !st.Mode().IsRegular() || st.Size() <= 0 {
			return "", nil, fmt.Errorf("image %s must be a nonempty regular file", path)
		}
		return path, st, nil
	}
	return "", nil, fmt.Errorf("image %q referenced by %s is missing or unreadable", filename, xmlPath)
}

// LoadPlan loads rawprogram*.xml and patch*.xml in the supplied order. All files,
// image ranges and sparse chunks are validated without opening a USB device.
// Empty-filename layout entries and non-DISK patch entries follow upstream qdl
// semantics and are reported under Skipped. Unknown executable tags fail closed.
func LoadPlan(xmlPaths []string, searchPaths []string) (*Plan, error) {
	if len(xmlPaths) == 0 {
		return nil, errors.New("at least one rawprogram/patch XML file is required")
	}
	p := &Plan{files: make(map[string]os.FileInfo)}
	for _, path := range xmlPaths {
		if err := p.loadXML(path, searchPaths); err != nil {
			return nil, err
		}
	}
	if len(p.Operations) == 0 {
		return nil, errors.New("flash plan contains no executable operations")
	}
	for _, op := range p.Operations {
		if err := validateOperation(op); err != nil {
			return nil, err
		}
		if op.Kind == "program" {
			n, _ := checkedBytes(op.NumSectors, op.SectorSize)
			if n > math.MaxUint64-p.TotalBytes {
				return nil, errors.New("total program size overflow")
			}
			p.TotalBytes += n
		}
	}
	p.seal = p.fingerprint()
	return p, nil
}

func (p *Plan) loadXML(path string, searchPaths []string) error {
	f, err := os.Open(path)
	if err != nil {
		return fmt.Errorf("descriptor: %w", err)
	}
	defer f.Close()
	st, err := f.Stat()
	if err != nil {
		return err
	}
	if !st.Mode().IsRegular() || st.Size() > 16*1024*1024 {
		return fmt.Errorf("XML descriptor %s is not a regular file of at most 16 MiB", path)
	}
	dec := xml.NewDecoder(io.LimitReader(f, 16*1024*1024+1))
	var root xmlElement
	if err := dec.Decode(&root); err != nil {
		return fmt.Errorf("%s: %w", path, err)
	}
	if root.XMLName.Space != "" || (root.XMLName.Local != "data" && root.XMLName.Local != "patches") {
		return fmt.Errorf("%s: expected <data> or <patches> root", path)
	}
	for {
		t, err := dec.Token()
		if err == io.EOF {
			break
		}
		if err != nil {
			return fmt.Errorf("%s: %w", path, err)
		}
		if data, ok := t.(xml.CharData); ok && strings.TrimSpace(string(data)) == "" {
			continue
		}
		if _, ok := t.(xml.Comment); ok {
			continue
		}
		return fmt.Errorf("%s: content after XML root", path)
	}
	if len(root.Children) > 100000 {
		return errors.New("too many flash operations")
	}
	for i, e := range root.Children {
		if err := p.loadElement(e, path, searchPaths); err != nil {
			return fmt.Errorf("%s element %d <%s>: %w", path, i+1, e.XMLName.Local, err)
		}
	}
	return nil
}

func (p *Plan) loadElement(e xmlElement, path string, searchPaths []string) error {
	if e.XMLName.Space != "" {
		return errors.New("XML namespaces are unsupported")
	}
	if e.XMLName.Local != "program" && e.XMLName.Local != "patch" && e.XMLName.Local != "erase" {
		return fmt.Errorf("unsupported flash operation %q", e.XMLName.Local)
	}
	a, err := attrsOf(e)
	if err != nil {
		return err
	}
	if e.XMLName.Local == "program" || e.XMLName.Local == "patch" {
		if _, present := a["filename"]; !present {
			return errors.New("missing filename attribute")
		}
	}
	if e.XMLName.Local == "program" && strings.TrimSpace(a["filename"]) == "" {
		p.Skipped = append(p.Skipped, fmt.Sprintf("%s: layout entry %q has no image", path, a["label"]))
		return nil
	}
	if e.XMLName.Local == "patch" && a["filename"] != "DISK" {
		p.Skipped = append(p.Skipped, fmt.Sprintf("%s: host-file patch %q is not sent to the device (upstream qdl semantics)", path, a["filename"]))
		return nil
	}
	op, err := parseBase(a, e.XMLName.Local)
	if err != nil {
		return err
	}
	switch op.Kind {
	case "patch":
		op.Filename = "DISK"
		op.ByteOffset, err = unsigned(a["byte_offset"], "byte_offset", true)
		if err != nil {
			return err
		}
		op.SizeInBytes, err = unsigned(a["size_in_bytes"], "size_in_bytes", true)
		if err != nil {
			return err
		}
		op.Value, err = cleanExpression(a["value"], true)
		if err != nil {
			return err
		}
	case "erase":
		op.NumSectors, err = unsigned(a["num_partition_sectors"], "num_partition_sectors", true)
		if err != nil {
			return err
		}
	case "program":
		op.NumSectors, err = unsigned(a["num_partition_sectors"], "num_partition_sectors", true)
		if err != nil {
			return err
		}
		offset, err := unsigned(a["file_sector_offset"], "file_sector_offset", false)
		if err != nil {
			return err
		}
		if offset > math.MaxInt64/op.SectorSize {
			return errors.New("file sector offset overflow")
		}
		op.FileOffset = offset * op.SectorSize
		image, st, err := resolveImage(a["filename"], path, searchPaths)
		if err != nil {
			return err
		}
		op.Filename = image
		p.files[image] = st
		if op.Label == "" {
			op.Label = a["filename"]
		}
		sparse := strings.ToLower(strings.TrimSpace(a["sparse"]))
		if sparse != "" && sparse != "true" && sparse != "false" && sparse != "0" && sparse != "1" {
			return fmt.Errorf("invalid sparse boolean %q", a["sparse"])
		}
		isSparse, err := imageIsSparse(image)
		if err != nil {
			return err
		}
		if sparse == "true" || sparse == "1" || isSparse {
			if !isSparse {
				return errors.New("image declared sparse has no Android sparse header")
			}
			if op.FileOffset != 0 {
				return errors.New("file_sector_offset on sparse images is unsupported")
			}
			ops, err := expandSparse(op)
			if err != nil {
				return err
			}
			p.Operations = append(p.Operations, ops...)
			return nil
		}
		if op.FileOffset >= uint64(st.Size()) {
			return errors.New("file_sector_offset lies at or beyond end of image")
		}
		op.DataBytes = uint64(st.Size()) - op.FileOffset
		sectors := (op.DataBytes + op.SectorSize - 1) / op.SectorSize
		if op.NumSectors != 0 && sectors > op.NumSectors {
			return fmt.Errorf("image needs %d sectors but XML allows %d; refusing truncation", sectors, op.NumSectors)
		}
		op.NumSectors = sectors
	}
	if err := validateOperation(op); err != nil {
		return err
	}
	p.Operations = append(p.Operations, op)
	return nil
}

func validateOperation(op Operation) error {
	if op.SectorSize != 512 && op.SectorSize != 4096 {
		return errors.New("invalid operation sector size")
	}
	if _, err := cleanExpression(op.StartSector, false); err != nil {
		return err
	}
	if op.PhysicalPartition > 255 {
		return errors.New("invalid physical partition number")
	}
	switch op.Kind {
	case "program", "erase":
		n, err := checkedBytes(op.NumSectors, op.SectorSize)
		if err != nil {
			return err
		}
		if start, ok := numericSector(op.StartSector); ok && op.NumSectors > math.MaxUint64-start {
			return errors.New("target sector range overflow")
		}
		if op.Kind == "program" {
			if op.Filename == "" {
				return errors.New("program operation has no image")
			}
			if op.FillValue == nil && (op.DataBytes == 0 || op.DataBytes > n || n-op.DataBytes >= op.SectorSize) {
				return errors.New("invalid program data length or excessive zero padding")
			}
			if op.FileOffset > math.MaxInt64 || op.DataBytes > math.MaxInt64-op.FileOffset {
				return errors.New("program source range overflow")
			}
		}
	case "patch":
		if op.Filename != "DISK" {
			return errors.New("only DISK patches are executable")
		}
		if op.SizeInBytes != 1 && op.SizeInBytes != 2 && op.SizeInBytes != 4 && op.SizeInBytes != 8 {
			return errors.New("patch size must be 1, 2, 4, or 8 bytes")
		}
		if op.ByteOffset >= op.SectorSize || op.SizeInBytes > op.SectorSize-op.ByteOffset {
			return errors.New("patch crosses a sector boundary")
		}
		if _, err := cleanExpression(op.Value, true); err != nil {
			return err
		}
		if value, ok := numericSector(op.Value); ok && op.SizeInBytes < 8 && value >= uint64(1)<<(8*op.SizeInBytes) {
			return errors.New("patch value exceeds its size_in_bytes")
		}
	default:
		return fmt.Errorf("unsupported operation %s", op.Kind)
	}
	return nil
}

func (p *Plan) fingerprint() string {
	b, _ := json.Marshal(struct {
		Operations []Operation
		TotalBytes uint64
	}{p.Operations, p.TotalBytes})
	h := sha256.Sum256(b)
	return hex.EncodeToString(h[:])
}

// ProgramRange narrows one sealed raw program operation. The source and
// destination move together and neither can extend past the original data.
func (p *Plan) ProgramRange(offset, length uint64) (*Plan, error) {
	if err := p.Validate(); err != nil {
		return nil, err
	}
	if len(p.Operations) != 1 {
		return nil, errors.New("expected a single raw program operation")
	}
	op := p.Operations[0]
	start, numeric := numericSector(op.StartSector)
	if op.Kind != "program" || op.FillValue != nil || !numeric || length == 0 ||
		offset%op.SectorSize != 0 || length%op.SectorSize != 0 ||
		offset >= op.DataBytes || length > op.DataBytes-offset {
		return nil, errors.New("invalid raw program range")
	}
	op.StartSector = strconv.FormatUint(start+offset/op.SectorSize, 10)
	op.FileOffset += offset
	op.DataBytes = length
	op.NumSectors = length / op.SectorSize
	sub := &Plan{Operations: []Operation{op}, TotalBytes: length, files: p.files}
	sub.seal = sub.fingerprint()
	return sub, nil
}

// Validate rechecks the plan before hardware access or execution. Modification
// after preflight requires loading a new plan and reviewing its new summary.
func (p *Plan) Validate() error {
	if p == nil || p.seal == "" || p.seal != p.fingerprint() {
		return errors.New("plan was not loaded by LoadPlan or changed after preflight")
	}
	for _, op := range p.Operations {
		if err := validateOperation(op); err != nil {
			return err
		}
	}
	for path, previous := range p.files {
		f, err := os.Open(path)
		if err != nil {
			return fmt.Errorf("preflight image %s: %w", path, err)
		}
		st, err := f.Stat()
		f.Close()
		if err != nil {
			return err
		}
		if !os.SameFile(previous, st) || previous.Size() != st.Size() || !previous.ModTime().Equal(st.ModTime()) {
			return fmt.Errorf("image %s changed after preflight", path)
		}
	}
	return nil
}
