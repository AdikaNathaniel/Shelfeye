//go:build windows && (amd64 || arm64)

package main

import (
	"context"
	"errors"
	"flag"
	"fmt"
	"os"
	"path/filepath"

	"golang.org/x/sys/windows/svc"
	"golang.org/x/sys/windows/svc/eventlog"
)

const serviceName = "ShelfEyeFirewall"

type handler struct{ configPath string }

func (h handler) Execute(_ []string, requests <-chan svc.ChangeRequest, changes chan<- svc.Status) (bool, uint32) {
	changes <- svc.Status{State: svc.StartPending}
	logger, err := eventlog.Open(serviceName)
	if err != nil {
		return true, 1
	}
	defer logger.Close()
	cfg, err := loadConfig(h.configPath)
	if err != nil {
		logger.Error(1, "ShelfEye configuration error: "+err.Error())
		return true, 1
	}
	a := agent{
		cfg: cfg, api: newAPI(cfg), inspect: inspectHotspot, apply: applyWindowsFilter,
		log: func(message string) { logger.Info(1, message) },
	}
	ctx, cancel := context.WithCancel(context.Background())
	defer cancel()
	done := make(chan error, 1)
	go func() { done <- a.run(ctx) }()
	status := svc.Status{State: svc.Running, Accepts: svc.AcceptStop | svc.AcceptShutdown}
	changes <- status
	for {
		select {
		case request := <-requests:
			switch request.Cmd {
			case svc.Interrogate:
				changes <- status
			case svc.Stop, svc.Shutdown:
				changes <- svc.Status{State: svc.StopPending, WaitHint: 10000}
				cancel()
				if err := <-done; err != nil {
					logger.Error(1, err.Error())
					return true, 1
				}
				return false, 0
			}
		case err := <-done:
			if err != nil {
				logger.Error(1, err.Error())
				return true, 1
			}
			return false, 0
		}
	}
}

func runCommand(args []string) error {
	if len(args) == 0 || (args[0] != "service" && args[0] != "check" && args[0] != "validate-config") {
		return errors.New("usage: shelfeye-firewall-agent.exe check|validate-config|service -config <absolute path>")
	}
	flags := flag.NewFlagSet(args[0], flag.ContinueOnError)
	configPath := flags.String("config", "", "absolute path to the service configuration")
	if err := flags.Parse(args[1:]); err != nil {
		return err
	}
	if !filepath.IsAbs(*configPath) || flags.NArg() != 0 {
		return errors.New("specify a single absolute configuration path with -config")
	}
	if args[0] == "service" {
		return svc.Run(serviceName, handler{configPath: *configPath})
	}
	cfg, err := loadConfig(*configPath)
	if err != nil {
		return err
	}
	if args[0] == "check" {
		target, err := inspectHotspot(cfg)
		if err != nil {
			return err
		}
		fmt.Printf("Verified the configured camera and gateway on hotspot interface %d.\n", target.Index)
	} else {
		fmt.Println("Firewall service configuration is valid.")
	}
	return nil
}

func main() {
	if err := runCommand(os.Args[1:]); err != nil {
		fmt.Fprintln(os.Stderr, err)
		os.Exit(1)
	}
}
