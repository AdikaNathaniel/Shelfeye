package main

import (
	"bytes"
	"encoding/json"
	"errors"
	"io"
	"net"
	"net/netip"
	"net/url"
	"os"
	"regexp"
	"strings"
)

const policyKind = "windows_hotspot_camera_gateway_block"

var (
	nodePattern = regexp.MustCompile(`^[a-z0-9][a-z0-9-]{0,39}$`)
	keyPattern  = regexp.MustCompile(`^sef_[A-Za-z0-9_-]{43}$`)
)

type config struct {
	ServerURL  string `json:"server_url"`
	NodeID     string `json:"node_id"`
	AgentKey   string `json:"agent_key"`
	CameraMAC  string `json:"camera_mac"`
	CameraIP   string `json:"camera_ip"`
	GatewayMAC string `json:"gateway_mac"`
	GatewayIP  string `json:"gateway_ip"`
}

func loadConfig(path string) (config, error) {
	var cfg config
	file, err := os.Open(path)
	if err != nil {
		return cfg, err
	}
	defer file.Close()
	data, err := io.ReadAll(io.LimitReader(file, 4097))
	if err != nil {
		return cfg, err
	}
	if len(data) > 4096 {
		return cfg, errors.New("configuration file exceeds 4 KiB")
	}
	decoder := json.NewDecoder(bytes.NewReader(data))
	decoder.DisallowUnknownFields()
	if err := decoder.Decode(&cfg); err != nil || decoder.Decode(new(any)) != io.EOF {
		return cfg, errors.New("invalid configuration JSON")
	}
	base, err := url.Parse(cfg.ServerURL)
	if err != nil || base.Scheme != "https" || base.Hostname() == "" || base.User != nil ||
		(base.Path != "" && base.Path != "/") || base.RawQuery != "" || base.ForceQuery || base.Fragment != "" {
		return cfg, errors.New("server_url must be the HTTPS ShelfEye backend origin")
	}
	if !nodePattern.MatchString(cfg.NodeID) || strings.Trim(cfg.NodeID, "0123456789") == "" {
		return cfg, errors.New("node_id must be the registered camera ID, for example shelf-13")
	}
	if !keyPattern.MatchString(cfg.AgentKey) {
		return cfg, errors.New("agent_key must be a dedicated ShelfEye firewall key")
	}
	camera, cameraErr := macAddress(cfg.CameraMAC)
	gateway, gatewayErr := macAddress(cfg.GatewayMAC)
	if cameraErr != nil || gatewayErr != nil || camera == gateway {
		return cfg, errors.New("camera_mac and gateway_mac must identify different unicast devices")
	}
	cameraIP, cameraErr := netip.ParseAddr(cfg.CameraIP)
	gatewayIP, gatewayErr := netip.ParseAddr(cfg.GatewayIP)
	if cameraErr != nil || gatewayErr != nil || !cameraIP.Is4() || !gatewayIP.Is4() ||
		!cameraIP.IsPrivate() || !gatewayIP.IsPrivate() || cameraIP == gatewayIP {
		return cfg, errors.New("camera_ip and gateway_ip must be different private IPv4 addresses")
	}
	cfg.ServerURL = strings.TrimSuffix(cfg.ServerURL, "/")
	return cfg, nil
}

func macAddress(value string) ([6]byte, error) {
	var mac [6]byte
	parsed, err := net.ParseMAC(value)
	if err != nil || len(parsed) != len(mac) {
		return mac, errors.New("expected a six-byte MAC address")
	}
	copy(mac[:], parsed)
	if mac == [6]byte{} || mac[0]&1 != 0 {
		return mac, errors.New("expected a unicast MAC address")
	}
	return mac, nil
}
