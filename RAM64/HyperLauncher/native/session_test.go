//go:build !android

package main

import "testing"

func TestSplit(t *testing.T) {
	args, err := split("abc 'a b' \"\"")
	if err != nil || len(args) != 3 || args[1] != "a b" || args[2] != "" {
		t.Fatal(args, err)
	}
}
