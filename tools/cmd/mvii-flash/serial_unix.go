//go:build darwin || linux

package main

import (
	"context"
	"errors"
	"fmt"
	"io"
	"os"
	"syscall"
	"time"

	"golang.org/x/sys/unix"
)

type mtkSerialPort struct {
	file *os.File
	ctx  context.Context
}

func (p *mtkSerialPort) setContext(ctx context.Context) { p.ctx = ctx }
func (p *mtkSerialPort) contextError() error {
	if p.ctx != nil {
		return p.ctx.Err()
	}
	return nil
}

// os.File.Read/Write integrate nonblocking descriptors with Go's poller and
// can wait internally on EAGAIN. Return true from RawConn's callback so these
// operations remain one syscall and our explicit timeout/context loop owns
// waiting. RawConn also prevents Close/reuse races on the file descriptor.
func (p *mtkSerialPort) readNonblock(data []byte) (int, error) {
	raw, err := p.file.SyscallConn()
	if err != nil {
		return 0, err
	}
	var n int
	var operationError error
	if err := raw.Read(func(fd uintptr) bool { n, operationError = syscall.Read(int(fd), data); return true }); err != nil {
		return 0, err
	}
	return max(n, 0), operationError
}

func (p *mtkSerialPort) writeNonblock(data []byte) (int, error) {
	raw, err := p.file.SyscallConn()
	if err != nil {
		return 0, err
	}
	var n int
	var operationError error
	if err := raw.Write(func(fd uintptr) bool { n, operationError = syscall.Write(int(fd), data); return true }); err != nil {
		return 0, err
	}
	return max(n, 0), operationError
}

func openMTKSerialPort(device string, baud int) (*mtkSerialPort, error) {
	if baud != 115200 {
		return nil, fmt.Errorf("unsupported MTK serial baud %d; expected 115200", baud)
	}
	fd, err := syscall.Open(device, syscall.O_RDWR|syscall.O_NOCTTY|syscall.O_NONBLOCK, 0)
	if err != nil {
		return nil, err
	}
	if err := configureMTKSerialFD(fd); err != nil {
		_ = syscall.Close(fd)
		return nil, err
	}
	if err := syscall.SetNonblock(fd, true); err != nil {
		_ = syscall.Close(fd)
		return nil, err
	}
	// Best-effort: assert DTR/RTS so the device keeps the VCOM configured
	// through the BROM handshake + first commands (GET_HW_CODE etc).
	//
	// On some hosts the opposite is true: the SET_CONTROL_LINE_STATE control
	// transfer the macOS CDC driver emits for this disturbs the MT6592 BROM and
	// it re-enumerates a beat after the handshake (the "device not configured"
	// drop on the first command). MVII_MTK_NO_CONTROL_LINES=1 skips it so that
	// theory can be tested without a rebuild.
	if !envFlag("MVII_MTK_NO_CONTROL_LINES") {
		_ = setMTKSerialControlLines(fd, true, true)
	}
	return &mtkSerialPort{file: os.NewFile(uintptr(fd), device)}, nil
}

func (p *mtkSerialPort) Close() error {
	if p == nil || p.file == nil {
		return nil
	}
	return p.file.Close()
}

// Wake as soon as a CDC buffer is ready. Fixed sleeps on every partial
// write and every ACK were especially expensive with high-speed USB.
func (p *mtkSerialPort) waitReady(events int16, deadline time.Time) error {
	raw, err := p.file.SyscallConn()
	if err != nil {
		return err
	}
	var pollErr error
	err = raw.Control(func(fd uintptr) {
		fds := []unix.PollFd{{Fd: int32(fd), Events: events}}
		// Check cancellation regularly even when the board stops responding.
		ms := min(20, max(1, int(time.Until(deadline).Milliseconds())))
		_, pollErr = unix.Poll(fds, ms)
		if pollErr == unix.EINTR {
			pollErr = nil
		}
		if fds[0].Revents&events == 0 && fds[0].Revents&(unix.POLLERR|unix.POLLHUP|unix.POLLNVAL) != 0 {
			pollErr = syscall.EIO
		}
	})
	if err != nil {
		return err
	}
	return pollErr
}

func (p *mtkSerialPort) ReadExact(n int, timeout time.Duration) ([]byte, error) {
	if n < 0 {
		return nil, fmt.Errorf("invalid read length %d", n)
	}
	buf := make([]byte, n)
	read := 0
	deadline := time.Now().Add(timeout)
	for read < n {
		if err := p.contextError(); err != nil {
			return nil, err
		}
		count, err := p.readNonblock(buf[read:])
		if count > 0 {
			read += count
			continue
		}
		if err != nil && !isWouldBlock(err) && !errors.Is(err, io.EOF) {
			return nil, err
		}
		if time.Now().After(deadline) {
			return nil, fmt.Errorf("serial read timeout after %s: got %d/%d bytes", timeout, read, n)
		}
		if err := p.waitReady(unix.POLLIN, deadline); err != nil {
			return nil, err
		}
	}
	return buf, nil
}

func (p *mtkSerialPort) WriteAll(data []byte, timeout time.Duration) error {
	deadline := time.Now().Add(timeout)
	for len(data) > 0 {
		if err := p.contextError(); err != nil {
			return err
		}
		count, err := p.writeNonblock(data)
		if count > 0 {
			data = data[count:]
			continue
		}
		if err != nil && !isWouldBlock(err) {
			return err
		}
		if time.Now().After(deadline) {
			return fmt.Errorf("serial write timeout after %s with %d bytes pending", timeout, len(data))
		}
		if err := p.waitReady(unix.POLLOUT, deadline); err != nil {
			return err
		}
	}
	return nil
}

func (p *mtkSerialPort) DiscardInput(timeout time.Duration) error {
	if timeout <= 0 {
		// Fast non-blocking drain of any immediately available bytes.
		buf := make([]byte, 512)
		for {
			if err := p.contextError(); err != nil {
				return err
			}
			_, err := p.readNonblock(buf)
			if err != nil {
				if isWouldBlock(err) || errors.Is(err, io.EOF) {
					return nil
				}
				return err
			}
		}
	}
	deadline := time.Now().Add(timeout)
	buf := make([]byte, 512)
	quiet := 0
	for time.Now().Before(deadline) {
		if err := p.contextError(); err != nil {
			return err
		}
		_, err := p.readNonblock(buf)
		if err != nil {
			if isWouldBlock(err) || errors.Is(err, io.EOF) {
				quiet++
				if quiet >= 2 {
					return nil
				}
				time.Sleep(1 * time.Millisecond)
				continue
			}
			return err
		}
		quiet = 0
	}
	return nil
}

func isWouldBlock(err error) bool {
	return errors.Is(err, syscall.EAGAIN) || errors.Is(err, syscall.EWOULDBLOCK)
}
