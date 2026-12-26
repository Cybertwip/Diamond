//go:build linux

package main

import (
	"bytes"
	"context"
	"errors"
	"fmt"
	"strings"
	"syscall"
	"testing"
	"time"
	"unsafe"
)

// A real PTY catches a failure that fake mtkPort implementations cannot: Go's
// os.File may wait in its runtime poller even when the fd has O_NONBLOCK set.
// The host's deadline/cancellation loop must still regain control on quiet or
// backpressured serial interfaces.
func openBoardSerialPTY(t *testing.T) (int, *mtkSerialPort) {
	t.Helper()
	master, err := syscall.Open("/dev/ptmx", syscall.O_RDWR|syscall.O_NOCTTY|syscall.O_NONBLOCK, 0)
	if err != nil {
		t.Fatalf("open PTY master: %v", err)
	}
	t.Cleanup(func() { _ = syscall.Close(master) })
	var unlocked uint32
	if _, _, errno := syscall.Syscall(syscall.SYS_IOCTL, uintptr(master), syscall.TIOCSPTLCK, uintptr(unsafe.Pointer(&unlocked))); errno != 0 {
		t.Fatalf("unlock PTY: %v", errno)
	}
	var number uint32
	if _, _, errno := syscall.Syscall(syscall.SYS_IOCTL, uintptr(master), syscall.TIOCGPTN, uintptr(unsafe.Pointer(&number))); errno != 0 {
		t.Fatalf("find PTY slave: %v", errno)
	}
	port, err := openMTKSerialPort(fmt.Sprintf("/dev/pts/%d", number), 115200)
	if err != nil {
		t.Fatalf("open serial PTY: %v", err)
	}
	t.Cleanup(func() { _ = port.Close() })
	return master, port
}

func awaitBoardSerialOperation(t *testing.T, port *mtkSerialPort, done <-chan error) error {
	t.Helper()
	select {
	case err := <-done:
		return err
	case <-time.After(time.Second):
		// Close releases a regressed os.File.Read/Write before ending the test.
		_ = port.Close()
		t.Fatal("serial operation stayed blocked beyond its deadline/cancellation")
		return nil
	}
}

func TestBoardSerialPTYReadAndDrainRespectDeadlines(t *testing.T) {
	for _, operation := range []string{"read", "drain", "drain-immediate", "write-backpressure"} {
		t.Run(operation, func(t *testing.T) {
			_, port := openBoardSerialPTY(t)
			done := make(chan error, 1)
			go func() {
				switch operation {
				case "read":
					_, err := port.ReadExact(1, 30*time.Millisecond)
					done <- err
				case "drain":
					done <- port.DiscardInput(30 * time.Millisecond)
				case "drain-immediate":
					done <- port.DiscardInput(0)
				case "write-backpressure":
					// No reader drains the master, so this exceeds the PTY queue.
					done <- port.WriteAll(make([]byte, 1024*1024), 30*time.Millisecond)
				}
			}()
			err := awaitBoardSerialOperation(t, port, done)
			if operation == "read" || operation == "write-backpressure" {
				if err == nil || !strings.Contains(err.Error(), "timeout") {
					t.Fatalf("expected a bounded %s timeout, got %v", operation, err)
				}
			} else if err != nil {
				t.Fatalf("quiet drain: %v", err)
			}
		})
	}
}

func TestBoardSerialPTYCancellationDuringIO(t *testing.T) {
	for _, operation := range []string{"read", "write-backpressure"} {
		t.Run(operation, func(t *testing.T) {
			_, port := openBoardSerialPTY(t)
			ctx, cancel := context.WithCancel(context.Background())
			defer cancel()
			port.setContext(ctx)
			done := make(chan error, 1)
			go func() {
				if operation == "read" {
					_, err := port.ReadExact(1, 10*time.Second)
					done <- err
				} else {
					done <- port.WriteAll(make([]byte, 1024*1024), 10*time.Second)
				}
			}()
			select {
			case err := <-done:
				t.Fatalf("quiet/backpressured operation ended before cancellation: %v", err)
			case <-time.After(30 * time.Millisecond):
			}
			cancel()
			if err := awaitBoardSerialOperation(t, port, done); !errors.Is(err, context.Canceled) {
				t.Fatalf("expected context cancellation, got %v", err)
			}
		})
	}
}

func TestBoardSerialPTYTransfersWithoutLosingBytes(t *testing.T) {
	master, port := openBoardSerialPTY(t)
	// Include CR, LF, XON, XOFF and high bits. USB bulk data is binary.
	payload := make([]byte, 256)
	for i := range payload {
		payload[i] = byte(i)
	}
	if n, err := syscall.Write(master, payload); err != nil || n != len(payload) {
		t.Fatalf("queue PTY input: %d, %v", n, err)
	}
	done := make(chan error, 1)
	go func() {
		data, err := port.ReadExact(len(payload), time.Second)
		if err == nil && !bytes.Equal(data, payload) {
			err = fmt.Errorf("serial input differs: %q", data)
		}
		done <- err
	}()
	if err := awaitBoardSerialOperation(t, port, done); err != nil {
		t.Fatal(err)
	}
	if err := port.WriteAll(payload, time.Second); err != nil {
		t.Fatalf("serial output: %v", err)
	}
	data := make([]byte, len(payload))
	read := 0
	deadline := time.Now().Add(time.Second)
	for read < len(data) && time.Now().Before(deadline) {
		n, err := syscall.Read(master, data[read:])
		if n > 0 {
			read += n
		}
		if err != nil && !isWouldBlock(err) {
			t.Fatalf("read PTY output: %v", err)
		}
		if n <= 0 {
			time.Sleep(time.Millisecond)
		}
	}
	if read != len(payload) || !bytes.Equal(data, payload) {
		t.Fatalf("PTY received %d bytes %q", read, data[:read])
	}
}
