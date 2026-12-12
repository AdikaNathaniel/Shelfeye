//go:build windows && (amd64 || arm64)

package main

import (
	"errors"
	"fmt"
	"runtime"
	"unsafe"

	"golang.org/x/sys/windows"
)

var (
	wfpDLL      = windows.NewLazySystemDLL("fwpuclnt.dll")
	openEngine  = wfpDLL.NewProc("FwpmEngineOpen0")
	closeEngine = wfpDLL.NewProc("FwpmEngineClose0")
	addFilter   = wfpDLL.NewProc("FwpmFilterAdd0")
	getFilter   = wfpDLL.NewProc("FwpmFilterGetById0")
	freeMemory  = wfpDLL.NewProc("FwpmFreeMemory0")
)

type wfpDisplay struct{ Name, Description *uint16 }

type wfpSession struct {
	Key       windows.GUID
	Display   wfpDisplay
	Flags     uint32
	TimeoutMS uint32
	ProcessID uint32
	SID       *windows.SID
	Username  *uint16
	Kernel    uint32
}

type wfpValue struct {
	Type uint32
	Data uintptr
}

type wfpCondition struct {
	Field windows.GUID
	Match uint32
	Value wfpValue
}

type wfpBlob struct {
	Size uint32
	Data *byte
}

type wfpAction struct {
	Type uint32
	Key  windows.GUID
}

type wfpFilter struct {
	Key             windows.GUID
	Display         wfpDisplay
	Flags           uint32
	Provider        *windows.GUID
	ProviderData    wfpBlob
	Layer           windows.GUID
	Sublayer        windows.GUID
	Weight          wfpValue
	ConditionCount  uint32
	Conditions      *wfpCondition
	Action          wfpAction
	Context         [2]uint64
	Reserved        *windows.GUID
	ID              uint64
	EffectiveWeight wfpValue
}

func guid(value string) windows.GUID {
	id, err := windows.GUIDFromString("{" + value + "}")
	if err != nil {
		panic(err)
	}
	return id
}

type windowsFilter struct {
	engine windows.Handle
	id     uint64
}

func (f windowsFilter) Installed() bool {
	var filter *wfpFilter
	result, _, _ := getFilter.Call(uintptr(f.engine), uintptr(f.id), uintptr(unsafe.Pointer(&filter)))
	if result != 0 || filter == nil {
		return false
	}
	freeMemory.Call(uintptr(unsafe.Pointer(&filter)))
	return true
}

func (f windowsFilter) Close() error {
	result, _, _ := closeEngine.Call(uintptr(f.engine))
	if result != 0 {
		return fmt.Errorf("could not close the Windows firewall session (0x%08x)", result)
	}
	return nil
}

func applyWindowsFilter(target filterTarget) (filterSession, error) {
	name, _ := windows.UTF16PtrFromString("ShelfEye: block approved camera traffic to the hotspot gateway")
	session := wfpSession{Display: wfpDisplay{Name: name}, Flags: 1, TimeoutMS: 2000} // FWPM_SESSION_FLAG_DYNAMIC
	var engine windows.Handle
	result, _, _ := openEngine.Call(0, 10, 0, uintptr(unsafe.Pointer(&session)), uintptr(unsafe.Pointer(&engine)))
	if result != 0 {
		return nil, fmt.Errorf("could not open the Windows firewall session (0x%08x)", result)
	}
	// Keep these buffers on the heap. WFP reads the byte-array values during FwpmFilterAdd0.
	camera, gateway := new([6]byte), new([6]byte)
	*camera, *gateway = target.Camera, target.Gateway
	var pinned runtime.Pinner
	pinned.Pin(camera)
	pinned.Pin(gateway)
	defer pinned.Unpin()
	conditions := [...]wfpCondition{
		{Field: guid("408f2ed4-3a70-4b4d-92a6-415ac20e2f12"), Value: wfpValue{18, uintptr(unsafe.Pointer(camera))}},
		{Field: guid("d999e981-7948-4c83-b742-c84e3b678f8f"), Value: wfpValue{18, uintptr(unsafe.Pointer(gateway))}},
		{Field: guid("667fd755-d695-434a-8af5-d3835a1259bc"), Value: wfpValue{3, uintptr(target.Index)}},
	}
	filter := wfpFilter{
		Display:        wfpDisplay{Name: name},
		Layer:          guid("effb7edb-0055-4f9a-a231-4ff8131ad191"), // inbound Ethernet frame
		Sublayer:       guid("eebecc03-ced4-4380-819a-2734397b2b74"), // universal sublayer
		ConditionCount: uint32(len(conditions)),
		Conditions:     &conditions[0],
		Action:         wfpAction{Type: 0x1001}, // FWP_ACTION_BLOCK
	}
	var id uint64
	result, _, _ = addFilter.Call(uintptr(engine), uintptr(unsafe.Pointer(&filter)), 0, uintptr(unsafe.Pointer(&id)))
	if result != 0 {
		return nil, errors.Join(fmt.Errorf("could not apply the camera firewall rule (0x%08x)", result),
			windowsFilter{engine: engine}.Close())
	}
	return windowsFilter{engine: engine, id: id}, nil
}
