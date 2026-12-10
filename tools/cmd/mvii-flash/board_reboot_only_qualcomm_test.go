package main

import (
	"bytes"
	"context"
	"encoding/xml"
	"errors"
	"io"
	"os"
	"path/filepath"
	"reflect"
	"testing"
	"time"
)

// Intentionally implements only Reset, with no storage or partition methods.
type boardResetOnlySession struct {
	resets int
	err    error
}

func (s *boardResetOnlySession) Reset(context.Context) error {
	s.resets++
	return s.err
}

func TestBoardQualcommRebootOnlyNeedsOnlyResetCapability(t *testing.T) {
	session := &boardResetOnlySession{}
	if err := resetBoardQualcommOnly(context.Background(), session, io.Discard); err != nil {
		t.Fatal(err)
	}
	if session.resets != 1 {
		t.Fatalf("reset calls = %d, want 1", session.resets)
	}
}

func TestBoardQualcommRebootOnlyCanceledBeforeReset(t *testing.T) {
	ctx, cancel := context.WithCancel(context.Background())
	cancel()
	session := &boardResetOnlySession{}
	err := resetBoardQualcommOnly(ctx, session, io.Discard)
	if !errors.Is(err, context.Canceled) || session.resets != 0 {
		t.Fatalf("error = %v, reset calls = %d; want cancellation and no reset", err, session.resets)
	}
}

func TestBoardQualcommRebootOnlyFailureIsTerminal(t *testing.T) {
	for _, failure := range []error{io.EOF, context.DeadlineExceeded, errBoardConnectAgain} {
		session := &boardResetOnlySession{err: failure}
		err := resetBoardQualcommOnly(context.Background(), session, io.Discard)
		var unconfirmed *boardRebootOnlyUnconfirmedError
		if !errors.As(err, &unconfirmed) || !errors.Is(err, failure) || session.resets != 1 {
			t.Fatalf("failure %v: error = %v, reset calls = %d", failure, err, session.resets)
		}
	}
}

type boardRebootOnlyWire struct {
	pending      []byte
	writes       [][]byte
	configureNAK bool
	resetReply   string
	resetLost    bool
	resets       int
}

func (w *boardRebootOnlyWire) Read(ctx context.Context, out []byte) (int, error) {
	if len(w.pending) != 0 {
		n := copy(out, w.pending)
		w.pending = w.pending[n:]
		return n, nil
	}
	if w.resets != 0 && w.resetLost {
		return 0, io.EOF
	}
	<-ctx.Done()
	return 0, ctx.Err()
}

func (w *boardRebootOnlyWire) Write(_ context.Context, data []byte) (int, error) {
	w.writes = append(w.writes, append([]byte(nil), data...))
	if bytes.Contains(data, []byte("<configure ")) {
		response := `<data><response value="ACK" MaxPayloadSizeToTargetInBytes="8192"/></data>`
		if w.configureNAK {
			response = `<data><response value="NAK"/></data>`
		}
		w.pending = append(w.pending, response...)
	}
	if bytes.Contains(data, []byte("<power ")) {
		w.resets++
		if !w.resetLost {
			response := w.resetReply
			if response == "" {
				response = `<data><response value="ACK"/></data>`
			}
			w.pending = append(w.pending, response...)
		}
	}
	return len(data), nil
}

func (w *boardRebootOnlyWire) Close() error { return nil }

func boardRebootOnlyXMLCommands(t *testing.T, wire *boardRebootOnlyWire) []string {
	t.Helper()
	var commands []string
	for _, write := range wire.writes {
		if !bytes.HasPrefix(write, []byte(xml.Header)) {
			continue // The fresh-Sahara fixture also contains RAM-upload packets.
		}
		decoder := xml.NewDecoder(bytes.NewReader(write))
		for {
			token, err := decoder.Token()
			if errors.Is(err, io.EOF) {
				break
			}
			if err != nil {
				t.Fatal(err)
			}
			start, ok := token.(xml.StartElement)
			if !ok || start.Name.Local == "data" {
				continue
			}
			commands = append(commands, start.Name.Local)
			if start.Name.Local == "power" {
				if len(start.Attr) != 1 || start.Attr[0].Name.Local != "value" || start.Attr[0].Value != "reset" {
					t.Fatalf("power command is not a normal reset: %#v", start)
				}
			}
		}
	}
	return commands
}

func TestBoardQualcommRebootOnlyFreshAndResidentProtocol(t *testing.T) {
	for _, mode := range []string{"fresh-sahara", "resident-firehose"} {
		t.Run(mode, func(t *testing.T) {
			wire := &boardRebootOnlyWire{}
			programmer := filepath.Join(t.TempDir(), "programmer.mbn")
			fresh := mode == "fresh-sahara"
			if fresh {
				// Protocol-only fixture, not a runnable programmer or disk image.
				if err := os.WriteFile(programmer, []byte("TEST"), 0600); err != nil {
					t.Fatal(err)
				}
				wire.pending = append(wire.pending, boardSaharaPacket(1, 2, 1, 4096, 0, 0, 0, 0, 0, 0, 0)...)
				wire.pending = append(wire.pending, boardSaharaPacket(3, 13, 0, 4)...)
				wire.pending = append(wire.pending, boardSaharaPacket(4, 13, 0)...)
				wire.pending = append(wire.pending, boardSaharaPacket(6, 0)...)
			}
			ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
			defer cancel()
			if err := rebootBoardQualcommTransport(ctx, wire, programmer, io.Discard, time.Millisecond); err != nil {
				t.Fatal(err)
			}
			if commands := boardRebootOnlyXMLCommands(t, wire); !reflect.DeepEqual(commands, []string{"configure", "power"}) {
				t.Fatalf("unexpected commands (storage must not be accessed): %v", commands)
			}
			uploads := 0
			for _, write := range wire.writes {
				if bytes.Equal(write, []byte("TEST")) {
					uploads++
				}
			}
			wantUploads, wantWrites := 0, 2
			if fresh {
				wantUploads, wantWrites = 1, 5 // HELLO response, RAM bytes, DONE, configure, reset.
			}
			if uploads != wantUploads || len(wire.writes) != wantWrites || wire.resets != 1 {
				t.Fatalf("uploads=%d writes=%d resets=%d, want %d/%d/1", uploads, len(wire.writes), wire.resets, wantUploads, wantWrites)
			}
		})
	}
}

func TestBoardQualcommRebootOnlyConfigureFailureNeverResets(t *testing.T) {
	wire := &boardRebootOnlyWire{configureNAK: true}
	ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
	defer cancel()
	err := rebootBoardQualcommTransport(ctx, wire, "unused-resident-programmer", io.Discard, time.Millisecond)
	var unconfirmed *boardRebootOnlyUnconfirmedError
	if err == nil || errors.As(err, &unconfirmed) || wire.resets != 0 {
		t.Fatalf("error=%v resets=%d; configure failure must not request reset", err, wire.resets)
	}
	if commands := boardRebootOnlyXMLCommands(t, wire); !reflect.DeepEqual(commands, []string{"configure"}) {
		t.Fatalf("unexpected commands after configure refusal: %v", commands)
	}
}

func TestBoardQualcommRebootOnlyLostOrNegativeACKIsNotRetried(t *testing.T) {
	for _, mode := range []string{"lost-ack", "nak", "raw-mode"} {
		t.Run(mode, func(t *testing.T) {
			wire := &boardRebootOnlyWire{}
			switch mode {
			case "lost-ack":
				wire.resetLost = true
			case "nak":
				wire.resetReply = `<data><response value="NAK"/></data>`
			case "raw-mode":
				wire.resetReply = `<data><response value="ACK" rawmode="true"/></data>`
			}
			ctx, cancel := context.WithTimeout(context.Background(), 2*time.Second)
			defer cancel()
			err := rebootBoardQualcommTransport(ctx, wire, "unused-resident-programmer", io.Discard, time.Millisecond)
			var unconfirmed *boardRebootOnlyUnconfirmedError
			if !errors.As(err, &unconfirmed) || wire.resets != 1 {
				t.Fatalf("error=%v resets=%d; want terminal unconfirmed reset", err, wire.resets)
			}
			if commands := boardRebootOnlyXMLCommands(t, wire); !reflect.DeepEqual(commands, []string{"configure", "power"}) {
				t.Fatalf("reset was retried or storage accessed: %v", commands)
			}
		})
	}
}
