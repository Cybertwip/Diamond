// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"strings"
	"testing"
)

func TestAppsVerityGeometry(t *testing.T) {
	if n, cap, err := appsVerityGeometry("129", "1056"); err != nil || n != 129 || cap != 1056 {
		t.Fatalf("geometry %d %d %v", n, cap, err)
	}
	for _, test := range [][2]string{{"129", "1055"}, {"1", "4096"}, {"524289", "4194304"}, {"002", "100"}, {"2", "99999999"}, {"2", "0"}} {
		if _, _, err := appsVerityGeometry(test[0], test[1]); err == nil {
			t.Fatalf("accepted invalid geometry %v", test)
		}
	}
}

func TestAppsVerityTableABI(t *testing.T) {
	root, salt := strings.Repeat("a", 64), strings.Repeat("b", 64)
	b, err := appsDMTable("179:25", 129, root, salt)
	if err != nil {
		t.Fatal(err)
	}
	u32 := func(at int) uint32 { return binary.LittleEndian.Uint32(b[at : at+4]) }
	if u32(0) != 4 || u32(12) != uint32(len(b)) || u32(16) != 312 || u32(20) != 1 || u32(28) != 1 {
		t.Fatal("wrong DM header")
	}
	spec := b[312:]
	if len(spec)%8 != 0 || binary.LittleEndian.Uint64(spec[8:16]) != 1032 || binary.LittleEndian.Uint32(spec[20:24]) != uint32(len(spec)) {
		t.Fatal("wrong target extent")
	}
	if string(spec[24:30]) != "verity" || strings.TrimRight(string(spec[40:]), "\x00") != "1 179:25 179:25 4096 4096 129 129 sha256 "+root+" "+salt {
		t.Fatal("wrong dm-verity target")
	}
	if _, err = appsDMTable("179:25 1 ignore_corruption", 129, root, salt); err == nil {
		t.Fatal("accepted extra table parameters")
	}
}
