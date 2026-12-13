// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Copyright (c) 2026, Cybertwip contributors.

// diamond-target is an initramfs helper for the Alcatel 9006W. Its normal commands
// only read bounded, named procfs/sysfs files. The separate, explicit edl
// command is compiled to a reboot syscall only for ARM32 Linux targets.
package main

import (
	"fmt"
	"io"
	"io/fs"
	"os"
	"path/filepath"
	"runtime"
)

const usage = `Usage: diamond-target status
       diamond-target poweroff
       diamond-target reboot
       diamond-target edl
       diamond-target reboot-edl
       diamond-target boot-keys
       diamond-target charger-wait
       diamond-target clock-set RFC3339
       diamond-target apps-verify ROOT RELEASE MANIFEST_SHA256
       diamond-target apps-verity-open DEVICE BLOCKS ROOT_HASH SALT SECTORS
       diamond-target apps-verity-close ROOT_HASH
       diamond-target --help

status      Read kernel, USB, framebuffer, input, backlight, power and RTC
            information from procfs/sysfs. No device nodes are opened.
poweroff    Stop Diamond services, sync filesystems, and request POWER_OFF.
            The kernel prepares PM8916 for shutdown before releasing PS_HOLD.
reboot      Stop Diamond services, sync filesystems, and request a normal restart.
            Neither command requests EDL or writes a download-mode marker.
edl         Sync filesystems and request the kernel's "edl" restart command.
            Requires ARM32 Linux, root, and a confirmed MSM8916 identity
            from the device tree or legacy SoC ID plus CPU hardware name.
            Mainline also requires the registered Diamond EDL handler;
            the inspected 3.10.49-gae251e7 stock kernel remains supported.
            Run this on the tablet, not on the computer running qdl.
reboot-edl  Compatibility alias for edl.

boot-keys   Internal early PID1 watcher: hold both native volume buttons for
            2 seconds, then release both, to request EDL once. Six-second
            detection window; unavailable input/readiness continues boot.

charger-wait Internal charger-mode PID1 watcher. Press and release the native
             power key to continue normal boot. No battery limits are changed.

clock-set   Set UTC from an explicit date/time and save against the PMIC RTC
            when persistent storage is available. Requires root on the tablet.

apps-verify Verify a staged read-only apps tree against boot-pinned SHA-256.
            Does not mount, execute, or modify the image.

With no command, print this help. No key watcher is started by help or status.
`

type dependencies struct {
	files           fs.FS
	identity        func() (uid, euid int)
	rebootSupported bool
	reboot          func() error
	shutdown        func(string) error
	readBlock       bootlogOpen
	bootKeys        func(io.Writer) error
	chargerWait     func(io.Writer) error
}

func runEntrypoint(name string, args []string, output io.Writer, deps dependencies) error {
	if filepath.Base(name) != "diamond-status" {
		return run(args, output, deps)
	}
	if len(args) == 1 && (args[0] == "--help" || args[0] == "-h" || args[0] == "help") {
		_, err := io.WriteString(output, diamondStatusUsage)
		return err
	}
	if len(args) != 0 {
		return fmt.Errorf("diamond-status accepts no device path or action; use diamond-status --help")
	}
	return printDiamondStatus(output, deps)
}

func run(args []string, output io.Writer, deps dependencies) error {
	if len(args) == 0 || (len(args) == 1 && (args[0] == "--help" || args[0] == "-h" || args[0] == "help")) {
		_, err := io.WriteString(output, usage)
		return err
	}
	if (len(args) == 6 && args[0] == "apps-verity-open") || (len(args) == 2 && args[0] == "apps-verity-close") {
		if !deps.rebootSupported {
			return fmt.Errorf("apps verity requires an ARM32 Linux target")
		}
		uid, euid := deps.identity()
		if uid != 0 || euid != 0 {
			return fmt.Errorf("apps verity requires root on the tablet")
		}
		if err := identifyBootKeyBoard(deps.files); err != nil {
			return err
		}
		if args[0] == "apps-verity-open" {
			return openAppsVerity(args[1], args[2], args[3], args[4], args[5], output)
		}
		return closeAppsVerity(args[1])
	}
	if len(args) == 4 && args[0] == "apps-verify" {
		return verifyAppsTree(args[1], args[2], args[3], output)
	}
	if len(args) == 2 && args[0] == "clock-set" {
		if !deps.rebootSupported {
			return fmt.Errorf("clock-set requires an ARM32 Linux target build")
		}
		uid, euid := deps.identity()
		if uid != 0 || euid != 0 {
			return fmt.Errorf("clock-set requires root on the tablet")
		}
		if err := identifyBootKeyBoard(deps.files); err != nil {
			return err
		}
		return setDeviceClock(args[1], output)
	}
	if len(args) != 1 {
		return fmt.Errorf("expected one command; use diamond-target --help")
	}
	switch args[0] {
	case "status":
		return printStatus(output, deps.files)
	case "modem-present":
		_, err := modemRemoteproc("/sys/class/remoteproc")
		return err
	case "layout-check":
		return printDeviceLayoutCheck(output, deps)
	case "boot-keys":
		if !deps.rebootSupported {
			return fmt.Errorf("boot keys require an ARM32 Linux target build")
		}
		uid, euid := deps.identity()
		if uid != 0 || euid != 0 {
			return fmt.Errorf("boot keys require root on the tablet")
		}
		if err := identifyBootKeyBoard(deps.files); err != nil {
			return err
		}
		if deps.bootKeys == nil {
			return fmt.Errorf("boot-key handler is unavailable")
		}
		return deps.bootKeys(output)
	case "charger-wait":
		if !deps.rebootSupported || deps.chargerWait == nil {
			return fmt.Errorf("charger mode requires an ARM32 Linux target build")
		}
		uid, euid := deps.identity()
		if uid != 0 || euid != 0 {
			return fmt.Errorf("charger mode requires root on the tablet")
		}
		if err := identifyBootKeyBoard(deps.files); err != nil {
			return err
		}
		return deps.chargerWait(output)
	case "services-start", "services-stop":
		if !deps.rebootSupported {
			return fmt.Errorf("device services require an ARM32 Linux target build")
		}
		uid, euid := deps.identity()
		if uid != 0 || euid != 0 {
			return fmt.Errorf("device services require root on the tablet")
		}
		if _, err := identifyMSM8916(deps.files); err != nil {
			return err
		}
		if args[0] == "services-stop" {
			return stopServices()
		}
		return startServices()
	case "poweroff", "reboot":
		if !deps.rebootSupported {
			return fmt.Errorf("%s is available only in an ARM32 Linux target build; this binary is %s/%s", args[0], runtime.GOOS, runtime.GOARCH)
		}
		uid, euid := deps.identity()
		if uid != 0 || euid != 0 {
			return fmt.Errorf("%s requires root on the tablet (uid=%d, euid=%d)", args[0], uid, euid)
		}
		evidence, err := identifyMSM8916(deps.files)
		if err != nil {
			return fmt.Errorf("%s refused: %w", args[0], err)
		}
		if args[0] == "poweroff" {
			if _, err := identifyPoweroffHandler(deps.files); err != nil {
				return err
			}
		}
		if _, err := fmt.Fprintf(output, "MSM8916 identity: %s\nStopping Diamond services and requesting %s.\n", evidence, args[0]); err != nil {
			return err
		}
		if deps.shutdown == nil {
			return fmt.Errorf("%s handler is unavailable", args[0])
		}
		if err := deps.shutdown(args[0]); err != nil {
			return fmt.Errorf("%s request failed: %w", args[0], err)
		}
		return nil
	case "edl", "reboot-edl":
		if !deps.rebootSupported {
			return fmt.Errorf("edl is available only in an ARM32 Linux target build; this binary is %s/%s", runtime.GOOS, runtime.GOARCH)
		}
		uid, euid := deps.identity()
		if uid != 0 || euid != 0 {
			return fmt.Errorf("edl requires root on the tablet (uid=%d, euid=%d)", uid, euid)
		}
		evidence, err := identifyMSM8916(deps.files)
		if err != nil {
			return err
		}
		handler, err := identifyEDLHandler(deps.files)
		if err != nil {
			return err
		}
		if _, err := fmt.Fprintf(output, "MSM8916 identity: %s\nEDL handler: %s\nSyncing filesystems and requesting the kernel's edl restart. USB will disconnect if the kernel accepts it.\n", evidence, handler); err != nil {
			return err
		}
		if err := deps.reboot(); err != nil {
			return fmt.Errorf("EDL restart request failed: %w", err)
		}
		return nil
	default:
		return fmt.Errorf("unknown command %q; use diamond-target --help", args[0])
	}
}

func main() {
	err := runEntrypoint(os.Args[0], os.Args[1:], os.Stdout, dependencies{
		files: os.DirFS("/"),
		identity: func() (int, int) {
			return os.Getuid(), os.Geteuid()
		},
		rebootSupported: targetCanReboot,
		reboot:          quiescedEDL,
		shutdown:        shutdownTarget,
		readBlock:       openBootlogBlock,
		bootKeys:        bootKeys,
		chargerWait:     chargerWait,
	})
	if err != nil {
		fmt.Fprintln(os.Stderr, "diamond-target:", err)
		os.Exit(1)
	}
}
