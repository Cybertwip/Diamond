//go:build windows || darwin || android

package main

/*
#include <stdlib.h>
*/
import "C"
import (
	"os"
	"path/filepath"
	"runtime"
	"unsafe"
)

//export neoStart
func neoStart(dir *C.char) {
	root := ""
	if dir != nil {
		root = C.GoString(dir)
	} else if runtime.GOOS == "windows" {
		if cache, err := os.UserCacheDir(); err == nil {
			root = filepath.Join(cache, "NeoGeo", "Packages")
			if os.MkdirAll(root, 0700) != nil {
				root = ""
			}
		}
	}
	start(root)
}

//export neoPointer
func neoPointer(x, y C.int) { pointer(int(x), int(y)) }

//export neoKey
func neoKey(k C.int) { key(int(k)) }

//export neoDraw
func neoDraw(w, h C.int, dst unsafe.Pointer) C.int {
	if w < 1 || h < 1 || w > 8192 || h > 8192 || int64(w)*int64(h) > 18000000 || dst == nil {
		return 0
	}
	img := app.frame(int(w), int(h))
	if img == nil {
		return 0
	}
	out := unsafe.Slice((*byte)(dst), len(img.Pix))
	copy(out, img.Pix)
	if runtime.GOOS == "windows" {
		for i := 0; i < len(out); i += 4 {
			out[i], out[i+2] = out[i+2], out[i]
		}
	}
	return 1
}

//export neoAction
func neoAction() *C.char {
	select {
	case a := <-actions:
		return C.CString(a)
	default:
		return nil
	}
}
