package lan

import "golang.org/x/sys/cpu"

//go:noescape
func projectAVX2(out, x *float32, packed *byte, scales *float32, rows, width int)

func projectRows(out, x []float32, packed []byte, scales []float32) {
	if cpu.X86.HasAVX2 && cpu.X86.HasFMA {
		projectAVX2(&out[0], &x[0], &packed[0], &scales[0], len(out), len(x))
		return
	}
	projectPortable(out, x, packed, scales)
}
