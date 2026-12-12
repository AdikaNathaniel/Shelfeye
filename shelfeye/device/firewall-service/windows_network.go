//go:build windows && (amd64 || arm64)

package main

import (
	"encoding/binary"
	"errors"
	"fmt"
	"net"
	"net/netip"
	"unsafe"

	"golang.org/x/sys/windows"
)

var getIPNetEntry = windows.NewLazySystemDLL("iphlpapi.dll").NewProc("GetIpNetEntry2")

// MIB_IPNET_ROW2 on Windows 64-bit (SOCKADDR_INET, index, NET_LUID, and neighbor data).
type ipNeighbor struct {
	Address          [28]byte
	InterfaceIndex   uint32
	InterfaceLUID    uint64
	PhysicalAddress  [32]byte
	PhysicalLength   uint32
	State            uint32
	Flags            byte
	_                [3]byte
	ReachabilityTime uint32
}

func inspectHotspot(cfg config) (filterTarget, error) {
	cameraMAC, _ := macAddress(cfg.CameraMAC)
	gatewayMAC, _ := macAddress(cfg.GatewayMAC)
	cameraIP := netip.MustParseAddr(cfg.CameraIP)
	gatewayIP := netip.MustParseAddr(cfg.GatewayIP)
	interfaces, err := net.Interfaces()
	if err != nil {
		return filterTarget{}, fmt.Errorf("reading Windows network interfaces: %w", err)
	}
	var match uint32
	for _, iface := range interfaces {
		if iface.Flags&net.FlagUp == 0 || len(iface.HardwareAddr) != 6 || [6]byte(iface.HardwareAddr) != gatewayMAC {
			continue
		}
		addresses, err := iface.Addrs()
		if err != nil {
			continue
		}
		for _, address := range addresses {
			prefix, err := netip.ParsePrefix(address.String())
			if err != nil || prefix.Addr() != gatewayIP || !prefix.Contains(cameraIP) {
				continue
			}
			if match != 0 && match != uint32(iface.Index) {
				return filterTarget{}, errors.New("more than one interface matches the approved hotspot")
			}
			match = uint32(iface.Index)
		}
	}
	if match == 0 {
		return filterTarget{}, errors.New("the approved Windows hotspot interface is unavailable")
	}

	neighbor := ipNeighbor{InterfaceIndex: match}
	binary.LittleEndian.PutUint16(neighbor.Address[:2], windows.AF_INET)
	address := cameraIP.As4()
	copy(neighbor.Address[4:8], address[:])
	result, _, _ := getIPNetEntry.Call(uintptr(unsafe.Pointer(&neighbor)))
	// States 2-6 hold an established mapping (Probe, Delay, Stale, Reachable or Permanent).
	if result != 0 || neighbor.State < 2 || neighbor.State > 6 || neighbor.PhysicalLength != 6 ||
		[6]byte(neighbor.PhysicalAddress[:6]) != cameraMAC {
		return filterTarget{}, errors.New("the approved camera IP and MAC could not be verified on the hotspot")
	}
	return filterTarget{Index: match, Camera: cameraMAC, Gateway: gatewayMAC}, nil
}
