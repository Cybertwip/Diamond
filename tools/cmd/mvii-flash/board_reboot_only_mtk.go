// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
package main

import (
	"context"
	"crypto/rand"
	"encoding/binary"
	"errors"
	"fmt"
	"io"
	"os"
	"time"
)

func executeBoardRebootMTK(ctx context.Context, device boardMTKDevice, out io.Writer) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	var port mtkPort
	usb, native, err := openBoardMTKUSBPort(ctx, device)
	if native {
		port = usb
	} else if err == nil {
		// Pin the selected descriptor again immediately before opening it.
		devices, listErr := listBoardMTKDevices()
		if listErr != nil {
			return listErr
		}
		current, selectErr := selectBoardMTK(devices, device.ID)
		if errors.Is(selectErr, errBoardDeviceAbsent) {
			return errBoardConnectAgain
		}
		if selectErr != nil {
			return selectErr
		}
		if current != device {
			return errors.New("selected J36 USB identity changed before opening; no reboot was requested")
		}
		var serial *mtkSerialPort
		serial, err = openMTKSerialPort(device.ID, 115200)
		if err == nil {
			serial.setContext(ctx)
			port = serial
		}
	}
	if err != nil {
		// Only an absent device at open time can return to discovery. No
		// established session, register write or reset request is retried.
		if errors.Is(err, errBoardConnectAgain) || os.IsNotExist(err) || isDeviceGoneError(err) {
			return fmt.Errorf("%w: %v", errBoardConnectAgain, err)
		}
		return err
	}
	defer port.Close()
	client := &mtkSerialClient{port: port, device: device.ID, feedNoReset: true, feedQuiet: true,
		commandTimeout: envDuration("MVII_MTK_SERIAL_TIMEOUT", mtkSerialCommandTimeout),
		writeTimeout:   envDuration("MVII_MTK_SERIAL_WRITE_TIMEOUT", envDuration("MVII_MTK_USB_WRITE_TIMEOUT", mtkSerialWriteTimeout))}
	fmt.Fprintf(out, "Device: %s\n", device.ID)
	return rebootBoardMTKTransport(ctx, client, out, mtkSerialOpenHandshake)
}

func rebootBoardMTKTransport(ctx context.Context, client *mtkSerialClient, out io.Writer, handshakeTimeout time.Duration) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	if err := client.handshake(time.Now().Add(handshakeTimeout)); err == nil {
		return rebootBoardMTKDownload(ctx, client, out)
	} else if ctx.Err() != nil {
		return ctx.Err()
	} else if isDeviceGoneError(err) {
		return fmt.Errorf("J36 disconnected during reboot identification; no reset was requested: %w", err)
	}
	// HELLO is a read-only, challenge-matched probe. Never start a loader,
	// disable a watchdog or enter BROM as a side effect of this command.
	hello, ready, err := client.probeMTKFeedPayloadQuick()
	if err != nil || !ready {
		if ctx.Err() != nil {
			return ctx.Err()
		}
		return fmt.Errorf("J36 did not identify a supported download session or resident MVIIFlash loader; no reset was requested: %v", err)
	}
	return rebootBoardMTKResident(ctx, client, hello, out)
}

func rebootBoardMTKDownload(ctx context.Context, client *mtkSerialClient, out io.Writer) error {
	if err := ctx.Err(); err != nil {
		return err
	}
	hardware, _, err := client.getHWCode()
	if err != nil {
		return err
	}
	if hardware != mtkHWCodeMT6592 {
		return fmt.Errorf("normal reboot requires exact MT6592 hardware, observed 0x%04x; no register was written", hardware)
	}
	target, err := client.getTargetConfig()
	if err != nil {
		return fmt.Errorf("read reboot permission state: %w", err)
	}
	// A set or unknown protection flag is not permission to write registers.
	// Accept only the known unrestricted configuration. Do not authenticate,
	// upload code or route through a recovery/bypass workflow on refusal.
	if target.Raw != 0 {
		return fmt.Errorf("MT6592 target configuration 0x%08x does not permit this direct reboot path; no register was written", target.Raw)
	}
	version, isBROM, err := client.getBLVersion()
	if err != nil {
		return fmt.Errorf("identify MT6592 download mode: %w", err)
	}
	client.blVersion, client.isBROM = version, isBROM
	if err := ctx.Err(); err != nil {
		return err
	}
	mode := "preloader"
	if isBROM {
		mode = "BROM"
	}
	fmt.Fprintf(out, "MT6592 %s permits register access. Clearing the volatile download latch before normal reboot.\n", mode)
	if err := client.clearPreloaderBROMDownloadFlag(); err != nil {
		return fmt.Errorf("normal reboot canceled before watchdog reset: %w", err)
	}
	// This is the same normal-reset register sequence used by the existing
	// MVII/flash/flash_stage.c mt6592_watchdog_reboot, after latch readback.
	// There are no eMMC, boot-status sector or payload upload operations.
	for index, register := range []struct{ address, value uint32 }{
		{mtkMT6592WatchdogBase + 0x08, mtkWatchdogRestart},
		{mtkMT6592WatchdogBase, mtkWatchdogRebootMode},
		{mtkMT6592WatchdogBase + 0x14, mtkWatchdogSoftwareRst},
	} {
		if err := ctx.Err(); err != nil {
			if index != 0 {
				return &boardRebootOnlyUnconfirmedError{err: fmt.Errorf("canceled after beginning the MT6592 watchdog reset sequence: %w", err)}
			}
			return err
		}
		if err := client.write32(register.address, register.value); err != nil {
			return &boardRebootOnlyUnconfirmedError{err: fmt.Errorf("MT6592 watchdog register 0x%08x: %w", register.address, err)}
		}
	}
	return nil
}

func rebootBoardMTKResident(ctx context.Context, client *mtkSerialClient, hello mtkFeedHello, out io.Writer) error {
	if hello.Name != "MVIIFlash MT6592 USER PIO" || hello.BlockSize != mtkSerialBlockSize || hello.MaxChunk < mtkSerialBlockSize {
		return fmt.Errorf("resident loader identity is not the supported MT6592 MVIIFlash profile: %q; no reset was requested", hello.Name)
	}
	if hello.Flags&mtkFeedCapRebootNormal == 0 {
		return errors.New("this resident MVIIFlash loader lacks normal-reboot support; power-cycle the board and use a permitted fresh BROM/preloader session, or rebuild its loader from current source; no BROM reset was requested")
	}
	if err := ctx.Err(); err != nil {
		return err
	}
	var nonce [4]byte
	if _, err := rand.Read(nonce[:]); err != nil {
		return err
	}
	sequence := binary.LittleEndian.Uint32(nonce[:])
	fmt.Fprintln(out, "Requesting normal reboot from the resident MVIIFlash loader (--reboot)...")
	// Keep feedNoReset set for automatic/interrupt paths. Only this explicit,
	// capability-checked user command emits the new normal-reboot frame.
	if err := client.writeRaw(encodeMTKFeedFrame(mtkFeedFrameRebootNormal, sequence, nil)); err != nil {
		return &boardRebootOnlyUnconfirmedError{err: err}
	}
	if err := waitBoardMTKRebootDone(ctx, client, sequence); err != nil {
		return &boardRebootOnlyUnconfirmedError{err: err}
	}
	return nil
}

func waitBoardMTKRebootDone(ctx context.Context, client *mtkSerialClient, sequence uint32) error {
	deadline := time.Now().Add(envDuration("MVII_MTK_FEED_ACK_TIMEOUT", 30*time.Second))
	for time.Now().Before(deadline) {
		if err := ctx.Err(); err != nil {
			return err
		}
		frame, err := client.readMTKFeedFrame(timeoutUntil(deadline, 5*time.Second))
		if err != nil {
			return fmt.Errorf("read normal-reboot acknowledgement: %w", err)
		}
		if frame.Seq != sequence {
			continue
		}
		switch frame.Type {
		case mtkFeedFrameDone, mtkFeedFrameError:
			if len(frame.Payload) < 4 {
				return errors.New("normal-reboot acknowledgement has no status word")
			}
			status, message := parseMTKFeedStatus(frame.Payload)
			if frame.Type != mtkFeedFrameDone || status != 0 {
				return fmt.Errorf("resident loader refused normal reboot: status=0x%x %s", status, message)
			}
			return nil
		case mtkFeedFrameLog, mtkFeedFrameHello, mtkFeedFrameAck:
			// A generic ACK is not confirmation of the requested normal reset.
			continue
		default:
			return fmt.Errorf("unexpected normal-reboot response type 0x%04x", frame.Type)
		}
	}
	return errors.New("normal reboot was not acknowledged before the deadline")
}
