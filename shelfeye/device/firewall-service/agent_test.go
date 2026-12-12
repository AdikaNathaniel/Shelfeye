package main

import (
	"context"
	"encoding/json"
	"errors"
	"net/http"
	"net/http/httptest"
	"testing"
	"time"
)

type testFilter struct{ closed int }

func (f *testFilter) Close() error    { f.closed++; return nil }
func (f *testFilter) Installed() bool { return f.closed == 0 }

func TestAgentReconcilesOnlyApprovedPolicyAndRemovesRule(t *testing.T) {
	ctx := context.Background()
	cfg := config{NodeID: "shelf-13", CameraMAC: "02:12:34:EF:E6:6E", AgentKey: "sef_test"}
	desired := policy{NodeID: cfg.NodeID, CameraMAC: cfg.CameraMAC, Kind: policyKind,
		Enabled: true, Revision: 2, PollSeconds: 30, LeaseSeconds: 120}
	latest := report{}
	getStatus, reportStatus := http.StatusOK, http.StatusOK
	api := httptest.NewTLSServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Header.Get("Authorization") != "Bearer "+cfg.AgentKey {
			t.Error("wrong bearer credential")
			w.WriteHeader(http.StatusUnauthorized)
			return
		}
		switch r.Method + " " + r.URL.Path {
		case "GET /api/nodes/shelf-13/firewall/agent/policy":
			w.WriteHeader(getStatus)
			if err := json.NewEncoder(w).Encode(desired); err != nil {
				t.Error(err)
			}
		case "PUT /api/nodes/shelf-13/firewall/agent/report":
			if err := json.NewDecoder(r.Body).Decode(&latest); err != nil {
				t.Error(err)
			}
			w.WriteHeader(reportStatus)
		default:
			t.Errorf("unexpected request %s %s", r.Method, r.URL.Path)
			w.WriteHeader(http.StatusNotFound)
		}
	}))
	defer api.Close()
	cfg.ServerURL = api.URL
	client := newAPI(cfg)
	client.client = api.Client()
	var opened []*testFilter
	var topologyError error
	a := agent{cfg: cfg, api: client, log: func(string) {},
		inspect: func(config) (filterTarget, error) { return filterTarget{Index: 6}, topologyError },
		apply: func(target filterTarget) (filterSession, error) {
			if target.Index != 6 {
				t.Fatal("incorrect hotspot targeted")
			}
			filter := &testFilter{}
			opened = append(opened, filter)
			return filter, nil
		},
	}
	poll := func() {
		t.Helper()
		if _, err := a.poll(ctx); err != nil {
			t.Fatal(err)
		}
	}

	poll()
	if a.session == nil || latest != (report{Revision: 2, State: "active"}) {
		t.Fatalf("enabled policy was not applied and reported: %+v", latest)
	}
	poll()
	if len(opened) != 1 {
		t.Fatal("unchanged policy replaced the installed rule")
	}
	getStatus = http.StatusServiceUnavailable
	poll()
	if a.session == nil {
		t.Fatal("temporary backend failure interrupted a valid lease")
	}
	a.expires = time.Now().Add(-time.Second)
	if err := a.localHealthy(); err != nil || a.session != nil || opened[0].closed != 1 {
		t.Fatalf("expired rule was not closed: %v", err)
	}
	getStatus = http.StatusOK
	poll()
	desired.CameraMAC = "02:12:34:EF:E6:70"
	poll()
	if a.session != nil || opened[1].closed != 1 {
		t.Fatal("unapproved camera left a rule active")
	}
	desired.CameraMAC = cfg.CameraMAC
	poll()
	getStatus = http.StatusUnauthorized
	poll()
	if a.session != nil || opened[2].closed != 1 {
		t.Fatal("revoked key left a rule active")
	}
	getStatus = http.StatusOK
	poll()
	topologyError = errors.New("hotspot gone")
	if err := a.localHealthy(); err != nil || a.session != nil || opened[3].closed != 1 {
		t.Fatalf("rule survived a hotspot change: %v", err)
	}
	poll()
	if latest.State != "error" {
		t.Fatal("unverified hotspot did not report error")
	}
	topologyError = nil
	poll()
	reportStatus = http.StatusConflict
	poll()
	if a.session != nil || opened[4].closed != 1 {
		t.Fatal("stale policy left a rule active")
	}
	reportStatus = http.StatusOK
	poll()
	desired.Enabled, desired.Revision, desired.LeaseSeconds = false, 3, 0
	poll()
	if a.session != nil || latest != (report{Revision: 3, State: "inactive"}) || opened[5].closed != 1 {
		t.Fatalf("disabled policy was not removed and reported: %+v", latest)
	}
}
