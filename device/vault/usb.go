// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"fmt"
	"os"
	"syscall"
	"time"
)

const gadget = "/sys/kernel/config/usb_gadget/diamond-vault"
const ready = "/run/diamond-vault-ready"

func usb(ctx context.Context, s store, input <-chan []byte) {
	if err := os.WriteFile(ready, []byte("1"), 0600); err != nil {
		return
	}
	defer os.Remove(ready)
	tick := time.NewTicker(250 * time.Millisecond)
	defer tick.Stop()
	for {
		select {
		case <-ctx.Done():
			return
		case <-tick.C:
			udc := state(gadget + "/UDC")
			if udc == "" {
				continue
			}
			attached := func() bool {
				if state(gadget+"/UDC") != udc {
					return false
				}
				st := state("/sys/class/udc/" + udc + "/state")
				return st == "configured" || st == "suspended"
			}
			if !attached() {
				continue
			}
			f, e := os.OpenFile("/dev/hidg0", os.O_RDWR|syscall.O_NONBLOCK|syscall.O_NOFOLLOW, 0)
			if e != nil {
				continue
			}
			if fi, e := f.Stat(); e != nil || fi.Mode()&os.ModeCharDevice == 0 {
				f.Close()
				continue
			}
			serve(ctx, s, f, input, attached, func(line string) { fmt.Println(line) })
		}
	}
}
