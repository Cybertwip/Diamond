package main

import (
	"bytes"
	"fmt"
	"os"
)

// Keep only fully received blocks in a range-specific partial file. An interrupted
// transfer leaves the original output untouched. Resume is explicit and checks
// both ends of the saved prefix against the same, unchanged device.
func readRawToFile(client *mtkSerialClient, offset, length uint64, output string, resume bool) error {
	partial := fmt.Sprintf("%s.%x-%x.partial", output, offset, length)
	flags := os.O_RDWR | os.O_CREATE | os.O_EXCL
	if resume {
		flags = os.O_RDWR
	}
	file, err := os.OpenFile(partial, flags, 0600)
	if err != nil {
		return fmt.Errorf("open partial read %s: %w (use -resume for an existing partial)", partial, err)
	}
	defer file.Close()
	stat, err := file.Stat()
	if err != nil {
		return err
	}
	done := uint64(stat.Size())
	if done > length || done%512 != 0 {
		return fmt.Errorf("invalid partial size 0x%x", done)
	}
	seq := uint32(1)
	if done > 0 {
		// Recheck a bounded sample of both ends before trusting an earlier read.
		sample := min(done, uint64(65536))
		positions := []uint64{0}
		if done > sample {
			positions = append(positions, done-sample)
		}
		for _, pos := range positions {
			saved := make([]byte, int(sample))
			if _, err := file.ReadAt(saved, int64(pos)); err != nil {
				return err
			}
			actual, next, err := client.readMTKFeedBytes(seq, offset+pos, uint32(sample), mtkLegacyEMMCPartUser, "resume check")
			if err != nil {
				return err
			}
			if !bytes.Equal(saved, actual) {
				return fmt.Errorf("partial read differs from device at 0x%x; start a fresh backup", offset+pos)
			}
			seq = next
		}
		fmt.Printf("Resuming read at 0x%x (0x%x/0x%x bytes saved)\n", offset+done, done, length)
	}
	if _, err := file.Seek(int64(done), 0); err != nil {
		return err
	}
	if done < length {
		_, err = client.readMTKFeedRange(seq, offset+done, length-done, mtkLegacyEMMCPartUser, "raw read", file)
		if err != nil {
			// Retain sector-aligned data even if a host filesystem write was short.
			if pos, seekErr := file.Seek(0, 1); seekErr == nil {
				if truncateErr := file.Truncate(pos &^ 511); truncateErr != nil {
					return fmt.Errorf("%v; truncate partial: %w", err, truncateErr)
				}
			}
			if syncErr := file.Sync(); syncErr != nil {
				return fmt.Errorf("%v; sync partial: %w", err, syncErr)
			}
			return fmt.Errorf("%w; partial saved to %s; reconnect the same unchanged device and repeat with -resume", err, partial)
		}
	}
	if err := file.Sync(); err != nil {
		return err
	}
	if err := file.Close(); err != nil {
		return err
	}
	if err := os.Rename(partial, output); err != nil {
		return err
	}
	fmt.Printf("Wrote 0x%x bytes to %s\n", length, output)
	return nil
}
