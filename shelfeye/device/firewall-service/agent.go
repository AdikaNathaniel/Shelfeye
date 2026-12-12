package main

import (
	"bytes"
	"context"
	"crypto/tls"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"time"
)

const (
	maxLease       = 120 * time.Second
	maxPoll        = 30 * time.Second
	verifyInterval = 5 * time.Second
)

type policy struct {
	NodeID       string `json:"node_id"`
	CameraMAC    string `json:"camera_mac"`
	Kind         string `json:"kind"`
	Enabled      bool   `json:"enabled"`
	Revision     int64  `json:"revision"`
	PollSeconds  int    `json:"poll_seconds"`
	LeaseSeconds int    `json:"lease_seconds"`
}

type report struct {
	Revision int64  `json:"revision"`
	State    string `json:"state"`
}

type apiError int

func (e apiError) Error() string { return fmt.Sprintf("ShelfEye returned HTTP %d", e) }

type apiClient struct {
	client *http.Client
	base   string
	key    string
}

func newAPI(cfg config) apiClient {
	transport := http.DefaultTransport.(*http.Transport).Clone()
	transport.Proxy = nil
	transport.TLSClientConfig = &tls.Config{MinVersion: tls.VersionTLS12}
	return apiClient{
		client: &http.Client{Transport: transport, Timeout: 8 * time.Second,
			CheckRedirect: func(_ *http.Request, _ []*http.Request) error { return http.ErrUseLastResponse }},
		base: cfg.ServerURL + "/api/nodes/" + cfg.NodeID + "/firewall/agent",
		key:  cfg.AgentKey,
	}
}

func (a apiClient) request(ctx context.Context, method, path string, body []byte, result any) error {
	req, err := http.NewRequestWithContext(ctx, method, a.base+path, bytes.NewReader(body))
	if err != nil {
		return errors.New("could not create ShelfEye request")
	}
	req.Header.Set("Authorization", "Bearer "+a.key)
	req.Header.Set("Accept", "application/json")
	if body != nil {
		req.Header.Set("Content-Type", "application/json")
	}
	resp, err := a.client.Do(req)
	if err != nil {
		return errors.New("ShelfEye HTTPS request failed")
	}
	defer resp.Body.Close()
	if resp.StatusCode != http.StatusOK {
		return apiError(resp.StatusCode)
	}
	data, err := io.ReadAll(io.LimitReader(resp.Body, 65537))
	if err != nil || len(data) > 65536 {
		return errors.New("invalid ShelfEye response size")
	}
	if result != nil && json.Unmarshal(data, result) != nil {
		return errors.New("invalid ShelfEye policy response")
	}
	return nil
}

type filterTarget struct {
	Index   uint32
	Camera  [6]byte
	Gateway [6]byte
}

type filterSession interface {
	Close() error
	Installed() bool
}

type agent struct {
	cfg     config
	api     apiClient
	inspect func(config) (filterTarget, error)
	apply   func(filterTarget) (filterSession, error)
	log     func(string)
	session filterSession
	target  filterTarget
	expires time.Time
	lastLog string
}

func (a *agent) message(message string) {
	if message != a.lastLog {
		a.log(message)
		a.lastLog = message
	}
}

func (a *agent) remove() error {
	a.expires = time.Time{}
	if a.session == nil {
		return nil
	}
	err := a.session.Close()
	a.session = nil
	return err
}

func (a *agent) localHealthy() error {
	if a.session == nil {
		return nil
	}
	if !time.Now().Before(a.expires) {
		a.message("Firewall policy lease expired. Removing the local rule.")
		return a.remove()
	}
	if !a.session.Installed() {
		a.message("Windows no longer reports the camera rule. Closing the local session.")
		return a.remove()
	}
	target, err := a.inspect(a.cfg)
	if err != nil || target != a.target {
		a.message("The approved hotspot or camera changed. Removing the local rule.")
		return a.remove()
	}
	return nil
}

func (a *agent) poll(ctx context.Context) (time.Duration, error) {
	started := time.Now()
	var desired policy
	pollCtx, cancelPoll := a.boundedContext(ctx)
	err := a.api.request(pollCtx, http.MethodGet, "/policy", nil, &desired)
	cancelPoll()
	if err != nil {
		a.message(err.Error())
		var status apiError
		if errors.As(err, &status) && (status == 401 || status == 403 || status == 404) {
			return maxPoll, a.remove()
		}
		return verifyInterval, nil
	}
	actualMAC, macErr := macAddress(desired.CameraMAC)
	approvedMAC, _ := macAddress(a.cfg.CameraMAC)
	if desired.NodeID != a.cfg.NodeID || desired.Kind != policyKind || desired.Revision < 1 ||
		macErr != nil || actualMAC != approvedMAC || desired.PollSeconds < 1 || desired.PollSeconds > int(maxPoll/time.Second) ||
		(desired.Enabled && (desired.LeaseSeconds < 1 || desired.LeaseSeconds > int(maxLease/time.Second))) ||
		(!desired.Enabled && desired.LeaseSeconds != 0) {
		a.message("ShelfEye policy does not match the locally approved camera or rule limits.")
		return maxPoll, a.remove()
	}

	state := "inactive"
	interval := time.Duration(desired.PollSeconds) * time.Second
	if !desired.Enabled {
		if err := a.remove(); err != nil {
			return interval, err
		}
		a.message("ShelfEye protection is disabled for this camera.")
	} else {
		expires := started.Add(time.Duration(desired.LeaseSeconds) * time.Second)
		if target, err := a.inspect(a.cfg); err != nil || !time.Now().Before(expires) {
			if err := a.remove(); err != nil {
				return interval, err
			}
			state = "error"
			if err == nil {
				err = errors.New("policy lease expired before application")
			}
			a.message(err.Error())
		} else {
			if a.session == nil || a.target != target || !a.session.Installed() {
				if err := a.remove(); err != nil {
					return interval, err
				}
				a.session, err = a.apply(target)
				if err != nil {
					a.message(err.Error())
				}
				a.target = target
			}
			if a.session == nil || !time.Now().Before(expires) {
				if err := a.remove(); err != nil {
					return interval, err
				}
				state = "error"
			} else {
				a.expires = expires
				state = "active"
				a.message("ShelfEye camera-to-gateway rule is active.")
			}
		}
	}

	data, _ := json.Marshal(report{Revision: desired.Revision, State: state})
	reportCtx, cancel := a.boundedContext(ctx)
	defer cancel()
	if err := a.api.request(reportCtx, http.MethodPut, "/report", data, nil); err != nil {
		a.message("Status report: " + err.Error())
		var status apiError
		if errors.As(err, &status) && (status == 401 || status == 403 || status == 404 || status == 409) {
			return verifyInterval, a.remove()
		}
	}
	return interval, nil
}

func (a *agent) boundedContext(ctx context.Context) (context.Context, context.CancelFunc) {
	if a.session != nil {
		return context.WithDeadline(ctx, a.expires)
	}
	return context.WithCancel(ctx)
}

func (a *agent) run(ctx context.Context) (runErr error) {
	defer func() { runErr = errors.Join(runErr, a.remove()) }()
	defer a.api.client.CloseIdleConnections()
	nextPoll := time.Now()
	for ctx.Err() == nil {
		if err := a.localHealthy(); err != nil {
			return err
		}
		if !time.Now().Before(nextPoll) {
			delay, err := a.poll(ctx)
			if err != nil {
				return err
			}
			nextPoll = time.Now().Add(delay)
			continue
		}
		wake := min(time.Until(nextPoll), verifyInterval)
		if a.session != nil {
			wake = min(wake, time.Until(a.expires))
		}
		timer := time.NewTimer(wake)
		select {
		case <-ctx.Done():
			timer.Stop()
		case <-timer.C:
		}
	}
	return nil
}
