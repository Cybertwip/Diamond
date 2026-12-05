package main

import (
	"encoding/binary"
	"errors"
	"flag"
	"fmt"
	"io"
	"log"
	"net"
	"net/http"
	"os"
	"os/signal"
	"path/filepath"
	"strings"
	"syscall"
	"time"
)

const (
	tftpBlockSize  = 512
	dhcpServerPort = 67
	dhcpClientPort = 68
)

type config struct {
	root     string
	pxeRoot  string
	listenIP net.IP
	leaseIP  net.IP
	bootFile string
	runDHCP  bool
	tftpPort int
	httpPort int
}

func main() {
	if err := run(); err != nil {
		log.Fatalf("boot: %v", err)
	}
}

func run() error {
	exe, err := os.Executable()
	if err != nil {
		return err
	}
	defaultRoot := filepath.Dir(exe)

	var root, listen, lease, bootFile string
	var runDHCP bool
	var tftpPort, httpPort int
	flag.StringVar(&root, "root", defaultRoot, "Minos VII real-PC package root")
	flag.StringVar(&listen, "listen", "", "server IPv4 address; defaults to the first non-loopback interface")
	flag.StringVar(&lease, "lease", "", "DHCP lease IPv4 address to offer; defaults to x.x.x.200 on the server subnet")
	flag.StringVar(&bootFile, "boot-file", "", "PXE boot filename relative to the pxe directory")
	flag.BoolVar(&runDHCP, "dhcp", true, "serve DHCP offers in addition to TFTP/HTTP")
	flag.IntVar(&tftpPort, "tftp-port", 69, "TFTP UDP port")
	flag.IntVar(&httpPort, "http-port", 8088, "HTTP port for iPXE/manual fetches")
	flag.Parse()

	listenIP := net.ParseIP(listen).To4()
	if listenIP == nil {
		listenIP, err = defaultIPv4()
		if err != nil {
			return err
		}
	}

	leaseIP := net.ParseIP(lease).To4()
	if leaseIP == nil {
		leaseIP = defaultLease(listenIP)
	}

	root, err = filepath.Abs(root)
	if err != nil {
		return err
	}
	pxeRoot := filepath.Join(root, "pxe")
	if st, statErr := os.Stat(pxeRoot); statErr != nil || !st.IsDir() {
		pxeRoot = root
	}

	if bootFile == "" {
		bootFile = detectBootFile(pxeRoot)
	}

	cfg := config{
		root:     root,
		pxeRoot:  pxeRoot,
		listenIP: listenIP,
		leaseIP:  leaseIP,
		bootFile: bootFile,
		runDHCP:  runDHCP,
		tftpPort: tftpPort,
		httpPort: httpPort,
	}

	log.Printf("Minos VII boot server")
	log.Printf("  package: %s", cfg.root)
	log.Printf("  pxe root: %s", cfg.pxeRoot)
	log.Printf("  listen: %s", cfg.listenIP)
	log.Printf("  lease: %s", cfg.leaseIP)
	log.Printf("  boot file: %s", cfg.bootFile)
	if !fileExists(filepath.Join(cfg.pxeRoot, filepath.FromSlash(cfg.bootFile))) {
		log.Printf("  warning: %s is not present. Install GRUB netboot files with:", cfg.bootFile)
		log.Printf("           grub-mknetdir --net-directory=%s --subdir=boot/grub", cfg.pxeRoot)
		log.Printf("           or copy an x86_64 UEFI PXE loader to %s", filepath.Join(cfg.pxeRoot, filepath.FromSlash(cfg.bootFile)))
	}

	if err := startHTTP(cfg); err != nil {
		return err
	}
	if err := startTFTP(cfg); err != nil {
		return err
	}
	if cfg.runDHCP {
		if err := startDHCP(cfg); err != nil {
			return err
		}
	}

	log.Printf("Ready. Network-boot the target machine on the same isolated LAN.")
	ch := make(chan os.Signal, 1)
	signal.Notify(ch, os.Interrupt, syscall.SIGTERM)
	<-ch
	return nil
}

func defaultIPv4() (net.IP, error) {
	ifaces, err := net.Interfaces()
	if err != nil {
		return nil, err
	}
	for _, iface := range ifaces {
		if iface.Flags&net.FlagUp == 0 || iface.Flags&net.FlagLoopback != 0 {
			continue
		}
		addrs, err := iface.Addrs()
		if err != nil {
			continue
		}
		for _, addr := range addrs {
			var ip net.IP
			switch v := addr.(type) {
			case *net.IPNet:
				ip = v.IP
			case *net.IPAddr:
				ip = v.IP
			}
			if ip4 := ip.To4(); ip4 != nil {
				return ip4, nil
			}
		}
	}
	return nil, errors.New("no non-loopback IPv4 interface found; pass -listen")
}

func defaultLease(server net.IP) net.IP {
	return net.IPv4(server[0], server[1], server[2], 200).To4()
}

func detectBootFile(root string) string {
	for _, name := range []string{
		"bootx64.efi",
		"grubnetx64.efi",
		"grub/bootx64.efi",
		"boot/grub/x86_64-efi/core.efi",
		"ipxe.efi",
		"undionly.kpxe",
	} {
		if fileExists(filepath.Join(root, filepath.FromSlash(name))) {
			return name
		}
	}
	return "bootx64.efi"
}

func fileExists(path string) bool {
	st, err := os.Stat(path)
	return err == nil && !st.IsDir()
}

func startHTTP(cfg config) error {
	addr := fmt.Sprintf("%s:%d", cfg.listenIP, cfg.httpPort)
	server := &http.Server{
		Addr:              addr,
		Handler:           http.FileServer(http.Dir(cfg.root)),
		ReadHeaderTimeout: 5 * time.Second,
	}
	go func() {
		log.Printf("HTTP serving %s at http://%s/", cfg.root, addr)
		if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
			log.Printf("HTTP stopped: %v", err)
		}
	}()
	return nil
}

func startTFTP(cfg config) error {
	addr := &net.UDPAddr{IP: cfg.listenIP, Port: cfg.tftpPort}
	conn, err := net.ListenUDP("udp4", addr)
	if err != nil {
		return fmt.Errorf("TFTP bind %s: %w", addr, err)
	}
	go func() {
		defer conn.Close()
		log.Printf("TFTP serving %s on %s", cfg.pxeRoot, addr)
		buf := make([]byte, 1500)
		for {
			n, client, err := conn.ReadFromUDP(buf)
			if err != nil {
				log.Printf("TFTP read: %v", err)
				return
			}
			if n < 4 || binary.BigEndian.Uint16(buf[0:2]) != 1 {
				continue
			}
			name, mode, ok := parseTFTPRequest(buf[2:n])
			if !ok || !strings.EqualFold(mode, "octet") {
				continue
			}
			go serveTFTPRead(cfg.pxeRoot, name, client)
		}
	}()
	return nil
}

func parseTFTPRequest(data []byte) (string, string, bool) {
	parts := strings.Split(string(data), "\x00")
	if len(parts) < 2 || parts[0] == "" {
		return "", "", false
	}
	return parts[0], parts[1], true
}

func cleanTFTPPath(root, name string) (string, error) {
	name = strings.ReplaceAll(name, "\\", "/")
	name = strings.TrimPrefix(name, "/")
	clean := filepath.Clean(filepath.FromSlash(name))
	if clean == "." || strings.HasPrefix(clean, ".."+string(filepath.Separator)) || clean == ".." {
		return "", fmt.Errorf("invalid TFTP path %q", name)
	}
	full := filepath.Join(root, clean)
	rel, err := filepath.Rel(root, full)
	if err != nil || strings.HasPrefix(rel, "..") {
		return "", fmt.Errorf("invalid TFTP path %q", name)
	}
	return full, nil
}

func serveTFTPRead(root, name string, client *net.UDPAddr) {
	path, err := cleanTFTPPath(root, name)
	if err != nil {
		log.Printf("TFTP reject %s: %v", client, err)
		return
	}
	file, err := os.Open(path)
	if err != nil {
		log.Printf("TFTP missing %s: %v", name, err)
		sendTFTPError(client, 1, "file not found")
		return
	}
	defer file.Close()

	conn, err := net.DialUDP("udp4", nil, client)
	if err != nil {
		log.Printf("TFTP dial %s: %v", client, err)
		return
	}
	defer conn.Close()

	log.Printf("TFTP %s -> %s", name, client)
	block := uint16(1)
	data := make([]byte, tftpBlockSize)
	for {
		n, readErr := io.ReadFull(file, data)
		if readErr == io.EOF {
			n = 0
		} else if readErr == io.ErrUnexpectedEOF {
			// n already contains the short final block.
		} else if readErr != nil {
			log.Printf("TFTP read %s: %v", name, readErr)
			return
		}

		packet := make([]byte, 4+n)
		binary.BigEndian.PutUint16(packet[0:2], 3)
		binary.BigEndian.PutUint16(packet[2:4], block)
		copy(packet[4:], data[:n])
		if err := sendTFTPBlock(conn, packet, block); err != nil {
			log.Printf("TFTP send %s block %d: %v", name, block, err)
			return
		}
		if n < tftpBlockSize {
			return
		}
		block++
	}
}

func sendTFTPBlock(conn *net.UDPConn, packet []byte, block uint16) error {
	ack := make([]byte, 4)
	for try := 0; try < 5; try++ {
		if _, err := conn.Write(packet); err != nil {
			return err
		}
		_ = conn.SetReadDeadline(time.Now().Add(2 * time.Second))
		n, err := conn.Read(ack)
		if err != nil {
			continue
		}
		if n == 4 && binary.BigEndian.Uint16(ack[0:2]) == 4 &&
			binary.BigEndian.Uint16(ack[2:4]) == block {
			return nil
		}
	}
	return errors.New("ack timeout")
}

func sendTFTPError(client *net.UDPAddr, code uint16, message string) {
	conn, err := net.DialUDP("udp4", nil, client)
	if err != nil {
		return
	}
	defer conn.Close()
	packet := make([]byte, 4+len(message)+1)
	binary.BigEndian.PutUint16(packet[0:2], 5)
	binary.BigEndian.PutUint16(packet[2:4], code)
	copy(packet[4:], message)
	_, _ = conn.Write(packet)
}

func startDHCP(cfg config) error {
	addr := &net.UDPAddr{IP: cfg.listenIP, Port: dhcpServerPort}
	conn, err := net.ListenUDP("udp4", addr)
	if err != nil {
		return fmt.Errorf("DHCP bind %s: %w (try sudo, or pass -dhcp=false)", addr, err)
	}
	go func() {
		defer conn.Close()
		log.Printf("DHCP serving PXE offers on %s", addr)
		buf := make([]byte, 1500)
		for {
			n, client, err := conn.ReadFromUDP(buf)
			if err != nil {
				log.Printf("DHCP read: %v", err)
				return
			}
			if n < 240 || buf[0] != 1 {
				continue
			}
			msgType := dhcpMessageType(buf[:n])
			if msgType != 1 && msgType != 3 {
				continue
			}
			replyType := byte(2)
			if msgType == 3 {
				replyType = 5
			}
			reply := buildDHCPReply(buf[:n], cfg, replyType)
			dst := &net.UDPAddr{IP: net.IPv4bcast, Port: dhcpClientPort}
			if client.IP != nil && !client.IP.IsUnspecified() && client.Port != 0 {
				dst = &net.UDPAddr{IP: client.IP, Port: dhcpClientPort}
			}
			if _, err := conn.WriteToUDP(reply, dst); err != nil {
				log.Printf("DHCP write: %v", err)
			} else if replyType == 2 {
				log.Printf("DHCP offer %s boot=%s", cfg.leaseIP, cfg.bootFile)
			} else {
				log.Printf("DHCP ack %s boot=%s", cfg.leaseIP, cfg.bootFile)
			}
		}
	}()
	return nil
}

func dhcpMessageType(packet []byte) byte {
	options := packet[240:]
	for i := 0; i < len(options); {
		code := options[i]
		i++
		if code == 0 {
			continue
		}
		if code == 255 || i >= len(options) {
			break
		}
		l := int(options[i])
		i++
		if i+l > len(options) {
			break
		}
		if code == 53 && l == 1 {
			return options[i]
		}
		i += l
	}
	return 0
}

func buildDHCPReply(req []byte, cfg config, msgType byte) []byte {
	reply := make([]byte, 240, 512)
	reply[0] = 2
	reply[1] = req[1]
	reply[2] = req[2]
	reply[3] = req[3]
	copy(reply[4:8], req[4:8])
	copy(reply[10:12], req[10:12])
	copy(reply[16:20], cfg.leaseIP.To4())
	copy(reply[20:24], cfg.listenIP.To4())
	copy(reply[28:44], req[28:44])
	copyFixed(reply[108:236], cfg.bootFile)
	copy(reply[236:240], []byte{99, 130, 83, 99})

	appendOpt := func(code byte, data []byte) {
		reply = append(reply, code, byte(len(data)))
		reply = append(reply, data...)
	}
	appendOpt(53, []byte{msgType})
	appendOpt(54, cfg.listenIP.To4())
	appendOpt(51, []byte{0, 1, 81, 128}) // 86400 seconds
	appendOpt(1, []byte{255, 255, 255, 0})
	appendOpt(3, cfg.listenIP.To4())
	appendOpt(6, cfg.listenIP.To4())
	appendOpt(28, []byte{cfg.listenIP[0], cfg.listenIP[1], cfg.listenIP[2], 255})
	appendOpt(66, []byte(cfg.listenIP.String()))
	appendOpt(67, []byte(cfg.bootFile))
	appendOpt(60, []byte("PXEClient"))
	reply = append(reply, 255)
	return reply
}

func copyFixed(dst []byte, s string) {
	if len(s) > len(dst) {
		s = s[:len(dst)]
	}
	copy(dst, s)
}
