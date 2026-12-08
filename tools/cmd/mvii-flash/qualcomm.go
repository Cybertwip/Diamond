package main

import (
	"context"
	"fmt"
	"os"
	"os/signal"
	"strings"
	"time"

	"powerengine/deployment/internal/qdl"
	"powerengine/deployment/internal/qdlcli"
)

// routeQualcomm runs before any MTK image discovery or serial handshake. A
// Qualcomm invocation can never fall through to the MT6592 SRAM payload path.
func routeQualcomm(args []string) (bool, error) {
	if !isQualcommInvocation(args) {
		return false, nil
	}
	if len(args) > 0 && args[0] == "qdl" {
		args = args[1:]
	}
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt)
	defer cancel()
	return true, qdlcli.Run(ctx, args, os.Stdin, os.Stdout, os.Stderr)
}

func argumentValue(args []string, name string) (string, bool) {
	var result string
	found := false
	for i, a := range args {
		if a == "--" {
			break
		}
		key, value, equals := strings.Cut(strings.TrimLeft(a, "-"), "=")
		if strings.HasPrefix(a, "-") && key == name {
			found = true
			if equals {
				result = value
			} else if i+1 < len(args) {
				result = args[i+1]
			} else {
				result = ""
			}
		}
	}
	return result, found
}

func isQualcommInvocation(args []string) bool {
	if len(args) > 0 && args[0] == "qdl" {
		return true
	}
	backend, _ := argumentValue(args, "backend")
	backend = strings.ToLower(backend)
	switch backend {
	case "qdl", "qualcomm", "qualcomm-edl", "edl", "usb":
		return true
	}
	// Qualcomm-only options also select this backend in auto mode. Passing them
	// to an incompatible explicit backend is rejected by qdlcli's parser.
	for _, name := range []string{"programmer", "rawprogram", "patch", "firehose"} {
		if hasFlag(args, name) {
			return true
		}
	}
	if target, ok := argumentValue(args, "target"); ok && backend != "fastboot" {
		switch strings.ToLower(target) {
		case "qualcomm", "alcatel-9006w", "9006w":
			return true
		}
	}
	return false
}

func listQualcommDevices() {
	fmt.Println("qualcomm-edl: native Go Sahara/Firehose (-backend qdl)")
	ctx, cancel := context.WithTimeout(context.Background(), 3*time.Second)
	defer cancel()
	if err := qdlcli.List(ctx, os.Stdout, false); err != nil {
		fmt.Printf("  %v\n", err)
	}
}

// guardAutoQualcomm prevents a default/auto invocation from treating an EDL
// device as a MediaTek serial port. Explicit MTK operations are left alone.
func guardAutoQualcomm(cfg config) error {
	if !qdl.USBAvailable() || (cfg.backend != "" && !strings.EqualFold(cfg.backend, "auto")) {
		return nil
	}
	if cfg.device != "" && cfg.device != "auto" {
		return nil // an explicit path is a legacy MTK/raw-block request
	}
	if cfg.mtkFeedPayload != "" || cfg.daLoader != "" || cfg.mtkFlashScatter != "" || cfg.dbgConsole || cfg.dbgRun != "" || cfg.bootFlag != "" {
		return nil
	}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	devices, err := qdl.ListDevices(ctx)
	if err != nil {
		return fmt.Errorf("Qualcomm discovery failed: %w; specify an explicit backend for another device", err)
	}
	if len(devices) > 0 {
		return fmt.Errorf("detected Qualcomm EDL device %s; use -backend qdl -programmer <matching-OEM-loader> -rawprogram <verified-layout.xml> (or qdl -h)", devices[0].ID)
	}
	return nil
}

func flashAlcatelFastboot(cfg config) error {
	if !strings.EqualFold(cfg.backend, "fastboot") {
		return fmt.Errorf("Alcatel 9006W requires -backend qdl or -backend fastboot")
	}
	if cfg.image == "" || !cfg.partitionExplicit {
		return fmt.Errorf("Alcatel fastboot requires explicit -image and -partition; J36 default images are never selected")
	}
	if cfg.mtkFeedPayload != "" || cfg.daLoader != "" || cfg.mtkFlashScatter != "" || cfg.rawOffset != "" || cfg.rawLength != "" {
		return fmt.Errorf("Alcatel fastboot does not accept MTK payloads, scatter, or raw offsets")
	}
	cfg.prepare = false
	path, err := resolveImage(cfg)
	if err != nil {
		return err
	}
	info, err := os.Stat(path)
	if err != nil {
		return err
	}
	if !info.Mode().IsRegular() || info.Size() == 0 {
		return fmt.Errorf("flash image must be a nonempty regular file: %s", path)
	}
	fmt.Printf("Alcatel 9006W fastboot image: %s (%d bytes), partition: %s\n", path, info.Size(), cfg.partition)
	return flashWithFastboot(cfg, path)
}
