package main

import (
	"bytes"
	"context"
	"crypto/sha256"
	"encoding/binary"
	"errors"
	"hash/crc32"
	"io"
	"os"
	"path/filepath"
	"powerengine/deployment/internal/qdl"
	"strings"
	"testing"
	"time"
	"unicode/utf16"
)

func boardTestGPT(t *testing.T, r boardRelease) ([]byte, []byte) {
	t.Helper()
	entries := make([]byte, 512)
	for index, action := range []string{"diamond", "apps"} {
		image := r.Images[action]
		entry := entries[index*128 : (index+1)*128]
		entry[0] = 1
		entry[16] = byte(index + 1)
		binary.LittleEndian.PutUint64(entry[32:40], image.StartSector)
		binary.LittleEndian.PutUint64(entry[40:48], image.StartSector+image.PartitionSectors-1)
		for i, word := range utf16.Encode([]rune(image.Partition)) {
			binary.LittleEndian.PutUint16(entry[56+i*2:58+i*2], word)
		}
	}
	header := func(current, alternate, array uint64) []byte {
		h := make([]byte, 512)
		copy(h, "EFI PART")
		binary.LittleEndian.PutUint32(h[8:12], 0x10000)
		binary.LittleEndian.PutUint32(h[12:16], 92)
		binary.LittleEndian.PutUint64(h[24:32], current)
		binary.LittleEndian.PutUint64(h[32:40], alternate)
		binary.LittleEndian.PutUint64(h[40:48], 34)
		binary.LittleEndian.PutUint64(h[48:56], r.Layout.DiskSectors-34)
		binary.LittleEndian.PutUint32(h[56:60], 0x12345678)
		binary.LittleEndian.PutUint16(h[60:62], 0x1234)
		binary.LittleEndian.PutUint16(h[62:64], 0x5678)
		copy(h[64:72], []byte{1, 2, 3, 4, 5, 6, 7, 8})
		binary.LittleEndian.PutUint64(h[72:80], array)
		binary.LittleEndian.PutUint32(h[80:84], 4)
		binary.LittleEndian.PutUint32(h[84:88], 128)
		binary.LittleEndian.PutUint32(h[88:92], crc32.ChecksumIEEE(entries))
		binary.LittleEndian.PutUint32(h[16:20], crc32.ChecksumIEEE(h[:92]))
		return h
	}
	primary := make([]byte, 1536)
	primary[510] = 0x55
	primary[511] = 0xaa
	copy(primary[512:], header(1, r.Layout.DiskSectors-1, 2))
	copy(primary[1024:], entries)
	backup := make([]byte, 1024)
	copy(backup, entries)
	copy(backup[512:], header(r.Layout.DiskSectors-1, 1, r.Layout.DiskSectors-2))
	return primary, backup
}

type boardFakeSession struct {
	fixture                   *boardFixture
	image                     []byte
	writes, reads             int
	writeError, readbackError bool
	plan                      *qdl.Plan
}

func (s *boardFakeSession) Read(_ context.Context, lun uint32, start, count, sector uint64, out io.Writer) error {
	s.reads++
	if lun != 0 || sector != 512 {
		return errors.New("wrong read geometry")
	}
	var data []byte
	switch start {
	case s.fixture.release.Layout.Primary.StartSector:
		data = s.fixture.primary
	case s.fixture.release.Layout.Backup.StartSector:
		data = s.fixture.backup
	case s.fixture.release.Images["apps"].StartSector + s.fixture.release.Images["apps"].PartitionSectors - 1:
		// The small legacy fixture has an occupied, one-sector metadata area.
		data = bytes.Repeat([]byte{0x4a}, 512)
	default:
		if s.readbackError {
			return errors.New("readback failed")
		}
		data = s.image
	}
	if uint64(len(data)) != count*sector {
		return errors.New("test read length mismatch")
	}
	_, err := out.Write(data)
	return err
}
func (s *boardFakeSession) Execute(_ context.Context, p *qdl.Plan) error {
	s.writes++
	s.plan = p
	if s.writeError {
		return errors.New("write failed")
	}
	return nil
}
func (s *boardFakeSession) Reset(context.Context) error {
	return errors.New("unexpected reset without a reboot-aware test session")
}

func TestBoardQualcommGeneratedPlanGPTAndReadback(t *testing.T) {
	for _, action := range []string{"diamond", "apps"} {
		t.Run(action, func(t *testing.T) {
			f := newBoardFixture(t, "alcatel-pixi7")
			opts := f.options(action)
			opts.verify = true
			p, err := prepareBoardFlash(f.root, opts)
			if err != nil {
				t.Fatal(err)
			}
			p, cleanup, err := p.snapshot()
			if err != nil {
				t.Fatal(err)
			}
			defer cleanup()
			session := &boardFakeSession{fixture: f, image: f.files[p.selected.Filename]}
			var out bytes.Buffer
			if err := verifyAndWriteBoardQualcomm(context.Background(), p, session, &out); err != nil {
				t.Fatal(err)
			}
			reads := 3
			if action == "apps" {
				reads++ // one hash list lookup, preserve the occupied sector
			}
			if session.writes != 1 || session.reads != reads || len(session.plan.Operations) != 1 {
				t.Fatal(session.writes, session.reads, session.plan)
			}
			op := session.plan.Operations[0]
			if op.Kind != "program" || op.PhysicalPartition != 0 || op.SectorSize != 512 || op.NumSectors != p.bytes/512 || op.Label != p.selected.Partition {
				t.Fatal(op)
			}
		})
	}
}
func TestBoardQualcommRejectsGPTMismatchBeforeWrites(t *testing.T) {
	for _, kind := range []string{"primary-hash", "backup-hash", "header-crc", "array-crc", "guid", "partition", "array-range", "pair-disagreement"} {
		t.Run(kind, func(t *testing.T) {
			f := newBoardFixture(t, "alcatel-pixi7")
			p, err := prepareBoardFlash(f.root, f.options("apps"))
			if err != nil {
				t.Fatal(err)
			}
			p, cleanup, err := p.snapshot()
			if err != nil {
				t.Fatal(err)
			}
			defer cleanup()
			switch kind {
			case "primary-hash":
				f.primary[0] ^= 1
			case "backup-hash":
				f.backup[0] ^= 1
			case "header-crc":
				f.primary[512+16] ^= 1
				p.release.Layout.Primary.SHA256 = boardTestHash(f.primary)
			case "array-crc":
				f.primary[1024+17] ^= 1
				p.release.Layout.Primary.SHA256 = boardTestHash(f.primary)
			case "guid":
				p.release.Layout.DiskGUID = "00000000-0000-0000-0000-000000000000"
			case "partition":
				p.selected.StartSector++
			case "array-range":
				binary.LittleEndian.PutUint64(f.primary[512+72:512+80], ^uint64(0))
				clear(f.primary[512+16 : 512+20])
				binary.LittleEndian.PutUint32(f.primary[512+16:512+20], crc32.ChecksumIEEE(f.primary[512:512+92]))
				p.release.Layout.Primary.SHA256 = boardTestHash(f.primary)
			case "pair-disagreement":
				f.backup[16] ^= 1
				binary.LittleEndian.PutUint32(f.backup[512+88:512+92], crc32.ChecksumIEEE(f.backup[:512]))
				clear(f.backup[512+16 : 512+20])
				binary.LittleEndian.PutUint32(f.backup[512+16:512+20], crc32.ChecksumIEEE(f.backup[512:512+92]))
				p.release.Layout.Backup.SHA256 = boardTestHash(f.backup)
			}
			session := &boardFakeSession{fixture: f, image: f.files[p.selected.Filename]}
			if err := verifyAndWriteBoardQualcomm(context.Background(), p, session, io.Discard); err == nil || session.writes != 0 {
				t.Fatal("GPT mismatch was not rejected", kind, err, session.writes)
			}
		})
	}
}
func TestBoardQualcommReportsWriteAndReadbackFailures(t *testing.T) {
	for _, kind := range []string{"write", "read-error", "read-hash"} {
		t.Run(kind, func(t *testing.T) {
			f := newBoardFixture(t, "alcatel-pixi7")
			opts := f.options("diamond")
			opts.verify = kind != "write"
			p, err := prepareBoardFlash(f.root, opts)
			if err != nil {
				t.Fatal(err)
			}
			p, cleanup, err := p.snapshot()
			if err != nil {
				t.Fatal(err)
			}
			defer cleanup()
			session := &boardFakeSession{fixture: f, image: append([]byte(nil), f.files["boot.img"]...)}
			if kind == "write" {
				session.writeError = true
			}
			if kind == "read-error" {
				session.readbackError = true
			}
			if kind == "read-hash" {
				session.image[0] ^= 1
			}
			err = verifyAndWriteBoardQualcomm(context.Background(), p, session, io.Discard)
			if err == nil || session.writes != 1 || !strings.Contains(err.Error(), "no reset") {
				t.Fatal(kind, err, session.writes)
			}
		})
	}
}

func boardSaharaPacket(command uint32, words ...uint32) []byte {
	p := make([]byte, 8+len(words)*4)
	binary.LittleEndian.PutUint32(p, command)
	binary.LittleEndian.PutUint32(p[4:], uint32(len(p)))
	for i, w := range words {
		binary.LittleEndian.PutUint32(p[8+i*4:], w)
	}
	return p
}

type boardWire struct {
	pending  []byte
	writes   [][]byte
	mode     string
	readData []byte
}

func (w *boardWire) Read(ctx context.Context, out []byte) (int, error) {
	if len(w.pending) == 0 {
		<-ctx.Done()
		return 0, ctx.Err()
	}
	n := copy(out, w.pending)
	w.pending = w.pending[n:]
	return n, nil
}
func (w *boardWire) Write(_ context.Context, data []byte) (int, error) {
	w.writes = append(w.writes, append([]byte(nil), data...))
	if bytes.Contains(data, []byte("<configure")) {
		w.pending = append(w.pending, []byte(`<data><response value="ACK" MaxPayloadSizeToTargetInBytes="8192"/></data>`)...)
	}
	if bytes.Contains(data, []byte("<read ")) {
		if w.mode == "standard" {
			w.pending = append(w.pending, []byte(`<data><response value="ACK" rawmode="true"/></data>`)...)
		}
		w.pending = append(w.pending, w.readData...)
		w.pending = append(w.pending, []byte(`<data><response value="ACK" rawmode="false"/></data>`)...)
	}
	return len(data), nil
}
func (w *boardWire) Close() error { return nil }
func TestBoardQualcommFreshAndResidentSessionsUseRecordedReadMode(t *testing.T) {
	for _, mode := range []string{"direct", "standard"} {
		for _, fresh := range []bool{false, true} {
			t.Run(fmtBoardMode(mode, fresh), func(t *testing.T) {
				wire := &boardWire{mode: mode, readData: make([]byte, 512)}
				wire.readData[511] = 0xa5
				programmer := filepath.Join(t.TempDir(), "programmer.mbn")
				if err := os.WriteFile(programmer, []byte("TEST"), 0600); err != nil {
					t.Fatal(err)
				}
				if fresh {
					wire.pending = append(wire.pending, boardSaharaPacket(1, 2, 1, 4096, 0, 0, 0, 0, 0, 0, 0)...)
					wire.pending = append(wire.pending, boardSaharaPacket(3, 13, 0, 4)...)
					wire.pending = append(wire.pending, boardSaharaPacket(4, 13, 0)...)
					wire.pending = append(wire.pending, boardSaharaPacket(6, 0)...)
				}
				ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
				defer cancel()
				session, err := initializeBoardQualcomm(ctx, wire, programmer, mode, io.Discard, time.Millisecond)
				if err != nil {
					t.Fatal(err)
				}
				var data bytes.Buffer
				if err := session.Read(ctx, 0, 0, 1, 512, &data); err != nil {
					t.Fatal(err)
				}
				if !bytes.Equal(data.Bytes(), wire.readData) {
					t.Fatal("raw read changed")
				}
				uploads := 0
				for _, write := range wire.writes {
					if bytes.Equal(write, []byte("TEST")) {
						uploads++
					}
					if bytes.Contains(write, []byte("<power")) || (len(write) >= 8 && binary.LittleEndian.Uint32(write) == 7) {
						t.Fatal("reset packet emitted")
					}
				}
				if (fresh && uploads != 1) || (!fresh && uploads != 0) {
					t.Fatal("wrong upload count", uploads)
				}
			})
		}
	}
}
func fmtBoardMode(mode string, fresh bool) string {
	if fresh {
		return mode + "/sahara"
	}
	return mode + "/resident"
}
func TestBoardQualcommUnexpectedSaharaPacketDoesNotWrite(t *testing.T) {
	wire := &boardWire{pending: boardSaharaPacket(4, 13, 0)}
	if _, err := initializeBoardQualcomm(context.Background(), wire, "unused", "direct", io.Discard, time.Millisecond); err == nil || len(wire.writes) != 0 {
		t.Fatal(err, wire.writes)
	}
}

type boardDigestSession struct {
	*boardFakeSession
	mode    string
	digests int
	resets  int
}

func (s *boardDigestSession) Digest(_ context.Context, lun uint32, start, count, sector uint64) ([sha256.Size]byte, error) {
	s.digests++
	if lun != 0 || start != s.fixture.release.Images["diamond"].StartSector || count*sector != uint64(len(s.image)) || sector != 512 || s.writes != 1 {
		return [sha256.Size]byte{}, errors.New("unexpected digest geometry or order")
	}
	if s.mode == "unsupported" {
		return [sha256.Size]byte{}, qdl.ErrDigestUnsupported
	}
	if s.mode == "transport" {
		return [sha256.Size]byte{}, context.DeadlineExceeded
	}
	if s.mode == "mismatch" {
		return [sha256.Size]byte{}, nil
	}
	return sha256.Sum256(s.image), nil
}

func (s *boardDigestSession) Reset(context.Context) error {
	s.resets++
	return nil
}

func TestBoardQualcommManifestDigestOrVerifiedFallback(t *testing.T) {
	for _, mode := range []string{"success", "unsupported", "transport", "mismatch"} {
		t.Run(mode, func(t *testing.T) {
			f := newBoardFixture(t, "alcatel-pixi7")
			opts := f.options("diamond")
			opts.deviceDigest, opts.reboot = true, true
			p, err := prepareBoardFlash(f.root, opts)
			if err != nil {
				t.Fatal(err)
			}
			session := &boardDigestSession{boardFakeSession: &boardFakeSession{fixture: f, image: f.files["boot.img"]}, mode: mode}
			err = verifyAndWriteBoardQualcomm(context.Background(), p, session, io.Discard)
			ok := mode == "success" || mode == "unsupported"
			reads := 2 // GPT reads remain mandatory; they aren't image readbacks.
			if mode == "unsupported" {
				reads++
			}
			if (err == nil) != ok || (session.resets == 1) != ok || session.reads != reads ||
				session.writes != 1 || session.digests != 1 {
				t.Fatal(err, session.resets, session.reads, session.writes, session.digests)
			}
		})
	}
}
