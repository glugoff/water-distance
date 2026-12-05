package main

import (
	"context"
	"encoding/json"
	"errors"
	"flag"
	"log"
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"os"
	"os/signal"
	"regexp"
	"strings"
	"syscall"
	"time"
)

func errJSON(w http.ResponseWriter, status int, code, message string) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.Header().Set("Cache-Control", "no-store")
	w.WriteHeader(status)
	_ = json.NewEncoder(w).Encode(map[string]string{"code": code, "error": message})
}

var versionedAsset = regexp.MustCompile(`^/(app-v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?\.js|style-v[0-9]+\.[0-9]+\.[0-9]+(-[A-Za-z0-9.-]+)?\.css)$`)

func handler(assetDir string, backend *url.URL) http.Handler {
	p := httputil.NewSingleHostReverseProxy(backend)
	// No environment proxy or logging of exact user coordinates.
	p.Transport = &http.Transport{Proxy: nil, DialContext: (&net.Dialer{Timeout: 2 * time.Second}).DialContext, MaxIdleConns: 2, MaxConnsPerHost: 2, IdleConnTimeout: 30 * time.Second, ResponseHeaderTimeout: 13 * time.Second}
	p.ErrorLog = log.New(os.Stderr, "router: ", 0)
	p.ErrorHandler = func(w http.ResponseWriter, _ *http.Request, _ error) {
		errJSON(w, 503, "router_unavailable", "Расчёт маршрутов временно недоступен.")
	}
	routes := make(chan struct{}, 1)
	// Two upstream connections allow a probe even while the single route is running.
	// Snap also uses the slot; rejecting excess work avoids a queue on a small VPS.
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Referrer-Policy", "strict-origin-when-cross-origin")
		switch r.URL.Path {
		case "/healthz", "/api/snap", "/api/route":
			if r.Method != http.MethodGet {
				w.Header().Set("Allow", "GET")
				errJSON(w, 405, "method_not_allowed", "Разрешён только GET.")
				return
			}
			if len(r.URL.RawQuery) > 512 {
				errJSON(w, 400, "bad_query", "Слишком длинный запрос.")
				return
			}
			if r.URL.Path != "/healthz" {
				select {
				case routes <- struct{}{}:
					defer func() { <-routes }()
				default:
					w.Header().Set("Retry-After", "1")
					errJSON(w, 503, "busy", "Расчёт занят. Попробуй ещё раз через секунду.")
					return
				}
			}
			p.ServeHTTP(w, r)
		default:
			versioned := versionedAsset.MatchString(r.URL.Path)
			if versioned || r.URL.Path == "/" || r.URL.Path == "/index.html" || r.URL.Path == "/app.js" || r.URL.Path == "/style.css" || r.URL.Path == "/favicon.svg" {
				if r.Method != http.MethodGet && r.Method != http.MethodHead {
					w.Header().Set("Allow", "GET, HEAD")
					w.WriteHeader(405)
					return
				}
				path := strings.TrimPrefix(r.URL.Path, "/")
				if path == "" {
					path = "index.html"
				}
				w.Header().Set("Cache-Control", "no-cache")
				http.ServeFile(w, r, assetDir+"/"+path)
				return
			}
			if strings.HasPrefix(r.URL.Path, "/leaflet/") && !strings.Contains(r.URL.Path, "..") {
				if r.Method != http.MethodGet && r.Method != http.MethodHead {
					w.Header().Set("Allow", "GET, HEAD")
					w.WriteHeader(405)
					return
				}
				// Do not expose directory listings or extra deployment files.
				name := strings.TrimPrefix(r.URL.Path, "/leaflet/")
				if name == "leaflet.js" || name == "leaflet.css" || name == "leaflet.js.map" || name == "LICENSE" || (strings.HasPrefix(name, "images/") && !strings.Contains(strings.TrimPrefix(name, "images/"), "/") && strings.HasSuffix(name, ".png")) {
					w.Header().Set("Cache-Control", "public, max-age=3600")
					http.ServeFile(w, r, assetDir+"/leaflet/"+name)
					return
				}
			}
			http.NotFound(w, r)
		}
	})
}

func env(k, fallback string) string {
	if s := os.Getenv(k); s != "" {
		return s
	}
	return fallback
}

func main() {
	assets := flag.String("web", "web/dist", "built static assets")
	address := flag.String("listen", env("DISTANCE_LISTEN", "127.0.0.1:8086"), "HTTP address")
	rawBackend := flag.String("upstream", env("DISTANCE_ROUTER_URL", "http://127.0.0.1:8186"), "trusted internal router URL")
	flag.Parse()
	u, e := url.Parse(*rawBackend)
	if e != nil || u.Hostname() == "" || (u.Scheme != "http" && u.Scheme != "https") || u.User != nil || (u.Path != "" && u.Path != "/") || u.RawQuery != "" || u.Fragment != "" {
		log.Fatal("invalid router URL")
	}
	if s, e := os.Stat(*assets + "/index.html"); e != nil || !s.Mode().IsRegular() {
		log.Fatal("built web assets missing")
	}
	shareURL, err := url.Parse(env("DISTANCE_SHARE_URL", "http://127.0.0.1:8187"))
	if err != nil || shareURL.Hostname() != "127.0.0.1" || shareURL.Scheme != "http" || shareURL.User != nil {
		log.Fatal("invalid local share backend URL")
	}
	h := withShares(handler(*assets, u), shareURL)
	if raw := os.Getenv("DISTANCE_STATS_URL"); raw != "" {
		statsURL, err := url.Parse(raw)
		if err != nil || statsURL.Scheme != "http" || statsURL.Hostname() != "127.0.0.1" || statsURL.User != nil || statsURL.RawQuery != "" || statsURL.Fragment != "" {
			log.Fatal("invalid local statistics URL")
		}
		h = collectStats(h, statsURL)
	}
	srv := &http.Server{Addr: *address, Handler: h, ReadHeaderTimeout: 3 * time.Second, ReadTimeout: 6 * time.Second, WriteTimeout: 17 * time.Second, IdleTimeout: 25 * time.Second, MaxHeaderBytes: 8192}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	go func() {
		<-ctx.Done()
		c, cancel := context.WithTimeout(context.Background(), 18*time.Second)
		defer cancel()
		_ = srv.Shutdown(c)
	}()
	log.Printf("water-distance listening on %s", *address)
	if e = srv.ListenAndServe(); e != nil && !errors.Is(e, http.ErrServerClosed) {
		log.Fatal(e)
	}
}
