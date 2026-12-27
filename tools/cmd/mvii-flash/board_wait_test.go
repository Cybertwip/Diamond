package main

import (
	"bytes"
	"context"
	"errors"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"powerengine/deployment/internal/qdl"
)

func TestBoardMTKWaitFollowsAutoReenumerationBeforeConnect(t *testing.T) {
	scans, connects := 0, []string{}
	svc := boardServices{
		listMTK: func() ([]boardMTKDevice, error) {
			scans++
			switch scans {
			case 1, 3:
				return nil, nil
			case 2:
				return []boardMTKDevice{{"usb:020:014", "MediaTek USB 0e8d:0003", j36BROMProduct}}, nil
			default:
				return []boardMTKDevice{{"usb:020:015", "MediaTek USB 0e8d:0003", j36BROMProduct}}, nil
			}
		},
		connectMTK: func(ctx context.Context, cfg config, _ mtkFeedPayloadImage, d boardMTKDevice) (*mtkSerialClient, mtkFeedHello, func(), error) {
			connects = append(connects, d.ID)
			if cfg.device != d.ID || !cfg.mtkFeedNoReset {
				t.Fatal("unselected/unsafe connection")
			}
			if len(connects) == 1 {
				return nil, mtkFeedHello{}, func() {}, errBoardConnectAgain
			}
			return &mtkSerialClient{}, mtkFeedHello{}, func() {}, nil
		},
	}
	var out bytes.Buffer
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	_, _, _, err := waitBoardMTKSession(ctx, config{device: "auto", mtkFeedNoReset: true}, mtkFeedPayloadImage{}, &out, svc)
	if err != nil || scans != 4 || len(connects) != 2 || connects[1] != "usb:020:015" {
		t.Fatal(scans, connects, err)
	}
	if strings.Count(out.String(), "Waiting for") != 1 {
		t.Fatal(out.String())
	}
}

func TestBoardMTKExplicitWaitNeverSelectsReplacement(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	scans := 0
	svc := boardServices{listMTK: func() ([]boardMTKDevice, error) {
		scans++
		if scans == 3 {
			cancel()
		}
		return []boardMTKDevice{{"usb:020:015", "MediaTek USB 0e8d:0003", j36BROMProduct}}, nil
	}, connectMTK: func(context.Context, config, mtkFeedPayloadImage, boardMTKDevice) (*mtkSerialClient, mtkFeedHello, func(), error) {
		t.Fatal("explicit selector switched to another address")
		return nil, mtkFeedHello{}, func() {}, nil
	}}
	_, _, _, err := waitBoardMTKSession(ctx, config{device: "usb:020:014"}, mtkFeedPayloadImage{}, io.Discard, svc)
	if !errors.Is(err, context.Canceled) || scans != 3 {
		t.Fatal(scans, err)
	}
}

func TestBoardWaitCancellationIsPrompt(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		t.Run(board, func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			started := make(chan struct{}, 1)
			svc := boardServices{listMTK: func() ([]boardMTKDevice, error) { started <- struct{}{}; return nil, nil }, listQDL: func(context.Context) ([]qdl.DeviceInfo, error) { started <- struct{}{}; return nil, nil }}
			result := make(chan error, 1)
			go func() {
				if board == "j36-ultra" {
					_, _, _, err := waitBoardMTKSession(ctx, config{device: "auto"}, mtkFeedPayloadImage{}, io.Discard, svc)
					result <- err
				} else {
					result <- waitAndWriteBoardQualcomm(ctx, []*boardFlashPlan{{options: boardOptions{device: "auto"}}}, io.Discard, svc)
				}
			}()
			<-started
			cancel()
			select {
			case err := <-result:
				if !errors.Is(err, context.Canceled) {
					t.Fatal(err)
				}
			case <-time.After(time.Second):
				t.Fatal("cancellation did not stop polling")
			}
		})
	}
}

func TestBoardQualcommOnlyOpenDisappearanceRetries(t *testing.T) {
	for _, mode := range []string{"reenumerate", "permission", "after-write", "identity"} {
		t.Run(mode, func(t *testing.T) {
			scans, writes := 0, 0
			operationError := qdl.ErrDeviceNotFound // A storage-side disconnect must not restart.
			svc := boardServices{listQDL: func(context.Context) ([]qdl.DeviceInfo, error) {
				scans++
				d := qdl.DeviceInfo{ID: "usb:020:008:0", VendorID: 0x05c6, ProductID: 0x9008, Serial: "expected"}
				if scans > 1 {
					if mode == "identity" {
						d.Serial = "replacement"
					} else {
						d.ID = "usb:020:009:0"
					}
				}
				return []qdl.DeviceInfo{d}, nil
			}, writeQDL: func(context.Context, []*boardFlashPlan, qdl.DeviceInfo, io.Writer) error {
				writes++
				if mode == "permission" {
					return os.ErrPermission
				}
				if mode == "after-write" {
					return operationError
				}
				if writes == 1 {
					return errBoardConnectAgain
				}
				return nil
			}}
			ctx, cancel := context.WithTimeout(context.Background(), time.Second)
			defer cancel()
			err := waitAndWriteBoardQualcomm(ctx, []*boardFlashPlan{{options: boardOptions{device: "auto"}}}, io.Discard, svc)
			switch mode {
			case "reenumerate":
				if err != nil || writes != 2 || scans != 2 {
					t.Fatal(err, writes, scans)
				}
			case "identity":
				if !errors.Is(err, qdl.ErrDeviceChanged) || writes != 1 {
					t.Fatal(err, writes)
				}
			default:
				if err == nil || writes != 1 || scans != 1 {
					t.Fatal(err, writes, scans)
				}
			}
		})
	}
}

type boardNoPromptReader struct{ t *testing.T }

func (r boardNoPromptReader) Read([]byte) (int, error) {
	r.t.Fatal("--yes read confirmation input")
	return 0, io.EOF
}

func TestBoardYesKeepsChecksAndDefersDiscoveryUntilPrepared(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		t.Run(board, func(t *testing.T) {
			f := newBoardFixture(t, board)
			o := f.options("apps")
			o.yes = true
			var out bytes.Buffer
			prepared := false
			stopped := errors.New("test stopped at connection, before USB or storage writes")
			svc := boardServices{writeMTK: feedPayloadMTKSerial}
			svc.listMTK = func() ([]boardMTKDevice, error) {
				if !strings.Contains(out.String(), "Preparing verified") || !strings.Contains(out.String(), "Waiting for") {
					t.Fatal("discovery preceded preparation")
				}
				return []boardMTKDevice{{"/dev/ttyACM0", "USB 0e8d:0003", j36BROMProduct}}, nil
			}
			svc.connectMTK = func(ctx context.Context, cfg config, payload mtkFeedPayloadImage, d boardMTKDevice) (*mtkSerialClient, mtkFeedHello, func(), error) {
				// The real backend has already loaded the payload and opened the
				// prepared image at this point; no caller-owned package is used.
				if strings.HasPrefix(cfg.image, f.dir) || len(payload.Data) == 0 || !cfg.mtkNoWriteRetry || !cfg.yes {
					t.Fatal("backend not fully prepared")
				}
				if got, err := os.ReadFile(cfg.image); err != nil || boardTestHash(got) != f.release.Images["apps"].SHA256 {
					t.Fatal("snapshot changed", err)
				}
				prepared = true
				return nil, mtkFeedHello{}, func() {}, stopped
			}
			svc.listQDL = func(context.Context) ([]qdl.DeviceInfo, error) {
				if !strings.Contains(out.String(), "Waiting for") {
					t.Fatal("early discovery")
				}
				return []qdl.DeviceInfo{{ID: "usb:020:008:0", VendorID: 0x05c6, ProductID: 0x9008}}, nil
			}
			svc.writeQDL = func(ctx context.Context, plans []*boardFlashPlan, d qdl.DeviceInfo, out io.Writer) error {
				p := plans[0]
				if strings.HasPrefix(p.image, f.dir) || p.qualcomm == nil || p.options.action != "apps" {
					t.Fatal("unprepared QDL package")
				}
				prepared = true
				return stopped
			}
			err := executeBoardCommand(context.Background(), f.root, o, boardNoPromptReader{t}, &out, svc)
			if !errors.Is(err, stopped) || !prepared {
				t.Fatal("connection boundary not reached", err)
			}
			if strings.Contains(out.String(), "Type FLASH") || !strings.Contains(out.String(), "SHA-256:") || !strings.Contains(out.String(), "Image:") || !strings.Contains(out.String(), "Destination:") {
				t.Fatal(out.String())
			}
		})
	}
}

func TestBoardConfirmationWaitCancelsBeforeDiscovery(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	reader, writer := io.Pipe()
	defer reader.Close()
	defer writer.Close()
	result := make(chan error, 1)
	go func() { result <- confirmBoardWrite(ctx, reader) }()
	cancel()
	select {
	case err := <-result:
		if !errors.Is(err, context.Canceled) {
			t.Fatal(err)
		}
	case <-time.After(time.Second):
		t.Fatal("confirmation ignored cancellation")
	}
}

func TestBoardMTKDoesNotReplayPartialStorageWrite(t *testing.T) {
	const length, limit, chunk = 2048, 1024, 512
	image := bytes.Repeat([]byte{0x5a}, length)
	path := filepath.Join(t.TempDir(), "boot.img")
	if err := os.WriteFile(path, image, 0600); err != nil {
		t.Fatal(err)
	}
	connections := 0
	var completed []feedSession
	var starts []uint64
	failed := false
	port := &segmentedFeedTestPort{t: t, image: image, base: j36UltraScatterBootImageOffset, limit: limit, completed: &completed, starts: &starts, failed: &failed, failAt: j36UltraScatterBootImageOffset}
	connect := func(config, mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
		connections++
		return &mtkSerialClient{port: port, feedNoReset: true}, mtkFeedHello{BlockSize: 512, MaxChunk: chunk}, func() {}, nil
	}
	cfg := config{mtkFeedNoReset: true, mtkNoWriteRetry: true, mtkFeedReboot: false}
	err := feedPayloadMTKSerialSegmented(cfg, mtkFeedPayloadImage{}, path, length, j36UltraScatterBootImageOffset, length, 8, chunk, 0, limit, connect)
	if err == nil || connections != 1 || len(starts) != 1 || len(completed) != 0 || !failed || !port.closed {
		t.Fatal(err, connections, starts, completed, failed, port.closed)
	}
}

type boardCanceledPort struct {
	prefix        []byte
	reads, writes int
}

func (p *boardCanceledPort) ReadExact(n int, _ time.Duration) ([]byte, error) {
	p.reads++
	if len(p.prefix) >= n {
		b := p.prefix[:n]
		p.prefix = p.prefix[n:]
		return b, nil
	}
	return nil, context.Canceled
}
func (p *boardCanceledPort) WriteAll([]byte, time.Duration) error {
	p.writes++
	return context.Canceled
}
func (p *boardCanceledPort) DiscardInput(time.Duration) error { return context.Canceled }
func (p *boardCanceledPort) Close() error                     { return nil }

func TestBoardProtocolWaitsPropagateCancellation(t *testing.T) {
	for _, method := range []string{"handshake", "frame-magic", "frame-header", "frame-payload", "hello", "ack", "read", "resident"} {
		t.Run(method, func(t *testing.T) {
			p := &boardCanceledPort{}
			if method == "frame-header" {
				p.prefix = append([]byte(nil), mtkFeedMagic...)
			}
			if method == "frame-payload" {
				p.prefix = encodeMTKFeedFrame(mtkFeedFrameHello, 0, []byte("payload"))[:mtkFeedHeaderSize]
			}
			c := &mtkSerialClient{port: p, feedNoReset: true, feedQuiet: true}
			start := time.Now()
			var err error
			switch method {
			case "handshake":
				err = c.handshake(time.Now().Add(30 * time.Second))
			case "hello":
				_, err = c.waitMTKFeedHello()
			case "ack":
				err = c.waitMTKFeedAck(1, "test", false)
			case "read":
				_, err = c.waitMTKFeedReadDataAt(1, "test", 0, 512)
			case "resident":
				_, _, err = c.probeMTKFeedPayloadQuick()
			default:
				_, err = c.readMTKFeedFrame(30 * time.Second)
			}
			if !errors.Is(err, context.Canceled) || time.Since(start) > time.Second || p.reads > mtkFeedHeaderSize+2 {
				t.Fatal(method, err, time.Since(start), p.reads)
			}
		})
	}
}

func TestJ36WaitIgnoresCyclingPreloaders(t *testing.T) {
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	const selected = "usb:020:019"
	pre := boardMTKDevice{"usb:020:011", "MediaTek USB 0e8d:2000", 0x2000}
	other := boardMTKDevice{"usb:020:012", "MediaTek USB 0e8d:2001", 0x2001}
	rom := boardMTKDevice{selected, "MediaTek USB 0e8d:0003", j36BROMProduct}
	second := boardMTKDevice{"usb:020:021", "MediaTek USB 0e8d:0003", j36BROMProduct}
	if d, n := boardBROM([]boardMTKDevice{rom, second, pre}, selected); d != rom || n != 1 {
		t.Fatal(d, n)
	}
	if _, n := boardBROM([]boardMTKDevice{rom, pre}, pre.ID); n != 0 {
		t.Fatal("preloader selected explicitly")
	}
	scans, opens := 0, 0
	svc := boardServices{listMTK: func() ([]boardMTKDevice, error) {
		scans++
		switch scans {
		case 1:
			return []boardMTKDevice{pre, other}, nil
		case 2:
			return []boardMTKDevice{pre}, nil
		case 3, 4:
			return []boardMTKDevice{rom, pre, second}, nil
		default:
			return []boardMTKDevice{pre, rom, other}, nil
		}
	}, connectMTK: func(ctx context.Context, cfg config, _ mtkFeedPayloadImage, d boardMTKDevice) (*mtkSerialClient, mtkFeedHello, func(), error) {
		opens++
		if scans != 5 || d != rom || cfg.device != selected {
			t.Fatal("unexpected USB open", d, scans)
		}
		return &mtkSerialClient{}, mtkFeedHello{}, func() {}, nil
	}}
	var out bytes.Buffer
	_, _, stop, err := waitBoardMTKSession(ctx, config{device: "auto"}, mtkFeedPayloadImage{}, &out, svc)
	defer stop()
	if err != nil || opens != 1 || strings.Count(out.String(), "Multiple J36") != 1 {
		t.Fatal(err, opens, out.String())
	}
}
