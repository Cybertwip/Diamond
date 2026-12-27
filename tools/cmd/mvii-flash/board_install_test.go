// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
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

	"powerengine/deployment/internal/qdl"
)

func TestFullInstallOption(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7", "alcatel-9006w"} {
		for _, flags := range [][]string{nil, {"--dry-run"}, {"--yes", "--reboot"}, {"all", "--reboot"}, {"--verify", "--reboot"}} {
			o, err := parseBoardOptions(append([]string{board}, flags...))
			if err != nil || o.action != "all" || o.board != canonicalBoard(board) {
				t.Fatal(board, flags, o, err)
			}
		}
		if _, err := parseBoardOptions([]string{board, "--image", "boot.img"}); err == nil {
			t.Fatal("accepted an ambiguous image override")
		}
	}
}

func TestFullInstall(t *testing.T) {
	for board, order := range map[string]string{"j36-ultra": "splash diamond apps", "alcatel-pixi7": "splash apps diamond"} {
		t.Run(board, func(t *testing.T) {
			f := newBoardFixture(t, board)
			f.addSplash(t)
			o, err := parseBoardOptions([]string{board, "--package", f.dir, "--verify", "--reboot"})
			if err != nil {
				t.Fatal(err)
			}
			var out bytes.Buffer
			run := func(input string, svc boardServices) error {
				out.Reset()
				return executeBoardCommand(context.Background(), f.root, o, strings.NewReader(input), &out, svc)
			}
			o.dryRun = true
			if err := run("", boardServices{}); err != nil || strings.Count(out.String(), "Destination:") != 3 {
				t.Fatal(out.String(), err)
			}
			o.dryRun = false
			if err := run("cancel\n", boardServices{}); err == nil || !strings.Contains(err.Error(), "confirmation") {
				t.Fatal(err)
			}
			var actions []string
			check := func(p *boardFlashPlan) {
				actions = append(actions, p.options.action)
				if !p.options.verifyWrite() || p.options.reboot != (len(actions) == 3) || strings.HasPrefix(p.image, f.dir) {
					t.Fatalf("incorrect snapshot or verification/reboot policy: %+v", p.options)
				}
			}
			var session *boardMTKSession
			svc := boardServices{
				writeMTK: func(cfg config, _ string, _ os.FileInfo) error {
					if cfg.mtkBoardSession == nil || (session != nil && cfg.mtkBoardSession != session) ||
						(cfg.mtkBeforeBoardWrite != nil) != (len(actions) == 0) || !cfg.mtkNoWriteRetry {
						t.Fatal("MTK session, backup or retry policy changed")
					}
					session = cfg.mtkBoardSession
					check(cfg.mtkBoardPlan)
					return nil
				},
				listQDL: func(context.Context) ([]qdl.DeviceInfo, error) { return []qdl.DeviceInfo{{ID: "only"}}, nil },
				writeQDL: func(_ context.Context, plans []*boardFlashPlan, _ qdl.DeviceInfo, _ io.Writer) error {
					if len(plans) != 3 {
						t.Fatal("expected a single Firehose session")
					}
					for _, p := range plans {
						check(p)
					}
					return nil
				},
			}
			if err := run("FLASH\n", svc); err != nil || strings.Join(actions, " ") != order || strings.Count(out.String(), "Type FLASH") != 1 {
				t.Fatal(actions, out.String(), err)
			}
			if board == "j36-ultra" {
				stopped := errors.New("lost device")
				actions = nil
				svc.writeMTK = func(cfg config, _ string, _ os.FileInfo) error {
					check(cfg.mtkBoardPlan)
					if len(actions) == 2 {
						return stopped
					}
					return nil
				}
				o.yes = true
				if err := run("", svc); !errors.Is(err, stopped) || len(actions) != 2 || strings.Contains(out.String(), "Reboot request acknowledged") {
					t.Fatal(actions, out.String(), err)
				}
			}
			if err := os.Remove(filepath.Join(f.dir, "diamond-apps.img")); err != nil {
				t.Fatal(err)
			}
			o.yes = false
			if err := run("", boardServices{}); err == nil || !strings.Contains(err.Error(), "apps") || strings.Contains(out.String(), "Type FLASH") {
				t.Fatal("failed to reject incomplete release before prompt", out.String(), err)
			}
		})
	}
}

func TestFullInstallSplitRelease(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		f := newBoardFixture(t, board)
		delete(f.release.Images, "apps")
		delete(f.files, "diamond-apps.img")
		f.release.Role = "board-only"
		f.addSplash(t)
		_, _, img := standaloneAppsFixture(t, board)
		path := filepath.Join(filepath.Dir(f.dir), "apps.img")
		putAppsFixture(t, path, img)
		putAppsFixture(t, path+".sha256", []byte(boardTestHash(img)+"  apps.img\n"))
		plans, err := prepareBoardInstall(f.root, f.options("all"))
		if board == "alcatel-pixi7" {
			if err == nil || !strings.Contains(err.Error(), "WITH_APPS=1") {
				t.Fatal("Pixi boot lacks apps runtime", err)
			}
		} else if err != nil || len(plans) != 3 || plans[2].image != path || plans[2].payload != plans[0].payload {
			t.Fatal("split J36 release", err)
		}
	}
}

func TestFullInstallKeepsResidentLoader(t *testing.T) {
	const base = 0x1f40000
	path := filepath.Join(t.TempDir(), "boot.img")
	image := make([]byte, 1024)
	putAppsFixture(t, path, image)
	var completed []feedSession
	var starts []uint64
	var session boardMTKSession
	opens, stops := 0, 0
	port := &segmentedFeedTestPort{t: t, image: image, base: base, limit: 1024, completed: &completed, starts: &starts}
	connect := func(config, mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
		opens++
		return &mtkSerialClient{port: port}, mtkFeedHello{BlockSize: 512, MaxChunk: 512}, func() { stops++ }, nil
	}
	for i := 0; i < 3; i++ {
		cfg := config{mtkNoWriteRetry: true, mtkBoardSession: &session}
		if err := feedPayloadMTKSerialSegmented(cfg, mtkFeedPayloadImage{}, path, 1024, base, 1024, 8, 512, 0, 1024, connect); err != nil {
			t.Fatal(err)
		}
		if port.closed || opens != 1 || stops != 0 {
			t.Fatal("disconnected between writes")
		}
	}
	session.close()
	if !port.closed || stops != 1 || len(completed) != 3 {
		t.Fatal(opens, stops, completed)
	}
}
