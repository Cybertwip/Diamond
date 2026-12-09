// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"os/signal"
	"path/filepath"
	"strconv"
	"strings"

	"powerengine/deployment/internal/qdlcli"
)

// These two private adapters are used only by capture-device.py. Their fixed
// Alcatel profile cannot reach program, erase, patch, reset, arbitrary loaders,
// other LUNs, or the legacy general-purpose command line.
func runBoardCapture(args []string, in io.Reader, out, stderr io.Writer) error {
	ctx, cancel := signal.NotifyContext(context.Background(), os.Interrupt)
	defer cancel()
	if len(args) == 0 {
		return errors.New("missing private capture operation")
	}
	if args[0] == "_capture-pixi7-log" {
		return runPixi7LogCapture(ctx, args[1:], out)
	}
	if args[0] == "_capture-list" {
		if len(args) > 2 || (len(args) == 2 && args[1] != "--json") {
			return errors.New("invalid private capture-list options")
		}
		return qdlcli.List(ctx, out, len(args) == 2)
	}
	if args[0] != "_capture-read" {
		return errors.New("unknown private capture operation")
	}
	options, err := captureReadOptions(args[1:])
	if err != nil {
		return err
	}
	root, err := findBoardRoot()
	if err != nil {
		return err
	}
	programmer, err := boardProgrammer(root)
	if err != nil {
		return err
	}
	command := []string{"read", "-device", options["device"], "-storage", "emmc", "-sector-size", "512", "-physical-partition", "0", "-max-payload", "8192", "-timeout", "30s", "-wait", "5s", "-start-sector", options["start-sector"], "-num-sectors", options["num-sectors"], "-output", options["output"]}
	if options["resident"] == "true" {
		command = append(command, "-firehose")
	} else {
		command = append(command, "-programmer", programmer)
	}
	if options["direct"] == "true" {
		command = append(command, "-read-mode", "direct")
	} else {
		command = append(command, "-read-mode", "standard")
	}
	return qdlcli.Run(ctx, command, in, out, stderr)
}

func captureReadOptions(args []string) (map[string]string, error) {
	result := map[string]string{}
	for i := 0; i < len(args); i++ {
		name, _, hasValue := strings.Cut(strings.TrimPrefix(args[i], "--"), "=")
		if !strings.HasPrefix(args[i], "--") || hasValue {
			return nil, errors.New("invalid private capture option")
		}
		if _, exists := result[name]; exists {
			return nil, fmt.Errorf("duplicate private capture option %s", name)
		}
		switch name {
		case "resident", "direct":
			result[name] = "true"
		case "device", "start-sector", "num-sectors", "output":
			i++
			if i == len(args) || strings.TrimSpace(args[i]) == "" || strings.HasPrefix(args[i], "--") {
				return nil, fmt.Errorf("missing private capture value for %s", name)
			}
			result[name] = args[i]
		default:
			return nil, fmt.Errorf("unsupported private capture option %s", name)
		}
	}
	for _, name := range []string{"device", "start-sector", "num-sectors", "output"} {
		if result[name] == "" {
			return nil, fmt.Errorf("missing private capture option %s", name)
		}
	}
	if !strings.HasPrefix(result["device"], "usb:") {
		return nil, errors.New("capture needs the explicit USB ID from flash list alcatel-pixi7")
	}
	start, err := parseBoardUint(result["start-sector"], "start-sector")
	if err != nil {
		return nil, err
	}
	count, err := parseBoardUint(result["num-sectors"], "num-sectors")
	if err != nil {
		return nil, err
	}
	if count == 0 || count > 256*1024*1024/512 || start > ^uint64(0)-count {
		return nil, errors.New("private capture range must be nonempty and at most 256 MiB")
	}
	result["start-sector"] = strconv.FormatUint(start, 10)
	result["num-sectors"] = strconv.FormatUint(count, 10)
	return result, nil
}

func boardProgrammer(root string) (string, error) {
	path := filepath.Join(root, "device/alcatel-9006w/firehose/prog_firehose.mbn")
	digest, _, err := hashBoardFile(path, 16*1024*1024)
	if err != nil {
		return "", err
	}
	if digest != alcatelProgrammerSHA256 {
		return "", errors.New("the Alcatel OEM programmer differs from the recorded board profile")
	}
	return path, nil
}
