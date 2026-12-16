package main

import (
	"bytes"
	"context"
	"encoding/binary"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"powerengine/deployment/internal/qdl"
)

func TestBoardRebootDryRunNeverAccessesDevice(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		for _, action := range []string{"diamond", "apps"} {
			t.Run(board+"/"+action, func(t *testing.T) {
				f := newBoardFixture(t, board)
				o, err := parseBoardOptions([]string{board, action, "--yes", "--reboot", "--verify", "--dry-run"})
				if err != nil || !o.reboot {
					t.Fatal(o, err)
				}
				// Nil services and a reader which fails if used prove dry-run
				// cannot enter confirmation, discovery, a write or a reset.
				var out bytes.Buffer
				if err := executeBoardCommand(context.Background(), f.root, o, boardNoPromptReader{t}, &out, boardServices{}); err != nil {
					t.Fatal(err)
				}
				if !strings.Contains(out.String(), "enabled after successful verification") || !strings.Contains(out.String(), "No device was opened") {
					t.Fatal(out.String())
				}
			})
		}
	}
}

func TestBoardMTKRebootIntentRetainsAutomaticResetProtection(t *testing.T) {
	f := newBoardFixture(t, "j36-ultra")
	o := f.options("diamond")
	o.yes, o.reboot = true, true
	ctx := context.Background()
	called := false
	svc := boardServices{writeMTK: func(cfg config, image string, _ os.FileInfo) error {
		called = true
		if !cfg.mtkBoardReboot || !cfg.mtkFeedNoReset || !cfg.mtkFeedResume || !cfg.mtkNoWriteRetry || cfg.mtkFeedReboot || cfg.mtkFeedExtraFlags != 0 || cfg.mtkBoardContext != ctx || cfg.mtkSessionConnect == nil {
			t.Fatalf("incorrect explicit-reboot policy: %+v", cfg)
		}
		if strings.HasPrefix(image, f.dir) {
			t.Fatal("used unsealed image")
		}
		return errors.New("stop before hardware")
	}}
	if err := executeBoardCommand(ctx, f.root, o, boardNoPromptReader{t}, io.Discard, svc); err == nil || !called {
		t.Fatal(err, called)
	}
}

type boardRebootSession struct {
	*boardFakeSession
	events        []string
	resets        int
	resetError    error
	afterReadback func()
}

func (s *boardRebootSession) Read(ctx context.Context, lun uint32, start, count, sector uint64, out io.Writer) error {
	label := "readback"
	if start == s.fixture.release.Layout.Primary.StartSector {
		label = "primary"
	} else if start == s.fixture.release.Layout.Backup.StartSector {
		label = "backup"
	} else if apps := s.fixture.release.Images["apps"]; start == apps.StartSector+apps.PartitionSectors-1 {
		label = "hashlist"
	}
	s.events = append(s.events, label)
	err := s.boardFakeSession.Read(ctx, lun, start, count, sector, out)
	if label == "readback" && s.afterReadback != nil {
		s.afterReadback()
	}
	return err
}
func (s *boardRebootSession) Execute(ctx context.Context, p *qdl.Plan) error {
	s.events = append(s.events, "write")
	return s.boardFakeSession.Execute(ctx, p)
}
func (s *boardRebootSession) Reset(ctx context.Context) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	s.events = append(s.events, "reset")
	s.resets++
	return s.resetError
}

func TestBoardQualcommDefaultRebootsWithoutImageReadback(t *testing.T) {
	for _, action := range []string{"diamond", "apps"} {
		f := newBoardFixture(t, "alcatel-pixi7")
		o := f.options(action)
		o.reboot = true
		p, err := prepareBoardFlash(f.root, o)
		if err != nil {
			t.Fatal(err)
		}
		session := &boardRebootSession{boardFakeSession: &boardFakeSession{fixture: f, readbackError: true}}
		if err := verifyAndWriteBoardQualcomm(context.Background(), p, session, io.Discard); err != nil {
			t.Fatal(err)
		}
		want := "primary,backup,write,reset"
		if action == "apps" {
			want = "primary,backup,hashlist,write,reset"
		}
		if got := strings.Join(session.events, ","); got != want {
			t.Fatal(got)
		}
	}
}

func TestBoardQualcommRebootRequiresSuccessfulReadback(t *testing.T) {
	for _, action := range []string{"diamond", "apps"} {
		for _, mode := range []string{"default", "success", "write-error", "read-error", "mismatch", "gpt-mismatch", "canceled", "reset-error"} {
			t.Run(action+"/"+mode, func(t *testing.T) {
				f := newBoardFixture(t, "alcatel-pixi7")
				o := f.options(action)
				o.verify = true
				o.reboot = mode != "default"
				p, err := prepareBoardFlash(f.root, o)
				if err != nil {
					t.Fatal(err)
				}
				p, cleanup, err := p.snapshot()
				if err != nil {
					t.Fatal(err)
				}
				defer cleanup()
				ctx, cancel := context.WithCancel(context.Background())
				defer cancel()
				session := &boardRebootSession{boardFakeSession: &boardFakeSession{fixture: f, image: append([]byte(nil), f.files[p.selected.Filename]...)}}
				switch mode {
				case "write-error":
					session.writeError = true
				case "read-error":
					session.readbackError = true
				case "mismatch":
					session.image[0] ^= 1
				case "gpt-mismatch":
					f.primary[0] ^= 1
				case "canceled":
					session.afterReadback = cancel
				case "reset-error":
					session.resetError = errors.New("reset ACK missing")
				}
				err = verifyAndWriteBoardQualcomm(ctx, p, session, io.Discard)
				if mode == "success" || mode == "reset-error" {
					events := "primary,backup,write,readback,reset"
					if action == "apps" {
						events = "primary,backup,hashlist,write,readback,reset"
					}
					if session.resets != 1 || strings.Join(session.events, ",") != events {
						t.Fatal(session.events, session.resets, err)
					}
				} else if session.resets != 0 {
					t.Fatal("reset before successful readback", session.events, err)
				}
				if (mode == "default" || mode == "success") != (err == nil) {
					t.Fatal(mode, err)
				}
				if mode == "reset-error" {
					var rebootErr *boardRebootUnconfirmedError
					if !errors.As(err, &rebootErr) || !strings.Contains(err.Error(), "image verified") {
						t.Fatal(err)
					}
				}
				if mode == "canceled" && !errors.Is(err, context.Canceled) {
					t.Fatal(err)
				}
			})
		}
	}
}

// Retain the real segmented test transport's data and sequence checks. The
// additional state model asserts that a reboot-bearing FINISH follows complete
// DATA and readback, and simulates failure before or after that final request.
type boardRebootFeedPort struct {
	*segmentedFeedTestPort
	ctx                    context.Context
	cancel                 context.CancelFunc
	mode                   string
	active                 bool
	flags                  uint32
	readback, allReadback  uint64
	reboots, finalFinishes int
	finalACKLost           bool
}

func (p *boardRebootFeedPort) WriteAll(data []byte, timeout time.Duration) error {
	if err := p.ctx.Err(); err != nil {
		return err
	}
	f, err := decodeMTKFeedFrame(data)
	if err != nil {
		return err
	}
	if f.Type == mtkFeedFrameReboot || f.Type == mtkFeedFrameCommand {
		p.t.Fatal("used BROM reset or unsupported COMMAND instead of verified FINISH")
	}
	if f.Type == mtkFeedFrameStart {
		p.flags = binary.LittleEndian.Uint32(f.Payload[36:])
		p.active, p.readback = true, 0
	}
	finalRead := f.Type == mtkFeedFrameRead && p.active && p.flags == mtkFeedFlagRebootAfterFlash
	if finalRead {
		if p.received != p.length {
			p.t.Fatal("readback before full DATA")
		}
		switch p.mode {
		case "read-error":
			return errors.New("simulated final readback error")
		case "cancel-read":
			p.cancel()
			return p.ctx.Err()
		}
	}
	finalFinish := f.Type == mtkFeedFrameFinish && p.flags == mtkFeedFlagRebootAfterFlash
	if finalFinish {
		p.finalFinishes++
		if !p.active || p.received != p.length || p.readback != p.length || !bytes.Equal(p.storage, p.image) {
			p.t.Fatalf("reboot before complete verification: received=%d readback=%d length=%d", p.received, p.readback, p.length)
		}
	}
	if err := p.segmentedFeedTestPort.WriteAll(data, timeout); err != nil {
		return err
	}
	if f.Type == mtkFeedFrameData && p.flags == mtkFeedFlagRebootAfterFlash && p.received == p.length && p.mode == "mismatch" {
		p.storage[p.start-p.base] ^= 1
	}
	if f.Type == mtkFeedFrameRead {
		p.allReadback += uint64(binary.LittleEndian.Uint32(f.Payload[8:]))
	}
	if finalRead {
		p.readback += uint64(binary.LittleEndian.Uint32(f.Payload[8:]))
		if p.mode == "cancel-after-read" && p.readback == p.length {
			p.cancel()
		}
	}
	if f.Type == mtkFeedFrameFinish {
		p.active = false
		if finalFinish {
			p.reboots++
			if p.mode == "lost-ack" {
				p.response.Reset()
				p.finalACKLost = true
			}
		}
	}
	return nil
}
func (p *boardRebootFeedPort) ReadExact(n int, timeout time.Duration) ([]byte, error) {
	if p.finalACKLost {
		return nil, context.DeadlineExceeded
	}
	return p.segmentedFeedTestPort.ReadExact(n, timeout)
}

func TestBoardMTKRebootFollowsFinalReadbackAndNeverReplays(t *testing.T) {
	const length, limit, chunk = 2048, 1024, 512
	for _, mode := range []string{"default", "manifest", "success", "matching", "mismatch", "read-error", "cancel-read", "cancel-after-read", "data-error", "lost-ack"} {
		t.Run(mode, func(t *testing.T) {
			image := bytes.Repeat([]byte{0x5a}, length)
			path := filepath.Join(t.TempDir(), "boot.img")
			if err := os.WriteFile(path, image, 0600); err != nil {
				t.Fatal(err)
			}
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			var completed []feedSession
			var starts []uint64
			failed := false
			base := &segmentedFeedTestPort{t: t, image: image, storage: make([]byte, length), base: j36UltraScatterBootImageOffset, limit: limit, completed: &completed, starts: &starts, failed: &failed, rebootFinal: mode != "default" && mode != "manifest"}
			if mode == "matching" {
				copy(base.storage, image)
			}
			if mode == "data-error" {
				base.failAt = j36UltraScatterBootImageOffset + limit
			}
			port := &boardRebootFeedPort{segmentedFeedTestPort: base, ctx: ctx, cancel: cancel, mode: mode}
			connections := 0
			connect := func(cfg config, _ mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
				connections++
				if !cfg.mtkFeedNoReset || !cfg.mtkNoWriteRetry {
					t.Fatal("lost reset/replay policy")
				}
				return &mtkSerialClient{port: port, feedNoReset: true}, mtkFeedHello{BlockSize: 512, MaxChunk: chunk}, func() {}, nil
			}
			cfg := config{mtkFeedNoReset: true, mtkNoWriteRetry: true, mtkFeedResume: true, mtkBoardReboot: mode != "default" && mode != "manifest", mtkBoardSkipPreRead: mode == "manifest", mtkBoardContext: ctx}
			err := feedPayloadMTKSerialSegmented(cfg, mtkFeedPayloadImage{}, path, length, j36UltraScatterBootImageOffset, length, 8, chunk, 0, limit, connect)
			wantReboot := mode == "success" || mode == "matching" || mode == "lost-ack"
			if (port.reboots == 1) != wantReboot || port.finalFinishes != port.reboots || connections != 1 || !port.closed {
				t.Fatal(mode, err, port.reboots, port.finalFinishes, connections, port.closed)
			}
			wantSuccess := mode == "default" || mode == "manifest" || mode == "success" || mode == "matching"
			if wantSuccess != (err == nil) {
				t.Fatal(mode, err)
			}
			if mode == "manifest" && (port.allReadback != length || len(completed) != 2) {
				t.Fatal("manifest mode must omit comparisons before both writes and verify both after", port.allReadback, completed)
			}
			if mode == "matching" && (len(starts) != 1 || len(completed) != 1) {
				t.Fatal("matching range did not use one final completion transaction", starts, completed)
			}
			if strings.HasPrefix(mode, "cancel") && !errors.Is(err, context.Canceled) {
				t.Fatal(err)
			}
			if mode == "lost-ack" {
				var rebootErr *boardRebootUnconfirmedError
				if !errors.As(err, &rebootErr) || strings.Contains(err.Error(), "flash incomplete") {
					t.Fatal(err)
				}
			}
		})
	}
}
