// SPDX-License-Identifier: MPL-2.0
package main

/*
#cgo LDFLAGS: -landroid
#include <stdlib.h>
#include "screen.h"
*/
import "C"

import (
	"context"
	"fmt"
	"github.com/grandcat/zeroconf"
	"net"
	"runtime"
	"strconv"
	"strings"
	"sync"
	"time"
	"unsafe"

	"diamond/hyper64/pool"
	"diamond/ram64/lan"
)

// NativeActivity callbacks run on Android's main looper. The worker and
// exhaustion test continue on their own goroutines without holding UI locks.
var view = struct {
	sync.Mutex
	mb, cpus int
	status   string
	stop     context.CancelFunc
}{mb: 64, cpus: 1}

var stopBeacon context.CancelFunc

//export Hyper64Configure
func Hyper64Configure(cpus, mb C.int) {
	if stopBeacon != nil {
		stopBeacon()
		stopBeacon = nil
	}
	limits := lan.Limits{CPUs: int(cpus), MiB: int(mb)}
	worker.Configure(limits)
	if !limits.Valid() {
		return
	}
	ctx, stop := context.WithCancel(context.Background())
	stopBeacon = stop
	go func() {
		// DNS-SD and the unicast/broadcast beacon work independently.
		for ctx.Err() == nil {
			browse, cancel := context.WithTimeout(ctx, 15*time.Second)
			if worker.Snapshot().Peer == "" {
				resolver, err := zeroconf.NewResolver(zeroconf.SelectIPTraffic(zeroconf.IPv4))
				entries := make(chan *zeroconf.ServiceEntry, 32)
				if err == nil && resolver.Browse(browse, "_power-ram64._tcp", "local.", entries) == nil {
				scan:
					for {
						select {
						case <-browse.Done():
							break scan
						case e, ok := <-entries:
							if !ok || browse.Err() != nil {
								break scan
							}
							for _, ip := range e.AddrIPv4 {
								worker.Found(ip.String(), e.Port)
							}
						}
					}
				}
			}
			<-browse.Done()
			cancel()
		}
	}()
	go func() {
		const prefix = "Power Intelligence RAM64/1 "
		socket, err := net.ListenUDP("udp4", &net.UDPAddr{Port: 47664})
		if err != nil {
			return
		}
		defer socket.Close()
		closeSocket := context.AfterFunc(ctx, func() { socket.Close() })
		defer closeSocket()
		var packet [64]byte
		for {
			n, from, err := socket.ReadFromUDP(packet[:])
			if err != nil || ctx.Err() != nil {
				return
			}
			s, ok := strings.CutPrefix(string(packet[:n]), prefix)
			if !ok || len(s) < 4 || len(s) > 5 {
				continue
			}
			if port, e := strconv.ParseUint(s, 10, 16); e == nil {
				worker.Found(from.IP.String(), int(port))
			}
		}
	}()
}

func test(ctx context.Context, mb int) {
	err := pool.New(mb).Exhaust(ctx, func(percent int, s string) {
		view.Lock()
		defer view.Unlock()
		view.status = fmt.Sprintf("%d%%  %s", percent, s)
	})
	view.Lock()
	if err != nil {
		view.status = err.Error()
	} else {
		view.status = fmt.Sprintf("Verified %d MiB across all three pools", mb*pool.Factor)
	}
	view.stop = nil
	view.Unlock()
	runtime.GC()
}

//export Hyper64Screen
func Hyper64Screen(screen *C.Hyper64Frame, action C.int, host C.int) {
	view.Lock()
	defer view.Unlock()
	state := worker.Snapshot()
	maxCPU := min(runtime.NumCPU(), 32)
	maxMB := max(16, min(int(host), 1<<20))
	view.mb = min(view.mb, maxMB)
	if action == -1 && view.stop != nil {
		view.stop()
	}
	if view.stop == nil {
		switch action {
		case 1:
			if state.Running {
				break
			}
			view.mb = max(16, view.mb/2)
			view.status = ""
		case 2:
			if state.Running {
				break
			}
			view.mb = min(maxMB, view.mb*2)
			view.status = ""
		case 3:
			if state.Running {
				view.status = "Stop sharing before running the test"
				break
			}
			if view.mb <= min(4096, maxMB/2) {
				ctx, cancel := context.WithCancel(context.Background())
				view.stop = cancel
				go test(ctx, view.mb)
			} else {
				view.status = "Select a smaller budget for the phone test"
			}
		case 4:
			screen.launch = C.int(view.mb)
		case 5:
			if !state.Running {
				view.cpus = max(1, view.cpus-1)
			}
		case 6:
			if !state.Running {
				view.cpus = min(maxCPU, view.cpus+1)
			}
		case 7:
			if state.Running {
				screen.cpus = -1
			} else {
				screen.cpus = C.int(view.cpus)
				screen.mib = C.int(max(4*view.cpus, min(1024, view.mb)))
			}
		case 8:
			view.status = "Android did not allow this action"
		}
	} else if action == 3 {
		view.stop()
	}
	text := func(i int, s string) {
		b := unsafe.Slice((*byte)(unsafe.Pointer(&screen.lines[i][0])), 128)
		clear(b)
		copy(b, s)
	}
	text(0, fmt.Sprintf("%d MiB installed", host))
	text(1, fmt.Sprintf("%d MiB physical", view.mb))
	text(2, fmt.Sprintf("%d MiB shared maximum (16x)", view.mb*pool.Factor))
	text(3, "Exhaustion test")
	if view.stop != nil {
		text(3, "Stop test")
	}
	text(4, view.status)
	text(5, fmt.Sprintf("%d CPU   /   %d MiB", view.cpus, max(view.cpus*4, min(1024, view.mb))))
	text(6, "Start LAN sharing")
	if state.Running {
		text(6, "Stop sharing")
		if state.Peer == "" {
			text(7, "Looking for Conquest on your LAN")
		} else {
			text(7, fmt.Sprintf("%s   /   %d jobs", state.Peer, state.Total))
		}
	} else {
		text(7, "Share bounded compute with Conquest")
	}
	for i, v := range state.Samples {
		screen.samples[i] = C.ulonglong(v)
	}
}
