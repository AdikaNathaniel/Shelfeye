package main

import (
	"bytes"
	"encoding/binary"
	"flag"
	"image/jpeg"
	"log"
	"net"
	"sort"
	"time"

	"github.com/bluenviron/gortsplib/v4"
	"github.com/bluenviron/gortsplib/v4/pkg/base"
	"github.com/bluenviron/gortsplib/v4/pkg/description"
	"github.com/bluenviron/gortsplib/v4/pkg/format"
	"github.com/bluenviron/gortsplib/v4/pkg/rtptime"
)

var (
	CamIP    = "192.168.10.1"
	CmdPort  = 10104
	RtspPort = "8554"
)

func cleanJPEG(buf []byte) []byte {
	var out []byte
	for i := 0; i < len(buf); i++ {
		if buf[i] == 0xFF && i+1 < len(buf) && buf[i+1] == 0xFF {
			continue // skip duplicate FF padding
		}
		out = append(out, buf[i])
	}
	return out
}

func getLocalIP(targetIP string) string {
	conn, err := net.Dial("udp", targetIP+":1")
	if err != nil {
		return "0.0.0.0"
	}
	defer conn.Close()
	return conn.LocalAddr().(*net.UDPAddr).IP.String()
}

type serverHandler struct {
	stream *gortsplib.ServerStream
}

func (h *serverHandler) OnDescribe(ctx *gortsplib.ServerHandlerOnDescribeCtx) (*base.Response, *gortsplib.ServerStream, error) {
	log.Printf("OnDescribe called! Path: '%s', Query: '%s', Stream is nil? %v", ctx.Path, ctx.Query, h.stream == nil)
	if h.stream == nil {
		return &base.Response{StatusCode: base.StatusNotFound}, nil, nil
	}
	return &base.Response{StatusCode: base.StatusOK}, h.stream, nil
}

func (h *serverHandler) OnSetup(ctx *gortsplib.ServerHandlerOnSetupCtx) (*base.Response, *gortsplib.ServerStream, error) {
	log.Printf("OnSetup called! Path: '%s'", ctx.Path)
	if h.stream == nil {
		return &base.Response{StatusCode: base.StatusNotFound}, nil, nil
	}
	return &base.Response{StatusCode: base.StatusOK}, h.stream, nil
}

func (h *serverHandler) OnPlay(ctx *gortsplib.ServerHandlerOnPlayCtx) (*base.Response, error) {
	log.Printf("OnPlay called!")
	return &base.Response{StatusCode: base.StatusOK}, nil
}

func main() {
	flag.StringVar(&CamIP, "ip", "192.168.10.1", "IP address of the camera")
	flag.StringVar(&RtspPort, "rtsp-port", "8554", "Local port to host the RTSP stream on")
	flag.Parse()

	cameraIP := net.ParseIP(CamIP).To4()
	if cameraIP == nil {
		log.Fatal("--ip must be the camera's IPv4 address")
	}

	log.Println("Starting IWFCam RTSP Server...")

	server := &gortsplib.Server{
		RTSPAddress: net.JoinHostPort("127.0.0.1", RtspPort),
	}

	h := &serverHandler{}
	server.Handler = h

	log.Printf("Starting RTSP server on rtsp://%s/cam (RTSP over TCP)", server.RTSPAddress)

	err := server.Start()
	if err != nil {
		log.Fatalf("Failed to start RTSP server: %v", err)
	}
	defer server.Close()

	forma := &format.MJPEG{}
	media := &description.Media{
		Type:    description.MediaTypeVideo,
		Formats: []format.Format{forma},
	}
	desc := &description.Session{
		Medias: []*description.Media{media},
	}
	stream := gortsplib.NewServerStream(server, desc)
	defer stream.Close()

	h.stream = stream

	encoder, err := forma.CreateEncoder()
	if err != nil {
		log.Fatalf("Failed to create MJPEG RTP encoder: %v", err)
	}

	rtpTime := &rtptime.Encoder{ClockRate: forma.ClockRate()}
	err = rtpTime.Initialize()
	if err != nil {
		log.Fatalf("Failed to initialize rtptime encoder: %v", err)
	}
	startTime := time.Now()

	addr := &net.UDPAddr{IP: net.ParseIP("0.0.0.0"), Port: 0}
	conn, err := net.ListenUDP("udp", addr)
	if err != nil {
		log.Fatalf("Failed to listen on UDP: %v", err)
	}
	conn.SetReadBuffer(1024 * 1024 * 8)

	localPort := conn.LocalAddr().(*net.UDPAddr).Port
	localIP := getLocalIP(CamIP)

	camAddr := &net.UDPAddr{IP: cameraIP, Port: CmdPort}
	getUDPInfo := []byte("1TEG\x0b\x00\x0c\x00\x01\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00")
	var streamPort int

	for {
		log.Printf("Sending GET_UDP_INFO to %s:%d...", CamIP, CmdPort)
		conn.WriteToUDP(getUDPInfo, camAddr)

		conn.SetReadDeadline(time.Now().Add(2 * time.Second))
		buf := make([]byte, 4096)
		n, remoteAddr, err := conn.ReadFromUDP(buf)
		if err == nil && remoteAddr.IP.Equal(cameraIP) && n >= 36 && string(buf[:4]) == "1TEG" {
			extractedPort := int(binary.BigEndian.Uint16(buf[34:36]))
			log.Printf("Received GET_UDP_INFO response. Extracted cam port: %d", extractedPort)
			streamPort = remoteAddr.Port
			if streamPort == CmdPort {
				streamPort = extractedPort
			}
			break
		}
		log.Println("Timeout waiting for GET_UDP_INFO response. Retrying...")
	}
	conn.SetReadDeadline(time.Time{})

	camStreamAddr := &net.UDPAddr{IP: cameraIP, Port: streamPort}

	setUDPInfo := make([]byte, 48)
	copy(setUDPInfo[0:4], "1TEG")
	binary.LittleEndian.PutUint16(setUDPInfo[4:6], 0x0D)
	binary.LittleEndian.PutUint16(setUDPInfo[6:8], 40)
	binary.BigEndian.PutUint16(setUDPInfo[26:28], uint16(localPort))
	copy(setUDPInfo[28:32], net.ParseIP(localIP).To4())
	setUDPInfo[32] = 0x09
	copy(setUDPInfo[33:45], "9e8040834b3a")

	log.Printf("Sending SET_UDP_INFO to %s:%d with local IP %s:%d", CamIP, streamPort, localIP, localPort)
	conn.WriteToUDP(setUDPInfo, camStreamAddr)

	getStream := []byte("2TEG\x01\x00\x1c\x00\x01\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00\x08\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x00\x01\x00\x00\x00")

	go func() {
		for {
			conn.WriteToUDP(getStream, camStreamAddr)
			time.Sleep(5 * time.Second)
		}
	}()

	var currentFrameIndex int = -1
	packets := make(map[int][]byte)
	buf := make([]byte, 65536)

	log.Println("Listening for MJPEG stream and forwarding to RTSP...")

	for {
		n, sender, err := conn.ReadFromUDP(buf)
		if err != nil || !sender.IP.Equal(cameraIP) {
			continue
		}

		if n < 24 || string(buf[0:4]) != "2TEG" {
			continue
		}

		cmd := binary.LittleEndian.Uint16(buf[4:6])
		if cmd != 3 {
			continue
		}

		dataLen := int(binary.LittleEndian.Uint16(buf[6:8]))
		frameIndex := int(binary.LittleEndian.Uint16(buf[16:18]))
		packetIndex := int(binary.LittleEndian.Uint16(buf[18:20]))
		imageDataLen := int(binary.LittleEndian.Uint32(buf[20:24]))

		offset := 8 + dataLen - imageDataLen
		var payload []byte
		if offset >= 24 && offset+imageDataLen <= n {
			payload = make([]byte, imageDataLen)
			copy(payload, buf[offset:offset+imageDataLen])
		} else {
			if imageDataLen > 0 && n >= imageDataLen {
				payload = make([]byte, imageDataLen)
				copy(payload, buf[n-imageDataLen:n])
			}
		}

		if frameIndex != currentFrameIndex {
			if len(packets) > 0 {
				var keys []int
				for k := range packets {
					keys = append(keys, k)
				}
				sort.Ints(keys)

				var assembled []byte
				for _, k := range keys {
					assembled = append(assembled, packets[k]...)
				}

				if len(assembled) > 2 && assembled[0] == 0xFF && assembled[1] == 0xD8 {
					// The camera sends Type 0 (4:2:2) or padded MJPEG which breaks gortsplib
					// We transcode it to standard Type 1 (4:2:0) using Go's jpeg library
					img, err := jpeg.Decode(bytes.NewReader(assembled))
					if err == nil {
						var outBuf bytes.Buffer
						err = jpeg.Encode(&outBuf, img, &jpeg.Options{Quality: 80})
						if err == nil {
							rtpPackets, err := encoder.Encode(outBuf.Bytes())
							if err == nil {
								ts := rtpTime.Encode(time.Since(startTime))
								for _, pkt := range rtpPackets {
									pkt.Timestamp = ts
									stream.WritePacketRTP(media, pkt)
								}
							} else {
								log.Printf("RTP Encoder error: %v", err)
							}
						}
					}
				} else {
					log.Printf("Warning: Dropped corrupted frame %d, %d bytes", frameIndex, len(assembled))
				}
			}
			currentFrameIndex = frameIndex
			packets = make(map[int][]byte)
		}

		packets[packetIndex] = payload
	}
}
