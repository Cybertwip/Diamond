package main

import (
	"testing"
	"testing/fstest"
)

func TestBatteryReportsKernelCapacity(t *testing.T) {
	f := fstest.MapFS{batteryPath + "capacity": {Data: []byte("62\n")}, batteryPath + "current_now": {Data: []byte("-121000\n")}, batteryPath + "present": {Data: []byte("1\n")}}
	r := batteryReport(f)
	if r["capacity_percent"] != int64(62) || r["current_now"] != int64(-121000) || r["capacity_source"] != "kernel-capacity" {
		t.Fatal(r)
	}
}

func TestBatteryNeverInventsPercentage(t *testing.T) {
	for _, v := range []string{"", "101", "-1", "invalid"} {
		f := fstest.MapFS{batteryPath + "capacity": {Data: []byte(v)}, batteryPath + "voltage_now": {Data: []byte("3700000\n")}}
		if r := batteryReport(f); r["capacity_percent"] != nil {
			t.Fatal(r)
		}
	}
	f := fstest.MapFS{batteryPath + "capacity": {Data: []byte("80\n")}, batteryPath + "present": {Data: []byte("0\n")}}
	if r := batteryReport(f); r["capacity_percent"] != nil {
		t.Fatal(r)
	}
}

func TestBatteryStartupAndEmpty(t *testing.T) {
	f := fstest.MapFS{
		batteryPath + "capacity":    {Data: []byte("0\n")},
		batteryPath + "voltage_now": {Data: []byte("0\n")},
		batteryPath + "present":     {Data: []byte("1\n")},
	}
	if r := batteryReport(f); r["capacity_percent"] != nil || r["capacity_source"] != "unavailable" {
		t.Fatal(r)
	}
	f[batteryPath+"voltage_now"].Data = []byte("3300000\n")
	if r := batteryReport(f); r["capacity_percent"] != int64(0) || r["capacity_source"] != "kernel-capacity" {
		t.Fatal(r)
	}
}
