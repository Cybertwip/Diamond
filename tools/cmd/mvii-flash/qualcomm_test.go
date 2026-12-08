package main

import "testing"

func TestQualcommDispatchNeverUsesMTKPath(t *testing.T) {
	cases := []struct {
		args []string
		want bool
	}{
		{[]string{"qdl", "list"}, true},
		{[]string{"-backend", "qdl", "-list"}, true},
		{[]string{"--backend=qualcomm-edl", "-h"}, true},
		{[]string{"-backend", "mtk-serial", "--backend=qdl", "boot.img", "-device", "/dev/ttyUSB0"}, true},
		{[]string{"-target", "j36", "-target=alcatel-9006w", "-list"}, true},
		{[]string{"-backend", "auto", "-programmer", "loader.mbn"}, true},
		{[]string{"-target", "alcatel-9006w", "-list"}, true},
		{[]string{"read", "-backend", "qdl", "-programmer", "loader.mbn"}, true},
		{[]string{"-backend", "mtk-serial", "-programmer", "loader.mbn"}, true}, // rejected by qdl option validation
		{[]string{"-target", "alcatel-9006w", "-backend", "fastboot", "-image", "boot.img"}, false},
		{[]string{"read", "-device", "/dev/cu.usbmodem123", "-address", "0"}, false},
		{[]string{"-backend", "mtk-serial", "-image", "boot.img"}, false},
		{[]string{"-list"}, false},
		{nil, false},
	}
	for _, tt := range cases {
		if got := isQualcommInvocation(tt.args); got != tt.want {
			t.Errorf("isQualcommInvocation(%q) = %v, want %v", tt.args, got, tt.want)
		}
	}
}

func TestAlcatelFastbootNeverSelectsJ36DefaultImage(t *testing.T) {
	for _, cfg := range []config{
		{target: "alcatel-9006w", backend: "fastboot"},
		{target: "alcatel-9006w", backend: "fastboot", image: "boot.img"},
		{target: "alcatel-9006w", backend: "mtk-serial", image: "boot.img", partitionExplicit: true},
		{target: "alcatel-9006w", backend: "fastboot", image: "boot.img", partitionExplicit: true, rawOffset: "0x1f40000"},
	} {
		if err := flashAlcatelFastboot(cfg); err == nil {
			t.Fatalf("unsafe/incomplete Alcatel configuration accepted: %+v", cfg)
		}
	}
}
