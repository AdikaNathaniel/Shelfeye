package main

import (
	"github.com/bluenviron/gortsplib/v4"
	"github.com/bluenviron/gortsplib/v4/pkg/format"
	"github.com/pion/rtp"
)

func main() {
	var s *gortsplib.ServerStream
	var f *format.MJPEG
	var pkt *rtp.Packet
	s.WritePacketRTP(f, pkt)
}
