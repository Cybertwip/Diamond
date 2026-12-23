// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"encoding/binary"
	"testing"
)

func TestRAM64Actions(t *testing.T) {
	for _, name := range []string{"dram", "ram64"} {
		path := "/images/" + name + ".img"
		for _, args := range [][]string{nil, {"--package", "/images"}, {"--package", "/images", "--image", path}} {
			if _, err := parseBoardOptions(append([]string{"j36-ultra", name}, args...)); err == nil {
				t.Fatalf("accepted invalid %s source %v", name, args)
			}
		}
		o, err := parseBoardOptions([]string{"j36-ultra", name, "--yes", "--reboot", "--dry-run", "--no-pre-read", "--image", path})
		if err != nil || o.action != "diamond" || o.worker != name || !o.yes || !o.reboot || !o.dryRun || !o.noPreRead || !o.verifyWrite() || o.imagePath != path || o.packageDir != "" {
			t.Fatalf("bad %s options: %+v %v", name, o, err)
		}
		if _, err := parseBoardOptions([]string{"alcatel-pixi7", name, "--image", path}); err == nil {
			t.Fatal("accepted non-J36 target")
		}
	}
}
func TestRAM64Layout(t *testing.T) {
	image := make([]byte, 6144)
	put := func(i int, v uint32) { binary.LittleEndian.PutUint32(image[i:], v) }
	copy(image, "ANDROID!")
	put(8, 600)
	put(12, 0x80008000)
	put(16, 1024)
	put(20, 0x84000000)
	put(32, 0x80000100)
	put(36, 2048)
	copy(image[48:], "j36-ultra")
	copy(image[64:], "rdinit=/init ram64")
	put(2048, 0x58881688)
	put(2052, 88)
	copy(image[2056:], "KERNEL")
	put(4096, 0x58881688)
	put(4100, 512)
	copy(image[4104:], "ROOTFS")
	copy(image[2572:], "R64HYP16")
	put(2596, 0x016f2818)
	put(2604, 88)
	copy(image[2608:], "RAM64v1\x01")
	put(2616, 1061027840)
	copy(image[2620:], "CDC1PK01SMP2")
	if err := validateRAM64(image, "dram"); err != nil {
		t.Fatal(err)
	}
	if validateRAM64(image, "ram64") == nil {
		t.Fatal("wrong worker accepted")
	}
	for _, idx := range []int{8, 12, 16, 20, 32, 36, 48, 64, 2048, 2572, 2616, 2624, 4104} {
		image[idx] ^= 1
		if validateRAM64(image, "dram") == nil {
			t.Fatalf("accepted mutation at %d", idx)
		}
		image[idx] ^= 1
	}
	for i := range image {
		if validateRAM64(image[:i], "dram") == nil {
			t.Fatalf("accepted truncated image at %d", i)
		}
	}
}
