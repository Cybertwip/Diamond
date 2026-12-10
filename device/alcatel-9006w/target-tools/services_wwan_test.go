// SPDX-License-Identifier: MPL-2.0 OR GPL-2.0-or-later
//go:build linux

package main

import (
	"errors"
	"fmt"
	"os"
	"path/filepath"
	"strings"
	"testing"
)

func modemFixtureFile(t *testing.T, path, content string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(path), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.WriteFile(path, []byte(content), 0644); err != nil {
		t.Fatal(err)
	}
}

func modemFixtureLink(t *testing.T, target, link string) {
	t.Helper()
	if err := os.MkdirAll(filepath.Dir(link), 0755); err != nil {
		t.Fatal(err)
	}
	if err := os.Symlink(target, link); err != nil {
		t.Fatal(err)
	}
}

func modemSysfsFixture(t *testing.T) (string, string, string) {
	t.Helper()
	root := t.TempDir()
	physical := filepath.Join(root, "devices/platform/soc/4080000.remoteproc")
	instance := filepath.Join(physical, "remoteproc/remoteproc1")
	modemFixtureFile(t, filepath.Join(physical, "of_node/compatible"), "qcom,msm8916-mss-pil\x00")
	modemFixtureFile(t, filepath.Join(instance, "state"), "running\n")
	modemFixtureLink(t, physical, filepath.Join(instance, "device"))
	processor := filepath.Join(root, "class/remoteproc/remoteproc1")
	modemFixtureLink(t, instance, processor)
	return root, physical, processor
}

func addWWANFixture(t *testing.T, root, physical, name, kind string) string {
	t.Helper()
	path := filepath.Join(physical, "wwan/wwan0", name)
	modemFixtureFile(t, filepath.Join(path, "type"), kind+"\n")
	modemFixtureLink(t, path, filepath.Join(root, "class/wwan", name))
	return path
}

func TestModemPortScanUsesPlatformParentAndExcludesOtherDevices(t *testing.T) {
	root, physical, processor := modemSysfsFixture(t)
	qmi := addWWANFixture(t, root, physical, "wwan0qmi0", "QMI")
	addWWANFixture(t, root, physical, "wwan0at0", "AT")
	addWWANFixture(t, root, physical, "wwan0qmi1", "AT") // inconsistent kernel type
	addWWANFixture(t, root, physical+"-unrelated", "wwan1qmi0", "QMI")
	addWWANFixture(t, root, filepath.Join(root, "devices/pci/other"), "wwan2qmi0", "QMI")
	addWWANFixture(t, root, physical, "wwan0mbim0", "MBIM")
	dmux := filepath.Join(physical, "4080000.remoteproc:bam-dmux")
	net := filepath.Join(dmux, "net/wwan0")
	modemFixtureFile(t, filepath.Join(net, "uevent"), "")
	modemFixtureLink(t, dmux, filepath.Join(net, "device"))
	driver := filepath.Join(root, "bus/platform/drivers/bam-dmux")
	if err := os.MkdirAll(driver, 0755); err != nil {
		t.Fatal(err)
	}
	modemFixtureLink(t, driver, filepath.Join(dmux, "driver"))
	modemFixtureLink(t, net, filepath.Join(root, "class/net/wwan0"))
	modemFixtureFile(t, filepath.Join(root, "devices/platform/wifi/net/wlan0/uevent"), "")
	modemFixtureLink(t, filepath.Join(root, "devices/platform/wifi/net/wlan0"), filepath.Join(root, "class/net/wlan0"))
	ports, err := scanModemPorts(root, processor)
	if err != nil {
		t.Fatal(err)
	}
	if len(ports) != 3 || ports[0].key() != "net/wwan0" || ports[1].key() != "wwan/wwan0at0" || ports[2].sysfs != qmi {
		t.Fatalf("wrong physical ports: %+v", ports)
	}
	modemFixtureFile(t, filepath.Join(physical, "of_node/compatible"), "qcom,pronto-v2-pil\x00")
	if _, err := scanModemPorts(root, processor); err == nil {
		t.Fatal("accepted a changed processor identity")
	}
}

func TestModemPortScanIsBounded(t *testing.T) {
	root, physical, processor := modemSysfsFixture(t)
	for index := 0; index < 33; index++ {
		addWWANFixture(t, root, physical, fmt.Sprintf("wwan0qmi%d", index), "QMI")
	}
	if _, err := scanModemPorts(root, processor); err == nil {
		t.Fatal("accepted unbounded modem port set")
	}
}

func classifiedModemProperties(p modemPort) []byte {
	return []byte("ID_MM_CANDIDATE=1\nID_MM_QCOM_SOC=1\nID_MM_PHYSDEV_UID=qcom-soc\nSUBSYSTEM=" + p.subsystem + "\nDEVNAME=/dev/" + p.name + "\n")
}

func TestModemPortDiscoveryWaitsForClassificationAndRealNodeAndRetriggersHotplug(t *testing.T) {
	port := modemPort{"wwan", "wwan0qmi0", "/sys/devices/platform/modem/wwan/wwan0/wwan0qmi0"}
	var events []string
	triggers := 0
	classified, nodeReady := false, false
	ops := modemPortOperations{
		trigger: func(p modemPort) error {
			if p != port {
				t.Fatal(p)
			}
			triggers++
			return nil
		},
		properties: func(p modemPort) ([]byte, error) {
			if !classified {
				return []byte("SUBSYSTEM=wwan\n"), nil
			}
			return classifiedModemProperties(p), nil
		},
		nodeReady: func(modemPort) bool { return nodeReady },
		report:    func(action string, p modemPort) error { events = append(events, p.event(action)); return nil },
	}
	discovery := modemPortDiscovery{}
	discovery.update([]modemPort{port}, ops)
	if triggers != 1 || len(events) != 0 {
		t.Fatal("reported an unclassified interface")
	}
	// A port can disappear before it was registered. Its next appearance
	// still needs a new coldplug event, rather than a stale triggered bit.
	discovery.update(nil, ops)
	discovery.update([]modemPort{port}, ops)
	if triggers != 2 {
		t.Fatal("lost repeated hotplug of an unclassified port")
	}
	classified = true
	discovery.update([]modemPort{port}, ops)
	if len(events) != 0 {
		t.Fatal("reported missing control device")
	}
	nodeReady = true
	status := discovery.update([]modemPort{port}, ops)
	discovery.update([]modemPort{port}, ops)
	if len(events) != 1 || events[0] != "action=add,subsystem=wwan,name=wwan0qmi0,uid=qcom-soc" {
		t.Fatal(events)
	}
	if !strings.Contains(status, "registration and signal are measured separately") {
		t.Fatal(status)
	}
	discovery.update(nil, ops)
	if len(events) != 2 || events[1] != "action=remove,subsystem=wwan,name=wwan0qmi0,uid=qcom-soc" {
		t.Fatal(events)
	}
}

func TestModemPortClassificationRejectsWrongNodeIgnoredAndDuplicateMetadata(t *testing.T) {
	port := modemPort{"wwan", "wwan0qmi0", "/sys/devices/modem"}
	valid := string(classifiedModemProperties(port))
	if !modemPortClassified([]byte(valid), port) {
		t.Fatal("valid packaged classification rejected")
	}
	for _, bad := range []string{
		strings.Replace(valid, "ID_MM_QCOM_SOC=1", "ID_MM_QCOM_SOC=0", 1),
		strings.Replace(valid, "/dev/wwan0qmi0", "/dev/ttyGS0", 1),
		strings.Replace(valid, "SUBSYSTEM=wwan", "SUBSYSTEM=net", 1),
		valid + "ID_MM_CANDIDATE=1\n", valid + "ID_MM_DEVICE_IGNORE=1\n", valid + "ID_MM_PORT_IGNORE=1\n",
		strings.Repeat("x", 65537),
	} {
		if modemPortClassified([]byte(bad), port) {
			t.Fatalf("accepted classification %q", bad[:min(len(bad), 150)])
		}
	}
}

func TestModemDeviceNodesRequireExactCharacterIdentityWithoutOpening(t *testing.T) {
	path := t.TempDir()
	port := modemPort{"wwan", "null", path}
	modemFixtureFile(t, filepath.Join(path, "dev"), "1:3\n")
	if !modemPortNodeReady("/dev", port) {
		t.Fatal("actual matching character node rejected")
	}
	modemFixtureFile(t, filepath.Join(path, "dev"), "1:5\n")
	if modemPortNodeReady("/dev", port) {
		t.Fatal("wrong character identity accepted")
	}
	dev := t.TempDir()
	modemFixtureFile(t, filepath.Join(path, "dev"), "1:3\n")
	modemFixtureFile(t, filepath.Join(dev, "null"), "")
	if modemPortNodeReady(dev, port) {
		t.Fatal("regular file accepted as modem control")
	}
	if err := os.Remove(filepath.Join(dev, "null")); err != nil {
		t.Fatal(err)
	}
	modemFixtureLink(t, "/dev/null", filepath.Join(dev, "null"))
	if modemPortNodeReady(dev, port) {
		t.Fatal("symlink accepted as modem control")
	}
}

func TestModemRuleStagingAllowsMetadataButNoNetworkRenamingOrHelpers(t *testing.T) {
	names := []string{"77-mm-qcom-soc.rules", "80-mm-candidate.rules"}
	valid := "ACTION!=\"add|change\", GOTO=\"end\"\nSUBSYSTEM==\"wwan\", ENV{ID_MM_CANDIDATE}=\"1\"\nLABEL=\"end\"\n"
	for _, action := range []string{"", `NAME="other0"`, `RUN+="/usr/bin/helper"`, `ATTR{state}="start"`, `OWNER="nobody"`, `IMPORT{program}="/bin/probe"`, `RUN+="/bin/helper==value"`} {
		t.Run(action, func(t *testing.T) {
			source, destination := t.TempDir(), filepath.Join(t.TempDir(), "rules")
			for _, name := range names {
				modemFixtureFile(t, filepath.Join(source, name), valid+action+"\n")
			}
			err := prepareModemUdevRules(source, destination)
			if (err == nil) != (action == "") {
				t.Fatalf("action %q: %v", action, err)
			}
		})
	}
	source, destination := t.TempDir(), t.TempDir()
	for _, name := range names {
		modemFixtureFile(t, filepath.Join(source, name), valid)
	}
	modemFixtureFile(t, filepath.Join(destination, "99-rename.rules"), `NAME="other0"`)
	if err := prepareModemUdevRules(source, destination); err == nil {
		t.Fatal("extra active udev rules accepted")
	}
}

func TestActualPackagedModemRulesAreMetadataOnly(t *testing.T) {
	source := os.Getenv("ALCATEL_TEST_UDEV_RULES")
	if source == "" {
		t.Skip("set ALCATEL_TEST_UDEV_RULES to validate authenticated package rules")
	}
	if err := prepareModemUdevRules(source, filepath.Join(t.TempDir(), "rules")); err != nil {
		t.Fatal(err)
	}
}

func TestModemRejectedEventIsRetriedWithoutRecoldplug(t *testing.T) {
	port := modemPort{"wwan", "wwan0qmi0", "/sys/devices/modem"}
	triggers, adds := 0, 0
	discovery := modemPortDiscovery{}
	ops := modemPortOperations{
		trigger:    func(modemPort) error { triggers++; return nil },
		properties: func(p modemPort) ([]byte, error) { return classifiedModemProperties(p), nil },
		nodeReady:  func(modemPort) bool { return true },
		report: func(string, modemPort) error {
			adds++
			if adds == 1 {
				return errors.New("manager not ready")
			}
			return nil
		},
	}
	discovery.update([]modemPort{port}, ops)
	discovery.update([]modemPort{port}, ops)
	if triggers != 1 || adds != 2 || len(discovery.known) != 1 {
		t.Fatalf("triggers %d, adds %d, known %d", triggers, adds, len(discovery.known))
	}
}
