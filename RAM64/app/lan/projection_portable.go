//go:build !amd64 && (!cgo || !arm64)

package lan

func projectRows(out, x []float32, packed []byte, scales []float32) {
	projectPortable(out, x, packed, scales)
}
