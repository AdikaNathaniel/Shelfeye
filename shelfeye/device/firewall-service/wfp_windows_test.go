//go:build windows && (amd64 || arm64)

package main

import (
	"testing"
	"unsafe"
)

func TestWindowsLayouts(t *testing.T) {
	var session wfpSession
	var filter wfpFilter
	var neighbor ipNeighbor
	if unsafe.Sizeof(session) != 72 || unsafe.Sizeof(wfpCondition{}) != 40 ||
		unsafe.Sizeof(filter) != 200 || unsafe.Offsetof(filter.Conditions) != 120 ||
		unsafe.Offsetof(filter.Action) != 128 || unsafe.Offsetof(filter.ID) != 176 ||
		unsafe.Sizeof(neighbor) != 88 || unsafe.Offsetof(neighbor.PhysicalAddress) != 40 {
		t.Fatal("Windows structure sizes or alignment differ from the Windows SDK")
	}
}
