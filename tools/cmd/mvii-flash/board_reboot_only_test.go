package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"path/filepath"
	"strings"
	"testing"
	"time"

	"powerengine/deployment/internal/qdl"
)

func TestBoardRebootOnlyParse(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7", "alcatel-9006w"} {
		for _, flags := range [][]string{{"--reboot"}, {"--reboot", "--dry-run"}, {"--yes", "--reboot"}} {
			args := append([]string{board}, flags...)
			o, err := parseBoardOptions(args)
			if err != nil || o.action != "reboot" || !o.reboot || o.board != canonicalBoard(board) || o.packageDir != "" {
				t.Fatalf("%v: %+v %v", args, o, err)
			}
		}
		// Existing final-write reset is still an image operation.
		o, err := parseBoardOptions([]string{board, "diamond", "--reboot"})
		if err != nil || o.action != "diamond" || !o.reboot {
			t.Fatal(o, err)
		}
	}
	for _, args := range [][]string{
		{"j36-ultra"}, {"alcatel-pixi7", "--yes"}, {"j36-ultra", "reboot"},
		{"j36-ultra", "reboot", "--reboot"}, {"unknown", "--reboot"},
		{"--reboot"}, {"j36-ultra", "--reboot=false"}, {"j36-ultra", "--reboot", "--reboot"},
		{"j36-ultra", "--reboot", "--package", "/missing"}, {"alcatel-pixi7", "--reboot", "--package=/missing"},
		{"j36-ultra", "diamond", "apps", "--reboot"}, {"list", "j36-ultra", "--reboot"},
	} {
		if _, err := parseBoardOptions(args); err == nil {
			t.Fatalf("accepted %v", args)
		}
	}
}

func TestBoardRebootOnlyDryRunHasNoImagesProgrammerPromptOrUSB(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		t.Run(board, func(t *testing.T) {
			o, err := parseBoardOptions([]string{board, "--reboot", "--dry-run"})
			if err != nil {
				t.Fatal(err)
			}
			var out bytes.Buffer
			if err := executeBoardCommand(context.Background(), filepath.Join(t.TempDir(), "does-not-exist"), o, boardNoPromptReader{t}, &out, boardServices{}); err != nil {
				t.Fatal(err)
			}
			if !strings.Contains(out.String(), "No device was opened or modified") {
				t.Fatal(out.String())
			}
		})
	}
}

func boardRebootSourceFixture(t *testing.T) (string, string) {
	t.Helper()
	root := t.TempDir()
	programmer, err := os.ReadFile("../../../device/alcatel-9006w/firehose/prog_firehose.mbn")
	if err != nil {
		t.Fatal(err)
	}
	path := filepath.Join(root, "device/alcatel-9006w/firehose/prog_firehose.mbn")
	if err := os.MkdirAll(filepath.Dir(path), 0700); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, programmer, 0600); err != nil {
		t.Fatal(err)
	}
	return root, path
}

func TestBoardRebootOnlyRoutesWithoutImagePackageOrFlashPrompt(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		t.Run(board, func(t *testing.T) {
			root := t.TempDir()
			if board == "alcatel-pixi7" {
				root, _ = boardRebootSourceFixture(t)
			}
			reboots := 0
			var privateProgrammer string
			svc := boardServices{
				listMTK: func() ([]boardMTKDevice, error) { return []boardMTKDevice{{"only", "MTK", j36BROMProduct}}, nil },
				listQDL: func(context.Context) ([]qdl.DeviceInfo, error) { return []qdl.DeviceInfo{{ID: "only"}}, nil },
				rebootMTK: func(_ context.Context, d boardMTKDevice, _ io.Writer) error {
					if d.ID != "only" {
						t.Fatal(d)
					}
					reboots++
					return nil
				},
				rebootQDL: func(_ context.Context, p string, d qdl.DeviceInfo, _ io.Writer) error {
					data, err := os.ReadFile(p)
					if err != nil || boardTestHash(data) != alcatelProgrammerSHA256 || d.ID != "only" {
						t.Fatal(p, d, err)
					}
					privateProgrammer = p
					reboots++
					return nil
				},
				writeMTK: func(config, string, os.FileInfo) error { t.Fatal("image write called"); return nil },
				writeQDL: func(context.Context, *boardFlashPlan, qdl.DeviceInfo, io.Writer) error {
					t.Fatal("image write called")
					return nil
				},
				connectMTK: func(context.Context, config, mtkFeedPayloadImage, boardMTKDevice) (*mtkSerialClient, mtkFeedHello, func(), error) {
					t.Fatal("flash startup called")
					return nil, mtkFeedHello{}, nil, nil
				},
			}
			o := boardOptions{board: board, action: "reboot", reboot: true, device: "auto"}
			var out bytes.Buffer
			if err := executeBoardCommand(context.Background(), root, o, boardNoPromptReader{t}, &out, svc); err != nil {
				t.Fatal(err)
			}
			if reboots != 1 || !strings.Contains(out.String(), "Normal reboot request acknowledged") {
				t.Fatal(reboots, out.String())
			}
			if _, err := os.Stat(filepath.Join(root, "build")); !os.IsNotExist(err) {
				t.Fatal("unexpected image/package dependency", err)
			}
			if privateProgrammer != "" {
				if _, err := os.Stat(privateProgrammer); !os.IsNotExist(err) {
					t.Fatal("private programmer was not removed", err)
				}
			}
		})
	}
}

func TestBoardRebootOnlyProgrammerIsPinnedAndIndependent(t *testing.T) {
	root, source := boardRebootSourceFixture(t)
	private, cleanup, err := prepareBoardRebootProgrammer(root)
	if err != nil {
		t.Fatal(err)
	}
	defer cleanup()
	if private == source || strings.HasPrefix(private, root+string(filepath.Separator)) {
		t.Fatal("programmer was not snapshotted")
	}
	if err := os.WriteFile(source, []byte("changed"), 0600); err != nil {
		t.Fatal(err)
	}
	data, err := os.ReadFile(private)
	if err != nil || boardTestHash(data) != alcatelProgrammerSHA256 {
		t.Fatal("private programmer changed", err)
	}
	if _, _, err := prepareBoardRebootProgrammer(root); err == nil {
		t.Fatal("accepted modified programmer")
	}
}

func TestBoardRebootOnlyInvalidProgrammerNeverEnumerates(t *testing.T) {
	for _, kind := range []string{"missing", "wrong hash", "symlink"} {
		t.Run(kind, func(t *testing.T) {
			root, source := boardRebootSourceFixture(t)
			switch kind {
			case "missing":
				if err := os.Remove(source); err != nil {
					t.Fatal(err)
				}
			case "wrong hash":
				if err := os.WriteFile(source, []byte("wrong"), 0600); err != nil {
					t.Fatal(err)
				}
			case "symlink":
				if err := os.Rename(source, source+".original"); err != nil {
					t.Fatal(err)
				}
				if err := os.Symlink(source+".original", source); err != nil {
					t.Fatal(err)
				}
			}
			svc := boardServices{listQDL: func(context.Context) ([]qdl.DeviceInfo, error) {
				t.Fatal("USB enumeration before programmer check")
				return nil, nil
			}}
			o := boardOptions{board: "alcatel-pixi7", action: "reboot", reboot: true, device: "auto"}
			if err := executeBoardReboot(context.Background(), root, o, io.Discard, svc); err == nil {
				t.Fatal("accepted invalid programmer")
			}
		})
	}
}

// The same discovery contract applies to both transports. list returns IDs;
// the reboot callback runs only after unique selection, without a flash plan.
func boardRebootWaitFixture(board string, list func() ([]string, error), reboot func(string) error) func(context.Context, string) error {
	svc := boardServices{
		listMTK: func() ([]boardMTKDevice, error) {
			ids, err := list()
			out := make([]boardMTKDevice, len(ids))
			for i, id := range ids {
				out[i] = boardMTKDevice{id, "MTK", j36BROMProduct}
			}
			return out, err
		},
		listQDL: func(context.Context) ([]qdl.DeviceInfo, error) {
			ids, err := list()
			out := make([]qdl.DeviceInfo, len(ids))
			for i, id := range ids {
				out[i] = qdl.DeviceInfo{ID: id}
			}
			return out, err
		},
		rebootMTK: func(_ context.Context, d boardMTKDevice, _ io.Writer) error { return reboot(d.ID) },
		rebootQDL: func(_ context.Context, _ string, d qdl.DeviceInfo, _ io.Writer) error { return reboot(d.ID) },
	}
	return func(ctx context.Context, selector string) error {
		o := boardOptions{board: board, action: "reboot", reboot: true, device: selector}
		if board == "j36-ultra" {
			return waitAndRebootBoardMTK(ctx, o, io.Discard, svc)
		}
		return waitAndRebootBoardQualcomm(ctx, o, "no-image-or-package", io.Discard, svc)
	}
}

func TestBoardRebootOnlyWaitsForLateAttachmentAndOpenRace(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		t.Run(board, func(t *testing.T) {
			scans, calls := 0, 0
			wait := boardRebootWaitFixture(board, func() ([]string, error) {
				scans++
				if scans == 1 {
					return nil, nil
				}
				return []string{fmt.Sprint(scans)}, nil
			}, func(id string) error {
				calls++
				if calls == 1 {
					return errBoardConnectAgain
				}
				if id != "3" {
					t.Fatal(id)
				}
				return nil
			})
			ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
			defer cancel()
			if err := wait(ctx, "auto"); err != nil || scans != 3 || calls != 2 {
				t.Fatal(scans, calls, err)
			}
		})
	}
}

func TestBoardRebootOnlyNeverRetriesEstablishedOrUnconfirmedRequest(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		for _, failure := range []error{io.EOF, context.Canceled, &boardRebootOnlyUnconfirmedError{errBoardConnectAgain}} {
			t.Run(board+"/"+failure.Error(), func(t *testing.T) {
				scans, calls := 0, 0
				wait := boardRebootWaitFixture(board, func() ([]string, error) { scans++; return []string{"one"}, nil }, func(string) error { calls++; return failure })
				if err := wait(context.Background(), "auto"); !errors.Is(err, failure) || scans != 1 || calls != 1 {
					t.Fatal(scans, calls, err)
				}
			})
		}
	}
}

func TestBoardRebootOnlyCancelAmbiguityAndExplicitSelection(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		t.Run(board, func(t *testing.T) {
			ctx, cancel := context.WithCancel(context.Background())
			wait := boardRebootWaitFixture(board, func() ([]string, error) { cancel(); return []string{"one"}, nil }, func(string) error { t.Fatal("reset after cancellation"); return nil })
			if err := wait(ctx, "auto"); !errors.Is(err, context.Canceled) {
				t.Fatal(err)
			}
			wait = boardRebootWaitFixture(board, func() ([]string, error) { return []string{"one", "two"}, nil }, func(string) error { t.Fatal("ambiguous reset"); return nil })
			if err := wait(context.Background(), "auto"); err == nil {
				t.Fatal("accepted ambiguous devices")
			}
			ctx, cancel = context.WithCancel(context.Background())
			defer cancel()
			scans := 0
			wait = boardRebootWaitFixture(board, func() ([]string, error) {
				scans++
				if scans == 2 {
					cancel()
				}
				return []string{"replacement"}, nil
			}, func(string) error { t.Fatal("explicit ID replaced"); return nil })
			if err := wait(ctx, "selected"); !errors.Is(err, context.Canceled) || scans != 2 {
				t.Fatal(scans, err)
			}
		})
	}
}

func TestBoardRebootOnlyRejectsChangedIdentityAtSameAddress(t *testing.T) {
	for _, board := range []string{"j36-ultra", "alcatel-pixi7"} {
		t.Run(board, func(t *testing.T) {
			scans, calls := 0, 0
			svc := boardServices{
				listMTK: func() ([]boardMTKDevice, error) {
					scans++
					return []boardMTKDevice{{"same-address", fmt.Sprintf("descriptor-%d", scans), j36BROMProduct}}, nil
				},
				listQDL: func(context.Context) ([]qdl.DeviceInfo, error) {
					scans++
					return []qdl.DeviceInfo{{ID: "same-address", Serial: fmt.Sprintf("serial-%d", scans)}}, nil
				},
				rebootMTK: func(context.Context, boardMTKDevice, io.Writer) error { calls++; return errBoardConnectAgain },
				rebootQDL: func(context.Context, string, qdl.DeviceInfo, io.Writer) error { calls++; return errBoardConnectAgain },
			}
			o := boardOptions{board: board, action: "reboot", reboot: true, device: "auto"}
			var err error
			if board == "j36-ultra" {
				err = waitAndRebootBoardMTK(context.Background(), o, io.Discard, svc)
			} else {
				err = waitAndRebootBoardQualcomm(context.Background(), o, "no-package", io.Discard, svc)
			}
			if err == nil || scans != 2 || calls != 1 {
				t.Fatal(scans, calls, err)
			}
		})
	}
}
