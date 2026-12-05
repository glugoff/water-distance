package main

import (
	"net/http"
	"net/http/httptest"
	"net/url"
	"os"
	"path/filepath"
	"testing"
)

func TestGateway(t *testing.T) {
	root := t.TempDir()
	if err := os.WriteFile(filepath.Join(root, "index.html"), []byte("atlas UI"), 0600); err != nil {
		t.Fatal(err)
	}
	entered, release := make(chan struct{}), make(chan struct{})
	upstream := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/api/route" {
			close(entered)
			<-release
		}
		_, _ = w.Write([]byte("backend OK"))
	}))
	defer upstream.Close()
	u, _ := url.Parse(upstream.URL)
	h := handler(root, u)
	request := func(method, path string) *httptest.ResponseRecorder {
		w := httptest.NewRecorder()
		h.ServeHTTP(w, httptest.NewRequest(method, path, nil))
		return w
	}
	if r := request("GET", "/"); r.Code != 200 || r.Body.String() != "atlas UI" {
		t.Fatal(r.Code, r.Body)
	}
	if r := request("GET", "/api/unknown"); r.Code != 404 {
		t.Fatal(r.Code)
	}
	if r := request("POST", "/api/route"); r.Code != 405 {
		t.Fatal(r.Code)
	}
	first := make(chan int, 1)
	go func() { first <- request("GET", "/api/route?alat=54").Code }()
	<-entered
	busy := request("GET", "/api/route")
	healthy := request("GET", "/healthz")
	close(release)
	if busy.Code != 503 || busy.Header().Get("Retry-After") != "1" {
		t.Fatal(busy.Code, busy.Body)
	}
	if healthy.Code != 200 {
		t.Fatal(healthy.Code, healthy.Body)
	}
	if code := <-first; code != 200 {
		t.Fatal(code)
	}
}
