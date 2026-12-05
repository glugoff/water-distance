package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
	"time"
)

func TestStatsAggregateOnly(t *testing.T) {
	var got []countKey
	h := statsHandler(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/route" {
			errJSON(w, 422, "no_connected_path", "not connected")
			return
		}
		w.WriteHeader(200)
	}), func(k countKey) { got = append(got, k) }, func() time.Time { return time.Date(2026, 12, 5, 21, 0, 0, 0, time.UTC) })
	nav := httptest.NewRequest("GET", "https://example.com/", nil)
	nav.Header.Set("Sec-Fetch-Mode", "navigate")
	nav.Header.Set("X-Forwarded-Proto", "https")
	first := httptest.NewRecorder()
	h.ServeHTTP(first, nav)
	ck := first.Result().Cookies()[0]
	if !ck.Secure || !ck.HttpOnly || ck.Value != "2026-12-06" {
		t.Fatal(ck)
	}
	nav.AddCookie(ck)
	h.ServeHTTP(httptest.NewRecorder(), nav)
	req := httptest.NewRequest("GET", "https://example.com/api/route?alat=55.12345&alon=49.654321&blat=56.1&blon=52.8", nil)
	h.ServeHTTP(httptest.NewRecorder(), req)
	if len(got) != 6 || got[0].Kind != "views" || got[1].Kind != "browser_days" || got[3].Kind != "no_connected_path" ||
		got[4].Cell != "55,49" || got[5].Cell != "56,52" {
		t.Fatalf("%+v", got)
	}
	for _, k := range got {
		if strings.Contains(k.Cell, ".") {
			t.Fatal("exact coordinate retained")
		}
	}
}
