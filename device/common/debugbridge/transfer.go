// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
// Package debugbridge shares the tablet transfer protocol with transports
// whose mode owner runs its own pairing and diagnostic service.
package debugbridge

import (
	"context"
	"errors"
	"io"
	"os"
	"os/exec"
	"strings"
)

const Capabilities = "files-v2 apps-v2 dirs-v3 packages-v3 manifest-v1 space-v1 logs-v3 control-v1 argv-v1"

type Transfer struct {
	child    *exec.Cmd
	commands io.WriteCloser
	acks     io.ReadCloser
}

// The child only reads payload bytes from the tty, after it has sent READY.
// It cannot accept a second command without returning control to the caller.
func Start(ctx context.Context, helper string, tty *os.File) (*Transfer, error) {
	cmd := exec.CommandContext(ctx, helper)
	cmd.ExtraFiles = []*os.File{tty}
	in, err := cmd.StdinPipe()
	if err != nil {
		return nil, err
	}
	out, err := cmd.StdoutPipe()
	if err != nil {
		in.Close()
		return nil, err
	}
	if err = cmd.Start(); err != nil {
		return nil, err
	}
	t := &Transfer{cmd, in, out}
	if err = t.ack(); err != nil {
		t.Close()
		return nil, err
	}
	return t, nil
}
func (t *Transfer) ack() error {
	var b [1]byte
	if _, err := io.ReadFull(t.acks, b[:]); err != nil {
		return err
	}
	if b[0] != '.' {
		return errors.New("invalid transfer acknowledgement")
	}
	return nil
}
func (t *Transfer) Command(command string) error {
	if len(command) > 1022 || strings.ContainsAny(command, "\x00\r\n") {
		return errors.New("invalid transfer command")
	}
	if _, err := io.WriteString(t.commands, command+"\n"); err != nil {
		return err
	}
	return t.ack()
}
func (t *Transfer) Close() {
	t.commands.Close()
	t.child.Wait()
}
