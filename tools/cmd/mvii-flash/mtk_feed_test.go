package main

import (
	"bytes"
	"encoding/binary"
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"runtime"
	"testing"
	"time"
)

// Simulate the resident payload's START/DATA/FINISH protocol, including
// a transport failure partway through a transaction.
type segmentedFeedTestPort struct {
	t            *testing.T
	image        []byte
	storage      []byte
	base         uint64
	limit        uint64
	completed    *[]feedSession
	starts       *[]uint64
	failed       *bool
	failAt       uint64
	failReadAt   uint64
	rebootFinal  bool
	response     bytes.Buffer
	seq          uint32
	start        uint64
	length       uint64
	received     uint64
	readBytes    uint64
	markerOffset uint64
	closed       bool
}

func (p *segmentedFeedTestPort) ReadExact(n int, _ time.Duration) ([]byte, error) {
	if p.response.Len() < n {
		p.t.Fatalf("host requested %d response bytes with %d available", n, p.response.Len())
	}
	return p.response.Next(n), nil
}

func (p *segmentedFeedTestPort) WriteAll(data []byte, _ time.Duration) error {
	if p.closed {
		p.t.Fatal("write to closed transport")
	}
	frame, err := decodeMTKFeedFrame(data)
	if err != nil {
		p.t.Fatal(err)
	}
	p.seq++
	if frame.Seq != p.seq {
		p.t.Fatalf("sequence %d, expected %d", frame.Seq, p.seq)
	}
	reply := uint16(mtkFeedFrameAck)
	switch frame.Type {
	case mtkFeedFrameStart:
		p.start = binary.LittleEndian.Uint64(frame.Payload)
		p.length = binary.LittleEndian.Uint64(frame.Payload[16:])
		p.received = 0
		*p.starts = append(*p.starts, p.start)
		var wantFlags uint32
		if p.rebootFinal && p.start-p.base+p.length == uint64(len(p.image)) {
			wantFlags = mtkFeedFlagRebootAfterFlash
		}
		if p.start < p.base || p.length > p.limit || p.start-p.base+p.length > uint64(len(p.image)) || binary.LittleEndian.Uint32(frame.Payload[24:]) != 8 || binary.LittleEndian.Uint32(frame.Payload[36:]) != wantFlags {
			p.t.Fatalf("unexpected START at 0x%x, length 0x%x", p.start, p.length)
		}
	case mtkFeedFrameData:
		offset := binary.LittleEndian.Uint64(frame.Payload)
		stream := binary.LittleEndian.Uint64(frame.Payload[8:])
		chunk := frame.Payload[16:]
		if offset != p.start+p.received || stream != p.received || p.received+uint64(len(chunk)) > p.length {
			p.t.Fatalf("unexpected DATA at 0x%x, stream 0x%x", offset, stream)
		}
		begin := offset - p.base
		expected := p.image[begin : begin+uint64(len(chunk))]
		if p.markerOffset != 0 && offset == p.markerOffset && len(*p.starts) == 1 {
			expected = append(bytes.Clone(expected[:48]), make([]byte, 512-48)...)
		}
		if !bytes.Equal(chunk, expected) {
			p.t.Fatalf("incorrect image bytes at 0x%x", offset)
		}
		p.received += uint64(len(chunk))
		if p.storage != nil {
			copy(p.storage[begin:], chunk)
		}
		if p.start == p.failAt && !*p.failed {
			*p.failed = true
			return fmt.Errorf("simulated USB disconnect during DATA")
		}
	case mtkFeedFrameFinish:
		if binary.LittleEndian.Uint64(frame.Payload) != p.length || p.received != p.length {
			p.t.Fatal("FINISH before complete transaction")
		}
		*p.completed = append(*p.completed, feedSession{Start: p.start - p.base, Length: p.length})
		reply = mtkFeedFrameDone
	case mtkFeedFrameRead:
		offset := binary.LittleEndian.Uint64(frame.Payload)
		if p.failReadAt != 0 && offset == p.failReadAt {
			return errors.New("simulated USB disconnect during READ")
		}
		length := binary.LittleEndian.Uint32(frame.Payload[8:])
		p.readBytes += uint64(length)
		if length > 0x10000 || length == 0 || length%512 != 0 || offset%512 != 0 {
			p.t.Fatalf("invalid READ geometry: 0x%x/0x%x", offset, length)
		}
		begin := offset - p.base
		if p.storage == nil || offset < p.base || begin+uint64(length) > uint64(len(p.storage)) {
			p.t.Fatal("unexpected readback range")
		}
		payload := make([]byte, 12+int(length))
		binary.LittleEndian.PutUint64(payload, offset)
		binary.LittleEndian.PutUint32(payload[8:], length)
		copy(payload[12:], p.storage[begin:begin+uint64(length)])
		p.response.Write(encodeMTKFeedFrame(mtkFeedFrameReadData, frame.Seq, payload))
		return nil
	default:
		p.t.Fatalf("unexpected frame type 0x%x", frame.Type)
	}
	p.response.Write(encodeMTKFeedFrame(reply, frame.Seq, make([]byte, 4)))
	return nil
}

func (p *segmentedFeedTestPort) DiscardInput(_ time.Duration) error {
	p.response.Reset()
	return nil
}

func (p *segmentedFeedTestPort) Close() error {
	p.closed = true
	return nil
}

// The recovery probe must not disable the watchdog on a transient preloader.
// Script only the read commands; any register write fails this test.
type recoveryProbeTestPort struct {
	t        *testing.T
	writes   [][]byte
	replies  [][]byte
	response bytes.Buffer
}

func (p *recoveryProbeTestPort) WriteAll(data []byte, _ time.Duration) error {
	if len(p.writes) == 0 || !bytes.Equal(data, p.writes[0]) {
		p.t.Fatalf("unexpected recovery command %x", data)
	}
	p.response.Write(p.replies[0])
	p.writes = p.writes[1:]
	p.replies = p.replies[1:]
	return nil
}

func (p *recoveryProbeTestPort) ReadExact(n int, _ time.Duration) ([]byte, error) {
	if p.response.Len() < n {
		p.t.Fatalf("unexpected recovery read of %d bytes", n)
	}
	return p.response.Next(n), nil
}

func (p *recoveryProbeTestPort) DiscardInput(time.Duration) error { return nil }
func (p *recoveryProbeTestPort) Close() error                     { return nil }

func TestRecoveryProbePreservesPreloaderWatchdog(t *testing.T) {
	p := &recoveryProbeTestPort{t: t}
	add := func(command, reply []byte) {
		p.writes = append(p.writes, command)
		p.replies = append(p.replies, reply)
	}
	add([]byte{mtkCmdGetHWCode}, []byte{mtkCmdGetHWCode, 0x65, 0x92, 0, 0})
	add([]byte{mtkCmdGetBLVersion}, []byte{1})
	for _, reg := range []struct{ addr, value uint32 }{
		{mtkMT6592USBDLFlag, 0x444cfffD},
		{mtkMT6592ResetControl, 1},
	} {
		add([]byte{mtkCmdRead32}, []byte{mtkCmdRead32})
		add(uint32Bytes(reg.addr), uint32Bytes(reg.addr))
		reply := append(uint32Bytes(1), 0, 0)
		reply = append(reply, uint32Bytes(reg.value)...)
		reply = append(reply, 0, 0)
		add(uint32Bytes(1), reply)
	}
	c := &mtkSerialClient{port: p, commandTimeout: time.Second, writeTimeout: time.Second}
	if err := c.probeMT6592AfterReset(); err != nil {
		t.Fatal(err)
	}
	if c.isBROM || c.blVersion != 1 || len(p.writes) != 0 || p.response.Len() != 0 {
		t.Fatal("preloader recovery probe did not complete as expected")
	}
}

func TestMT6592DownloadRequestReadback(t *testing.T) {
	for _, tc := range []struct {
		name                string
		usbdl, resetControl uint32
		want                bool
	}{
		{"written value", 0x444cfffd, 1, true},
		{"observed J36 readback", 0x440cfffd, 1, true},
		{"other magic difference", 0x4408fffd, 1, false},
		{"disabled", 0x440cfffc, 1, false},
		{"preloader request", 0x440cffff, 1, false},
		{"wrong timeout", 0x440cfff9, 1, false},
		{"reset latch disabled", 0x440cfffd, 0, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			if got := mt6592DownloadRequestLatched(tc.usbdl, tc.resetControl); got != tc.want {
				t.Fatalf("latched = %t, want %t", got, tc.want)
			}
		})
	}
}

func TestSegmentedFeedResidentPayload(t *testing.T) {
	const base, length, limit, chunk = 0x1f40000, 0x7fc800, 0x80000, 0x10000
	image := make([]byte, length)
	for i := range image {
		image[i] = byte(i ^ (i >> 8) ^ (i >> 16) ^ (i >> 24))
	}
	path := filepath.Join(t.TempDir(), "boot.img")
	if err := os.WriteFile(path, image, 0600); err != nil {
		t.Fatal(err)
	}
	for _, recover := range []bool{false, true} {
		t.Run(fmt.Sprintf("recover=%t", recover), func(t *testing.T) {
			var ports []*segmentedFeedTestPort
			var completed []feedSession
			var starts []uint64
			var failed bool
			failAt := uint64(0)
			if recover {
				failAt = base + 5*limit
			}
			connect := func(cfg config, _ mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
				if !cfg.mtkFeedReuse {
					t.Fatal("first recovery must attempt to reuse the resident payload")
				}
				if len(ports) > 0 && !ports[len(ports)-1].closed {
					t.Fatal("reconnecting before closing failed transport")
				}
				port := &segmentedFeedTestPort{t: t, image: image, base: base, limit: limit, completed: &completed, starts: &starts, failed: &failed, failAt: failAt}
				ports = append(ports, port)
				return &mtkSerialClient{port: port}, mtkFeedHello{BlockSize: 512, MaxChunk: chunk}, func() {}, nil
			}
			if err := feedPayloadMTKSerialSegmented(config{mtkFeedReuse: true}, mtkFeedPayloadImage{}, path, length, base, length, 8, chunk, 0, limit, connect); err != nil {
				t.Fatal(err)
			}
			wantPorts, wantStarts := 1, 16
			if recover {
				wantPorts, wantStarts = 2, 17
				if !failed || starts[5] != failAt || starts[6] != failAt {
					t.Fatal("failed transaction was not replayed at the same offset")
				}
			}
			if len(ports) != wantPorts || len(starts) != wantStarts || len(completed) != 16 {
				t.Fatalf("connections=%d STARTs=%d completed=%d", len(ports), len(starts), len(completed))
			}
			for i, session := range completed {
				want := planFeedSessions(length, limit)[i]
				if session != want {
					t.Fatalf("completed transaction %d: %+v, expected %+v", i, session, want)
				}
			}
			for _, port := range ports {
				if !port.closed {
					t.Fatal("transport left open")
				}
			}
		})
	}
}

func TestSegmentedFeedRebootsOnlyAfterFinalTransaction(t *testing.T) {
	const base, length, limit, chunk = 0x1f40000, 0x102000, 0x80000, 0x10000
	image := bytes.Repeat([]byte{0x5a}, length)
	path := filepath.Join(t.TempDir(), "boot.img")
	if err := os.WriteFile(path, image, 0600); err != nil {
		t.Fatal(err)
	}
	var completed []feedSession
	var starts []uint64
	var failed bool
	connect := func(_ config, _ mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
		port := &segmentedFeedTestPort{t: t, image: image, base: base, limit: limit, completed: &completed, starts: &starts, failed: &failed, rebootFinal: true}
		return &mtkSerialClient{port: port}, mtkFeedHello{BlockSize: 512, MaxChunk: chunk}, func() {}, nil
	}
	if err := feedPayloadMTKSerialSegmented(config{mtkFeedReboot: true}, mtkFeedPayloadImage{}, path, length, base, length, 8, chunk, mtkFeedFlagRebootAfterFlash, limit, connect); err != nil {
		t.Fatal(err)
	}
	if len(completed) != 3 || len(starts) != 3 {
		t.Fatalf("expected three transactions, got %d completed and %d started", len(completed), len(starts))
	}
}

func TestSegmentedFeedVerifiedResume(t *testing.T) {
	const base, length, limit, chunk = 0x1f40000, 0x182000, 0x80000, 0x10000
	image := bytes.Repeat([]byte{0xa5}, length)
	storage := make([]byte, length)
	copy(storage, image[:limit+chunk])
	path := filepath.Join(t.TempDir(), "boot.img")
	if err := os.WriteFile(path, image, 0600); err != nil {
		t.Fatal(err)
	}
	var completed []feedSession
	var starts []uint64
	var failed bool
	connect := func(_ config, _ mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
		port := &segmentedFeedTestPort{t: t, image: image, storage: storage, base: base, limit: limit, completed: &completed, starts: &starts, failed: &failed}
		return &mtkSerialClient{port: port}, mtkFeedHello{BlockSize: 512, MaxChunk: chunk}, func() {}, nil
	}
	if err := feedPayloadMTKSerialSegmented(config{mtkFeedResume: true}, mtkFeedPayloadImage{}, path, length, base, length, 8, chunk, 0, limit, connect); err != nil {
		t.Fatal(err)
	}
	if len(starts) != 3 || starts[0] != base+limit || !bytes.Equal(storage, image) {
		t.Fatalf("resume wrote wrong ranges: %x", starts)
	}
}

func TestSegmentedFeedStopsOnBROMRecovery(t *testing.T) {
	const length = 0x100000
	path := filepath.Join(t.TempDir(), "boot.img")
	if err := os.WriteFile(path, make([]byte, length), 0600); err != nil {
		t.Fatal(err)
	}
	attempts := 0
	connect := func(_ config, _ mtkFeedPayloadImage) (*mtkSerialClient, mtkFeedHello, func(), error) {
		attempts++
		client := &mtkSerialClient{blVersion: 1}
		return nil, mtkFeedHello{}, nil, client.requireBROMForMTKFeed()
	}
	err := feedPayloadMTKSerialSegmented(config{}, mtkFeedPayloadImage{}, path, length, 0x1f40000, length, 8, 0x10000, 0, 0x80000, connect)
	if !errors.Is(err, errMTKBROMRecovery) || attempts != 1 {
		t.Fatalf("expected one connection and BROM recovery error, got %d connections, %v", attempts, err)
	}
}

func TestResolveMTKFeedDevice(t *testing.T) {
	t.Setenv("MVII_MTK_TTY", "0")
	for _, input := range []string{"", "auto"} {
		got, err := resolveMTKFeedDevice(input)
		if runtime.GOOS == "darwin" {
			if err != nil || got != "auto" {
				t.Fatalf("resolve %q = %q, %v", input, got, err)
			}
		} else if err == nil {
			t.Fatal("auto should require macOS libusb")
		}
	}
	t.Setenv("MVII_MTK_TTY", "1")
	if _, err := resolveMTKFeedDevice("auto"); err == nil {
		t.Fatal("auto should require libusb transport")
	}
	for _, input := range []string{"cu.usbmodem142300", "/dev/cu.usbmodem142300"} {
		got, err := resolveMTKFeedDevice(input)
		if err != nil || got != "/dev/cu.usbmodem142300" {
			t.Fatalf("resolve %q = %q, %v", input, got, err)
		}
	}
}

func TestMTKFeedReadRange(t *testing.T) {
	const base = 0x1f40000
	storage := make([]byte, 0x20800)
	for i := range storage {
		storage[i] = byte(i ^ (i >> 8) ^ (i >> 16))
	}
	port := &segmentedFeedTestPort{t: t, storage: storage, base: base, seq: 6}
	client := &mtkSerialClient{port: port}
	var got bytes.Buffer
	next, err := client.readMTKFeedRange(7, base, uint64(len(storage)), mtkLegacyEMMCPartUser, "BOOTIMG", &got)
	if err != nil || next != 10 || !bytes.Equal(got.Bytes(), storage) {
		t.Fatalf("read range: sequence=%d bytes=%d error=%v", next, got.Len(), err)
	}
	if _, err := client.readMTKFeedRange(next, base, 513, mtkLegacyEMMCPartUser, "unaligned", &got); err == nil {
		t.Fatal("unaligned read succeeded")
	}
}

func TestEMMCOutOfRange(t *testing.T) {
	for _, tc := range []struct {
		message string
		want    bool
	}{
		{"feed payload error: eMMC block read failed err=0xffffffff resp=0x80000900 cfg=0x00000199", true},
		{"eMMC block read failed resp=0x00000900", false},
		{"eMMC block read failed resp=0xinvalid!", false},
		{"LIBUSB_ERROR_IO", false},
		{"MSDC/eMMC init failed resp=0x80000900", false},
	} {
		if got := isEMMCOutOfRange(errors.New(tc.message)); got != tc.want {
			t.Errorf("%s: got %t, want %t", tc.message, got, tc.want)
		}
	}
}

// Model a sparse eMMC with the capacity reported by the actual J36 Ultra.
type partitionProbeTestPort struct {
	t        *testing.T
	response bytes.Buffer
	offsets  []uint64
	pmt      bool
	pmt11    []byte
}

func (p *partitionProbeTestPort) WriteAll(raw []byte, _ time.Duration) error {
	frame, err := decodeMTKFeedFrame(raw)
	if err != nil {
		return err
	}
	if frame.Type != mtkFeedFrameRead {
		p.t.Fatalf("partition probe sent non-read frame 0x%x", frame.Type)
	}
	offset := binary.LittleEndian.Uint64(frame.Payload)
	length := binary.LittleEndian.Uint32(frame.Payload[8:])
	p.offsets = append(p.offsets, offset)
	if frame.Seq != uint32(len(p.offsets)) || length == 0 || length > 0x10000 {
		p.t.Fatal("invalid read sequence or length")
	}
	if offset+uint64(length) > j36UltraObservedUserBytes {
		status := append([]byte{1, 0, 0, 0}, []byte("eMMC block read failed resp=0x80000900")...)
		p.response.Write(encodeMTKFeedFrame(mtkFeedFrameError, frame.Seq, status))
		return nil
	}
	payload := make([]byte, 12+int(length))
	binary.LittleEndian.PutUint64(payload, offset)
	binary.LittleEndian.PutUint32(payload[8:], length)
	data := payload[12:]
	if p.pmt11 != nil && offset == j36UltraObservedUserBytes-0x100000 {
		copy(data, p.pmt11)
	}
	if p.pmt && offset == j36UltraObservedUserBytes-0x100000 {
		copy(data, "3vTP")
		writePMTTestEntry(data[8:], "BOOTIMG", 0x900000, 0x3000000)
		writePMTTestEntry(data[104:], "USERDATA", 0x100000, 0xe8000000)
	}
	if !p.pmt && offset == 0x380000 {
		data[510], data[511] = 0x55, 0xaa
		data[450] = 0x83
		binary.LittleEndian.PutUint32(data[454:], 0x100)
		binary.LittleEndian.PutUint32(data[458:], 0x200)
	}
	p.response.Write(encodeMTKFeedFrame(mtkFeedFrameReadData, frame.Seq, payload))
	return nil
}

func (p *partitionProbeTestPort) ReadExact(n int, _ time.Duration) ([]byte, error) {
	if p.response.Len() < n {
		p.t.Fatalf("unexpected read of %d bytes", n)
	}
	return p.response.Next(n), nil
}

func (p *partitionProbeTestPort) DiscardInput(time.Duration) error { return nil }
func (p *partitionProbeTestPort) Close() error                     { return nil }

func TestJ36PartitionProbeUsesObservedCapacityAndExactPMT(t *testing.T) {
	port := &partitionProbeTestPort{t: t, pmt: true}
	client := &mtkSerialClient{port: port}
	parts, seq, err := client.readMTKFeedLivePartitions(1)
	if err != nil {
		t.Fatal(err)
	}
	want := []uint64{0, 0xe8fffe00, 0xe9000000, 0xe8f00000}
	if len(port.offsets) != len(want) || seq != 5 {
		t.Fatalf("unexpected probe sequence %x (next %d)", port.offsets, seq)
	}
	for i, offset := range want {
		if port.offsets[i] != offset {
			t.Fatalf("probe %d = 0x%x, want 0x%x", i, port.offsets[i], offset)
		}
	}
	boot, ok := findMTKLivePartition(parts, "BOOTIMG")
	if !ok || boot.Offset != 0x3000000 || boot.Source != "PMT@0xe8f00000" || len(parts) != 2 {
		t.Fatalf("incorrect live PMT result: %+v", parts)
	}
}

func TestJ36PartitionProbeUsesLegacyMBRWithoutBroadScan(t *testing.T) {
	port := &partitionProbeTestPort{t: t}
	client := &mtkSerialClient{port: port}
	parts, seq, err := client.readMTKFeedLivePartitions(1)
	if err != nil {
		t.Fatal(err)
	}
	if len(port.offsets) != 8 || seq != 9 || port.offsets[7] != 0x380000 {
		t.Fatalf("unexpected probe sequence %x (next %d)", port.offsets, seq)
	}
	if len(parts) != 3 || parts[0].Offset != 0x3a0000 || parts[0].Source != "MBR@0x380000" || parts[2].Source != "scatter-fallback" {
		t.Fatalf("incorrect legacy map: %+v", parts)
	}
}

func TestReadRawToFileResume(t *testing.T) {
	const base = 0x1f40000
	storage := make([]byte, 0x30800)
	for i := range storage {
		storage[i] = byte(i ^ (i >> 8) ^ (i >> 16))
	}
	output := filepath.Join(t.TempDir(), "readback.img")
	partial := fmt.Sprintf("%s.%x-%x.partial", output, base, len(storage))
	if err := os.WriteFile(output, []byte("original"), 0600); err != nil {
		t.Fatal(err)
	}
	port := &segmentedFeedTestPort{t: t, storage: storage, base: base, failReadAt: base + 0x20000}
	client := &mtkSerialClient{port: port}
	if err := readRawToFile(client, base, uint64(len(storage)), output, false); err == nil {
		t.Fatal("expected disconnect")
	}
	saved, err := os.ReadFile(partial)
	if err != nil || !bytes.Equal(saved, storage[:0x20000]) {
		t.Fatalf("partial prefix: %d bytes, error %v", len(saved), err)
	}
	original, err := os.ReadFile(output)
	if err != nil || string(original) != "original" {
		t.Fatal("original output replaced during incomplete read")
	}
	storage[0x10000] ^= 0xff
	client = &mtkSerialClient{port: &segmentedFeedTestPort{t: t, storage: storage, base: base}}
	if err := readRawToFile(client, base, uint64(len(storage)), output, true); err == nil {
		t.Fatal("resume accepted changed device")
	}
	storage[0x10000] ^= 0xff
	client = &mtkSerialClient{port: &segmentedFeedTestPort{t: t, storage: storage, base: base}}
	if err := readRawToFile(client, base, uint64(len(storage)), output, true); err != nil {
		t.Fatal(err)
	}
	actual, err := os.ReadFile(output)
	if err != nil || !bytes.Equal(actual, storage) {
		t.Fatalf("completed read: %d bytes, error %v", len(actual), err)
	}
	if _, err := os.Stat(partial); !os.IsNotExist(err) {
		t.Fatalf("partial still exists: %v", err)
	}
}

func TestDiamondLKTarget(t *testing.T) {
	for _, image := range []string{"diamond-lk.img", "diamond-lk-rust.img", "diamond-lk-headless.img", "diamond-lk-stock-recovery.img"} {
		cfg := config{}
		if !isJ36LKSlotImagePath(cfg, image) || isLegacyJ36LKSlotImagePath(cfg, image) {
			t.Fatal("incorrect LK classification")
		}
		if _, _, err := mtkFeedTargetOffset(cfg, image, mtkLegacyEMMCPartUser); err == nil {
			t.Fatal("implicit reference offset accepted")
		}
		cfg.rawOffset = "0x1d40000"
		if _, _, err := mtkFeedTargetOffset(cfg, image, mtkLegacyEMMCPartUser); err != nil {
			t.Fatal(err)
		}
		if _, _, err := mtkFeedTargetOffset(cfg, image, 1); err == nil {
			t.Fatal("non-USER partition accepted")
		}
		if err := validateJ36StockScatterFeedTarget(cfg, image, j36UltraScatterLKOffset, 0x28000); err != nil {
			t.Fatal(err)
		}
		if err := validateJ36StockScatterFeedTarget(cfg, image, j36UltraScatterBootImageOffset, 0x28000); err == nil {
			t.Fatal("BOOTIMG offset accepted for LK")
		}
		if applyDefaultMTKFeedReboot(&cfg, image) != "" || cfg.mtkFeedReboot {
			t.Fatal("LK rebooted before verification")
		}
	}
}

func TestVerifyAppsSlotReadsStockLayout(t *testing.T) {
	const firstEBR = 0x80000
	storage := make([]byte, firstEBR+512)
	for name, offset := range map[string]int{"MBR": 0, "EBR1": firstEBR} {
		table, err := os.ReadFile(filepath.Join("..", "..", "..", "analysis", "j36-ultra", name))
		if err != nil {
			t.Fatal(err)
		}
		copy(storage[offset:offset+512], table)
	}
	verify := func() error {
		port := &segmentedFeedTestPort{t: t, storage: storage}
		_, err := verifyAppsSlot(&mtkSerialClient{port: port}, 1)
		return err
	}
	if err := verify(); err != nil {
		t.Fatal(err)
	}
	storage[firstEBR+474] ^= 1
	if verify() == nil {
		t.Fatal("accepted altered slot length")
	}
}
