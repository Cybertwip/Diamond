package imageplan

import (
	"bytes"
	"testing"
)

func manifest(t *testing.T, b []byte) Manifest {
	t.Helper()
	m, e := Hash(bytes.NewReader(b), uint64(len(b)))
	if e != nil {
		t.Fatal(e)
	}
	return m
}
func TestUnknownBaselineNeverSkips(t *testing.T) {
	m := manifest(t, make([]byte, 2*BlockBytes+7))
	p, e := Compare(m, nil)
	if e != nil || p.BaselineKnown || p.Bytes != m.Size || p.UnchangedBytes != 0 || len(p.Ranges) != 1 {
		t.Fatalf("%+v %v", p, e)
	}
}
func TestChangedAndTail(t *testing.T) {
	b := make([]byte, 3*BlockBytes+7)
	old := manifest(t, b)
	b[BlockBytes] = 1
	b[len(b)-1] = 2
	new := manifest(t, b)
	p, e := Compare(new, &old)
	if e != nil || !p.BaselineKnown || p.Bytes != BlockBytes+7 || len(p.Ranges) != 2 || p.Ranges[0].Offset != BlockBytes || p.Ranges[1].Length != 7 {
		t.Fatalf("%+v %v", p, e)
	}
}
func TestSame(t *testing.T) {
	m := manifest(t, []byte("image"))
	p, e := Compare(m, &m)
	if e != nil || p.Bytes != 0 || p.UnchangedBytes != m.Size {
		t.Fatal(p, e)
	}
}
func TestReadBounds(t *testing.T) {
	for _, n := range []uint64{0, 1, 3} {
		if _, e := Hash(bytes.NewReader([]byte("ab")), n); e == nil {
			t.Fatalf("accepted size %d", n)
		}
	}
}
func TestBadGeometry(t *testing.T) {
	a := manifest(t, []byte("a"))
	b := manifest(t, []byte("ab"))
	if _, e := Compare(a, &b); e == nil {
		t.Fatal("accepted length mismatch")
	}
}
func TestUpdateReusesOnlyCompleteMatchingPrefix(t *testing.T) {
	data := make([]byte, 2*BlockBytes+512)
	short, long := manifest(t, data[:BlockBytes+512]), manifest(t, data)
	for _, pair := range [][2]Manifest{{short, long}, {long, short}} {
		p, err := CompareUpdate(pair[0], &pair[1])
		if err != nil || p.UnchangedBytes != BlockBytes || p.Bytes != pair[0].Size-BlockBytes ||
			len(p.Ranges) != 1 || p.Ranges[0].Offset != BlockBytes {
			t.Fatal(p, err)
		}
	}
}
func TestGroupsBounded(t *testing.T) {
	m := Manifest{Size: GroupBytes + BlockBytes, Blocks: make([][32]byte, GroupBytes/BlockBytes+1)}
	p, e := Compare(m, nil)
	if e != nil || len(p.Ranges) != 2 || p.Ranges[0].Length != GroupBytes || p.Ranges[1].Offset != GroupBytes {
		t.Fatal(p, e)
	}
}
