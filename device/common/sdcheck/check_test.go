// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package sdcheck

import (
	"bytes"
	"os"
	"testing"
	"time"
)

func fixture(t *testing.T) (string, string) {
	t.Helper()
	dir := t.TempDir()
	path := dir + "/card"
	var image [2048]byte
	image[1080], image[1081] = 0x53, 0xef
	if err := os.WriteFile(path, image[:], 0600); err != nil {
		t.Fatal(err)
	}
	return dir, path
}

func checker(t *testing.T, dir, action string) {
	t.Helper()
	const script = `#!/bin/sh
test "$#" = 5 && test "$1" = --library-path && test "$3" = "$2/e2fsck" &&
    test "$4" = -fn && test "$5" = /proc/self/fd/3 || exit 8
if (printf x >&3) 2>/dev/null; then exit 8; fi
test "$(wc -c <&3)" -eq 2048 || exit 8
`
	if err := os.WriteFile(dir+"/ld-linux-armhf.so.3", []byte(script+action+"\n"), 0700); err != nil {
		t.Fatal(err)
	}
}

func check(t *testing.T, g *Guard, dir, path string) error {
	t.Helper()
	if err := g.Check(path, dir); err != ErrChecking {
		t.Fatalf("expected asynchronous check, got %v", err)
	}
	end := time.Now().Add(5 * time.Second)
	for time.Now().Before(end) {
		if err := g.Check(path, dir); err != ErrChecking {
			return err
		}
		time.Sleep(time.Millisecond)
	}
	t.Fatal("check did not finish")
	return nil
}

func TestReadOnlyCheck(t *testing.T) {
	var g Guard
	defer g.Reset()
	dir, path := fixture(t)
	before, _ := os.ReadFile(path)
	checker(t, dir, "exit 0")
	if err := check(t, &g, dir, path); err != nil {
		t.Fatal(err)
	}
	after, err := os.ReadFile(path)
	if err != nil || !bytes.Equal(before, after) {
		t.Fatal("check modified the card")
	}
	checker(t, dir, "exit 4")
	if err := g.Check(path, dir); err != nil {
		t.Fatalf("repeated scan on transition from read-only to writable: %v", err)
	}
	after[1128]++ // different filesystem UUID at the same path
	if err := os.WriteFile(path, after, 0600); err != nil {
		t.Fatal(err)
	}
	if err := check(t, &g, dir, path); err != ErrRepair {
		t.Fatalf("accepted a changed filesystem: %v", err)
	}
	if err := g.Check(path, dir); err != ErrRepair {
		t.Fatalf("failed check retried on poll: %v", err)
	}
	g.Reset()
	checker(t, dir, "exit 1")
	if err := check(t, &g, dir, path); err != ErrUnavailable {
		t.Fatalf("accepted nonzero result: %v", err)
	}
}

func TestRemovalCancelsScan(t *testing.T) {
	var g Guard
	defer g.Reset()
	dir, path := fixture(t)
	checker(t, dir, "exec sleep 30")
	if err := g.Check(path, dir); err != ErrChecking {
		t.Fatal(err)
	}
	done := g.done
	g.Reset()
	select {
	case err := <-done:
		if err == nil {
			t.Fatal("unexpected success on removal")
		}
	case <-time.After(5 * time.Second):
		t.Fatal("checker left running")
	}
	checker(t, dir, "exit 0")
	if err := check(t, &g, dir, path); err != nil {
		t.Fatal(err)
	}
}
