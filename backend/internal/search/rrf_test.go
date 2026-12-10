package search

import (
	"math"
	"testing"
)

func TestFuse(t *testing.T) {
	out := Fuse(60, []string{"a", "b", "a"}, []string{"b", "c"})
	if len(out) != 3 || out[0].ID != "b" || out[1].ID != "a" || out[2].ID != "c" {
		t.Fatalf("unexpected order: %+v", out)
	}
	want := 1.0/62 + 1.0/61
	if math.Abs(out[0].Score-want) > 1e-12 {
		t.Fatalf("unexpected score: %+v", out[0])
	}
}
func TestFuseTieAndEmpty(t *testing.T) {
	out := Fuse(0, []string{"b"}, []string{"a"})
	if len(out) != 2 || out[0].ID != "a" {
		t.Fatalf("unexpected tie: %+v", out)
	}
	if len(Fuse(60)) != 0 {
		t.Fatal("expected empty")
	}
}
