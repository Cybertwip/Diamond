//go:build !android && !windows

// SPDX-License-Identifier: MPL-2.0
package main

import (
	"context"
	"diamond/hyper64/pool"
	"errors"
	"fmt"
	"os"
	"os/exec"
	"runtime"
	"strconv"
	"strings"
)

func hostBytes() uint64 {
	if runtime.GOOS == "darwin" {
		b, _ := exec.Command("sysctl", "-n", "hw.memsize").Output()
		n, _ := strconv.ParseUint(strings.TrimSpace(string(b)), 10, 64)
		return n
	}
	b, _ := os.ReadFile("/proc/meminfo")
	var kib uint64
	fmt.Sscanf(string(b), "MemTotal: %d kB", &kib)
	return kib << 10
}

// Zenity supplies native GTK dialogs. CLI and pool operations have no GUI dependency.
func gui() error {
	if _, err := exec.LookPath("zenity"); err != nil {
		return errors.New("install zenity for GTK dialogs or use --test or --run")
	}
	ask := func(a ...string) (string, bool) {
		b, err := exec.Command("zenity", append([]string{"--title=Hyper64", "--width=460"}, a...)...).Output()
		return strings.TrimSuffix(string(b), "\n"), err == nil
	}
	for {
		maxMB := min(1<<20, hostBytes()/pool.MiB)
		choice, ok := ask("--scale", "--text=RAM64   ·   CPU64   ·   VRAM64\nPhysical budget in MiB (16× logical maximum)", "--min-value=16", "--value=64", fmt.Sprint("--max-value=", maxMB))
		if !ok {
			return nil
		}
		mb, err := strconv.Atoi(choice)
		if err != nil {
			return err
		}
		mode, ok := ask("--list", fmt.Sprintf("--text=%d MiB physical  ·  %d MiB shared logical limit", mb, mb*pool.Factor), "--column=Action", "Launch program", "Exhaustion test")
		if !ok {
			continue
		}
		var args []string
		if mode == "Launch program" {
			path, ok := ask("--file-selection")
			if !ok {
				continue
			}
			line, ok := ask("--entry", "--text=Optional arguments (quote spaces)")
			if !ok {
				continue
			}
			extra, err := split(line)
			if err != nil {
				ask("--error", "--text="+err.Error())
				continue
			}
			args = append([]string{path}, extra...)
		}
		ctx, cancel := context.WithCancel(context.Background())
		d := exec.Command("zenity", "--progress", "--title=Hyper64", "--width=460", "--auto-close", "--text=Starting")
		in, err := d.StdinPipe()
		if err != nil {
			cancel()
			return err
		}
		if err = d.Start(); err != nil {
			cancel()
			return err
		}
		done := make(chan struct{})
		go func() { d.Wait(); cancel(); close(done) }()
		var status string
		err = run(ctx, mb, args, func(n int, s string) { status = s; fmt.Fprintf(in, "# %s\n%d\n", s, min(99, n)) })
		stopped := ctx.Err() != nil
		fmt.Fprintln(in, "100")
		in.Close()
		<-done
		if !stopped {
			if err != nil {
				ask("--error", "--no-markup", "--text="+err.Error())
			} else {
				ask("--info", "--text="+status)
			}
		}
	}
}
