// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"strings"
	"time"

	"powerengine/deployment/internal/qdl"
)

const boardDiscoveryInterval = 100 * time.Millisecond

var errBoardDeviceAbsent = errors.New("no matching download interface")

// Only code which has not started a storage operation may return this marker.
// In particular, a generic transfer timeout/error must never trigger a replay.
var errBoardConnectAgain = errors.New("download device disappeared before a session was established")

func boardPoll(ctx context.Context) error {
	timer := time.NewTimer(boardDiscoveryInterval)
	defer timer.Stop()
	select {
	case <-ctx.Done():
		return ctx.Err()
	case <-timer.C:
		return nil
	}
}

func printBoardWaiting(out io.Writer, board, selector string) {
	mode := "J36 BROM download mode"
	if board == "alcatel-pixi7" {
		mode = "Qualcomm EDL"
	}
	if selector == "" || selector == "auto" {
		fmt.Fprintf(out, "Waiting for %s; connect one device when ready. Ctrl+C cancels.\n", mode)
	} else {
		fmt.Fprintf(out, "Waiting for %s device %s. Ctrl+C cancels.\n", mode, selector)
	}
}

// Device listing also serves diagnostic and reboot commands. Only the
// board writer requires BROM. Filter the product before counting candidates.
func boardBROM(devices []boardMTKDevice, selector string) (boardMTKDevice, int) {
	var match boardMTKDevice
	count := 0
	for _, d := range devices {
		if d.Product != j36BROMProduct || (selector != "" && selector != "auto" && d.ID != selector) {
			continue
		}
		match = d
		count++
	}
	return match, count
}

func waitBoardMTKSession(ctx context.Context, cfg config, payload mtkFeedPayloadImage, out io.Writer, svc boardServices) (*mtkSerialClient, mtkFeedHello, func(), error) {
	fail := func(err error) (*mtkSerialClient, mtkFeedHello, func(), error) {
		return nil, mtkFeedHello{}, func() {}, err
	}
	printBoardWaiting(out, "j36-ultra", cfg.device)
	seen := map[string]boardMTKDevice{}
	ambiguous := false
	for {
		if err := ctx.Err(); err != nil {
			return fail(err)
		}
		devices, err := svc.listMTK()
		if err != nil {
			return fail(err)
		}
		device, count := boardBROM(devices, cfg.device)
		if count > 1 && !ambiguous {
			fmt.Fprintln(out, "Multiple J36 boards in BROM. Waiting for exactly one. Ctrl+C cancels.")
		}
		ambiguous = count > 1
		if count == 1 {
			if previous, ok := seen[device.ID]; ok && previous != device {
				return fail(errors.New("selected J36 USB identity changed; reconnect and confirm again"))
			}
			seen[device.ID] = device
			selected := cfg
			selected.device = device.ID
			client, hello, stop, err := svc.connectMTK(ctx, selected, payload, device)
			if err == nil {
				if client.device != "" {
					device.ID = client.device // the USB address may change at high-speed negotiation
				}
				fmt.Fprintf(out, "Device: %s\n", device.ID)
				return client, hello, stop, nil
			}
			if ctx.Err() != nil {
				return fail(ctx.Err())
			}
			if !errors.Is(err, errBoardConnectAgain) {
				return fail(err)
			}
		}
		if err := boardPoll(ctx); err != nil {
			return fail(err)
		}
	}
}

// A full install owns the resident loader from the first live layout
// check through the final FINISH. Never rediscover a device between images.
type boardMTKSession struct {
	client *mtkSerialClient
	hello  mtkFeedHello
	stop   func()
	seq    uint32
}

func (s *boardMTKSession) close() {
	if s.client != nil {
		s.stop()
		_ = s.client.port.Close()
		s.client = nil
	}
}

func writeBoardMTK(ctx context.Context, plans []*boardFlashPlan, out io.Writer, svc boardServices) error {
	var session boardMTKSession
	defer session.close()
	for _, plan := range plans {
		if err := ctx.Err(); err != nil {
			return err
		}
		cfg := plan.mtkConfig(plan.options.device)
		cfg.mtkBoardContext = ctx
		if len(plans) > 1 {
			cfg.mtkBoardSession = &session
		}
		if plan.options.action == "splash" {
			cfg.mtkBeforeBoardWrite = func(client *mtkSerialClient, seq uint32) (uint32, error) {
				// Refuse an incompatible apps layout before touching LK.
				for _, other := range plans {
					if other.options.action == "apps" {
						var err error
						seq, err = verifyAppsSlot(client, seq)
						if err == nil && other.expandedJ36Apps() {
							seq, err = verifyDiamondAppsExtent(client, seq)
						}
						if err != nil {
							return seq, err
						}
					}
				}
				return prepareJ36SplashWrite(ctx, plan, client, seq, out)
			}
		}
		// The backend prepares the payload and image before pinning a
		// transient BROM interface. Only the first image may open it.
		cfg.mtkSessionConnect = func(cfg config, payload mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
			return waitBoardMTKSession(ctx, cfg, payload, out, svc)
		}
		if err := svc.writeMTK(cfg, plan.image, plan.imageInfo); err != nil {
			return fmt.Errorf("%s: %w", plan.options.action, err)
		}
	}
	return nil
}

func waitAndWriteBoardQualcomm(ctx context.Context, plans []*boardFlashPlan, out io.Writer, svc boardServices) error {
	plan := plans[0]
	printBoardWaiting(out, "alcatel-pixi7", plan.options.device)
	seen := map[string]qdl.DeviceInfo{}
	for {
		if err := ctx.Err(); err != nil {
			return err
		}
		devices, err := svc.listQDL(ctx)
		if err != nil {
			return err
		}
		device, err := qdl.SelectDevice(devices, plan.options.device)
		if err != nil && !errors.Is(err, qdl.ErrDeviceNotFound) {
			return err
		}
		if err == nil {
			if previous, ok := seen[device.ID]; ok && previous != device {
				return fmt.Errorf("%w: %s", qdl.ErrDeviceChanged, device.ID)
			}
			seen[device.ID] = device
			err = svc.writeQDL(ctx, plans, device, out)
			var rebootErr *boardRebootUnconfirmedError
			if errors.As(err, &rebootErr) {
				return err
			}
			if ctx.Err() != nil {
				return ctx.Err()
			}
			if !errors.Is(err, errBoardConnectAgain) {
				return err
			}
		}
		if err := boardPoll(ctx); err != nil {
			return err
		}
	}
}

// This is one connection attempt, not a second discovery/recovery loop. It
// preserves the normal board no-reset policy and starts no storage writes.
// The outer wait may follow a new bus address only when selection is automatic.
func connectBoardMTKSession(ctx context.Context, cfg config, payload mtkFeedPayloadImage, device boardMTKDevice) (*mtkSerialClient, mtkFeedHello, func(), error) {
	fail := func(err error) (*mtkSerialClient, mtkFeedHello, func(), error) {
		return nil, mtkFeedHello{}, func() {}, err
	}
	if err := ctx.Err(); err != nil {
		return fail(err)
	}
	port, err := openBoardMTKPort(ctx, device)
	if err != nil {
		return fail(err)
	}
	client := &mtkSerialClient{port: port, device: device.ID, feedNoReset: true, feedQuiet: true,
		commandTimeout: envDuration("MVII_MTK_SERIAL_TIMEOUT", mtkSerialCommandTimeout),
		writeTimeout:   envDuration("MVII_MTK_SERIAL_WRITE_TIMEOUT", envDuration("MVII_MTK_USB_WRITE_TIMEOUT", mtkSerialWriteTimeout))}
	keep := false
	defer func() {
		if !keep {
			_ = port.Close()
		}
	}()
	if j36LinkOf(port).loader {
		// This USB revision only speaks M7F1. Never send a BROM handshake.
		hello, ready, err := client.probeMTKFeedPayloadQuick()
		if !ready || hello.Flags&mtkFeedUSBActive == 0 {
			return fail(fmt.Errorf("resident J36 USB loader did not answer HELLO: %v", err))
		}
		client.feedPayloadReady, client.feedPayloadHello = true, hello
	} else if err := client.handshake(time.Now().Add(mtkSerialOpenHandshake)); err != nil {
		if ctx.Err() != nil {
			return fail(ctx.Err())
		}
		if isDeviceGoneError(err) {
			return fail(fmt.Errorf("%w: %v", errBoardConnectAgain, err))
		}
		hello, ready, probeErr := client.probeMTKFeedPayloadQuick()
		if ctx.Err() != nil {
			return fail(ctx.Err())
		}
		if !ready {
			if probeErr != nil && (os.IsPermission(probeErr) || strings.Contains(strings.ToLower(probeErr.Error()), "access denied")) {
				return fail(probeErr)
			}
			return fail(fmt.Errorf("%w: %v", errBoardConnectAgain, err))
		}
		client.feedPayloadReady, client.feedPayloadHello = true, hello
	} else {
		if err := client.probeMT6592Once(); err != nil {
			if ctx.Err() != nil {
				return fail(ctx.Err())
			}
			if isDeviceGoneError(err) {
				return fail(fmt.Errorf("%w: %v", errBoardConnectAgain, err))
			}
			return fail(err)
		}
		if err := client.requireBROMForMTKFeed(); err != nil {
			// Enumeration may have changed since the snapshot. No loader
			// has been sent and no storage operations have been attempted.
			return fail(fmt.Errorf("%w: %v", errBoardConnectAgain, err))
		}
	}
	if err := ctx.Err(); err != nil {
		return fail(err)
	}
	// Loader upload and its protocol checks are unchanged. Once startup begins,
	// return any error to the caller; never restart an uncertain transaction.
	keep = true
	return startMTKFeedPayloadSessionWithClient(cfg, payload, client)
}

func openBoardMTKPort(ctx context.Context, device boardMTKDevice) (mtkPort, error) {
	var port mtkPort
	usb, native, err := openBoardMTKUSBPort(ctx, device)
	if native {
		port = usb
	} else if err == nil {
		// Verify tty descriptor identity again immediately before opening it.
		devices, listErr := listBoardMTKDevices()
		if listErr != nil {
			return nil, listErr
		}
		current, count := boardBROM(devices, device.ID)
		if count != 1 {
			return nil, errBoardConnectAgain
		}
		if current != device {
			return nil, errors.New("selected J36 USB identity changed before opening")
		}
		var serial *mtkSerialPort
		serial, err = openMTKSerialPort(device.ID, 115200)
		if err == nil {
			serial.setContext(ctx)
			port = serial
		}
	}
	if err != nil {
		if errors.Is(err, errBoardConnectAgain) || os.IsNotExist(err) || isDeviceGoneError(err) {
			return nil, fmt.Errorf("%w: %v", errBoardConnectAgain, err)
		}
		return nil, err
	}
	return port, nil
}
