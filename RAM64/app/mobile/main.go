// Shared C ABI for Swift and the Android foreground service.
package main

import "C"
import "diamond/ram64/lan"

var worker lan.Worker

//export RAM64Configure
func RAM64Configure(cpus, mib C.int) { worker.Configure(lan.Limits{CPUs: int(cpus), MiB: int(mib)}) }

//export RAM64Found
func RAM64Found(host *C.char, port C.int) { worker.Found(C.GoString(host), int(port)) }

//export RAM64Snapshot
func RAM64Snapshot() *C.char { return C.CString(worker.JSON()) }

func main() {}
