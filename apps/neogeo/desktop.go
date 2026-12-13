//go:build windows || darwin

package main

/*
void neoWindow(void);
*/
import "C"
import "runtime"

func main() {
	runtime.LockOSThread()
	neoStart(nil)
	C.neoWindow()
}
