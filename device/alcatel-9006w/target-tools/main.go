// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Copyright (c) 2026, Cybertwip contributors.

// mixos-target is an initramfs helper for the Alcatel 9006W. Its normal commands
// only read bounded, named procfs/sysfs files. The separate, explicit reboot-edl
// command is compiled to a reboot syscall only for ARM32 Linux targets.
package main

import (
	"fmt"
	"io"
	"io/fs"
	"os"
	"runtime"
)

const usage = `Usage: mixos-target status
       mixos-target reboot-edl
       mixos-target --help

status      Read kernel, USB, framebuffer, input, backlight, power and RTC
            information from procfs/sysfs. No device nodes are opened.
reboot-edl  Explicitly request the kernel's "edl" restart command. Requires
            ARM32 Linux, root, and a device tree identifying qcom,msm8916.
            Run this on the tablet, not on the computer running qdl.

With no command, print this help. Nothing reboots automatically.
`

type dependencies struct {
	files           fs.FS
	identity        func() (uid, euid int)
	rebootSupported bool
	reboot          func() error
}

func run(args []string, output io.Writer, deps dependencies) error {
	if len(args) == 0 || (len(args) == 1 && (args[0] == "--help" || args[0] == "-h" || args[0] == "help")) {
		_, err := io.WriteString(output, usage)
		return err
	}
	if len(args) != 1 {
		return fmt.Errorf("expected one command; use mixos-target --help")
	}
	switch args[0] {
	case "status":
		return printStatus(output, deps.files)
	case "reboot-edl":
		if !deps.rebootSupported {
			return fmt.Errorf("reboot-edl is available only in an ARM32 Linux target build; this binary is %s/%s", runtime.GOOS, runtime.GOARCH)
		}
		uid, euid := deps.identity()
		if uid != 0 || euid != 0 {
			return fmt.Errorf("reboot-edl requires root on the tablet (uid=%d, euid=%d)", uid, euid)
		}
		if err := requireMSM8916(deps.files); err != nil {
			return err
		}
		if _, err := io.WriteString(output, "Requesting the kernel's edl restart. USB will disconnect if the kernel accepts it.\n"); err != nil {
			return err
		}
		if err := deps.reboot(); err != nil {
			return fmt.Errorf("EDL restart request failed: %w", err)
		}
		return nil
	default:
		return fmt.Errorf("unknown command %q; use mixos-target --help", args[0])
	}
}

func main() {
	err := run(os.Args[1:], os.Stdout, dependencies{
		files: os.DirFS("/"),
		identity: func() (int, int) {
			return os.Getuid(), os.Geteuid()
		},
		rebootSupported: targetCanReboot,
		reboot:          rebootEDL,
	})
	if err != nil {
		fmt.Fprintln(os.Stderr, "mixos-target:", err)
		os.Exit(1)
	}
}
