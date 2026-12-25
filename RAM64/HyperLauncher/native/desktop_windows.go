// SPDX-License-Identifier: MPL-2.0
package main

import (
	"context"
	"diamond/hyper64/pool"
	"fmt"
	"runtime"
	"strconv"
	"syscall"
	"unsafe"
)

var user = syscall.NewLazyDLL("user32.dll")
var kernel = syscall.NewLazyDLL("kernel32.dll")

func call(name string, a ...uintptr) uintptr { r, _, _ := user.NewProc(name).Call(a...); return r }
func hostBytes() uint64 {
	var mem struct {
		size, load uint32
		total      uint64
		other      [6]uint64
	}
	mem.size = uint32(unsafe.Sizeof(mem))
	kernel.NewProc("GlobalMemoryStatusEx").Call(uintptr(unsafe.Pointer(&mem)))
	return mem.total
}
func gui() error {
	runtime.LockOSThread()
	defer runtime.UnlockOSThread()
	instance, _, _ := kernel.NewProc("GetModuleHandleW").Call(0)
	var cancel context.CancelFunc
	closing := false
	type update struct {
		message string
		done    bool
	}
	updates := make(chan update, 128)
	dialog := syscall.NewCallback(func(hwnd, msg, id, param uintptr) uintptr {
		get := func(ctrl uintptr) string {
			var b [32768]uint16
			call("GetDlgItemTextW", hwnd, ctrl, uintptr(unsafe.Pointer(&b[0])), uintptr(len(b)))
			return syscall.UTF16ToString(b[:])
		}
		set := func(ctrl uintptr, s string) {
			b, _ := syscall.UTF16PtrFromString(s)
			call("SetDlgItemTextW", hwnd, ctrl, uintptr(unsafe.Pointer(b)))
			runtime.KeepAlive(b)
		}
		enabled := func(active bool) {
			for _, n := range []uintptr{10, 11, 12, 13, 14, 15, 16} {
				var on uintptr
				if active == (n == 16) {
					on = 1
				}
				call("EnableWindow", call("GetDlgItem", hwnd, n), on)
			}
		}
		switch msg {
		case 0x110:
			set(10, "64")
			enabled(false)
			set(17, fmt.Sprintf("%d MiB installed. Enter 16 MiB or more.", hostBytes()/pool.MiB))
			call("SetTimer", hwnd, 1, 100, 0)
			return 1
		case 0x113:
			for {
				select {
				case u := <-updates:
					set(17, u.message)
					if u.done {
						cancel()
						cancel = nil
						if closing {
							call("EndDialog", hwnd, 0)
							return 1
						}
						enabled(false)
					}
				default:
					return 1
				}
			}
		case 0x10:
			if cancel != nil {
				closing = true
				cancel()
				return 1
			}
			call("EndDialog", hwnd, 0)
			return 1
		case 0x111:
			switch id & 65535 {
			case 2:
				call("PostMessageW", hwnd, 0x10, 0, 0)
			case 13:
				var path [32768]uint16
				var ofn struct {
					Size                                   uint32
					Owner, Instance, Filter, Custom        uintptr
					MaxCustom, Index                       uint32
					File                                   *uint16
					Max                                    uint32
					FileTitle                              uintptr
					MaxTitle                               uint32
					Initial, Title                         uintptr
					Flags                                  uint32
					Offset, ExtOffset                      uint16
					DefExt, Data, Hook, Template, Reserved uintptr
					Reserved32, FlagsEx                    uint32
				}
				ofn.Size = uint32(unsafe.Sizeof(ofn))
				ofn.Owner = hwnd
				ofn.File = &path[0]
				ofn.Max = uint32(len(path))
				ofn.Flags = 0x1008
				ok, _, _ := syscall.NewLazyDLL("comdlg32.dll").NewProc("GetOpenFileNameW").Call(uintptr(unsafe.Pointer(&ofn)))
				if ok != 0 {
					set(11, syscall.UTF16ToString(path[:]))
				}
			case 14, 15:
				if cancel != nil {
					return 1
				}
				mb, _ := strconv.Atoi(get(10))
				var args []string
				if id&65535 == 14 {
					extra, err := split(get(12))
					if err != nil {
						set(17, err.Error())
						return 1
					}
					args = append([]string{get(11)}, extra...)
				}
				var ctx context.Context
				ctx, cancel = context.WithCancel(context.Background())
				enabled(true)
				go func() {
					var last string
					err := run(ctx, mb, args, func(n int, s string) {
						last = fmt.Sprintf("%d%%  %s", n, s)
						select {
						case updates <- update{last, false}:
						default:
						}
					})
					if err != nil {
						last = err.Error()
					}
					updates <- update{last, true}
				}()
			case 16:
				if cancel != nil {
					cancel()
				}
			}
		}
		return 0
	})
	if call("DialogBoxParamW", instance, 101, 0, dialog, 0) == ^uintptr(0) {
		return fmt.Errorf("Hyper64 dialog could not open")
	}
	return nil
}
