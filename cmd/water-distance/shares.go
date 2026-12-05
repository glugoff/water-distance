package main

import (
	"net"
	"net/http"
	"net/http/httputil"
	"net/url"
	"regexp"
	"strings"
	"time"
)

var sharePath = regexp.MustCompile("^/api/shared/[a-zA-Z0-9_-]{16}$")

func withShares(next http.Handler, upstream *url.URL) http.Handler {
	proxy := httputil.NewSingleHostReverseProxy(upstream)
	proxy.Transport = &http.Transport{Proxy: nil, DialContext: (&net.Dialer{Timeout: time.Second}).DialContext,
		MaxIdleConns: 2, MaxConnsPerHost: 2, ResponseHeaderTimeout: 5 * time.Second, IdleConnTimeout: 20 * time.Second}
	proxy.ErrorHandler = func(w http.ResponseWriter, _ *http.Request, _ error) {
		errJSON(w, 503, "store_unavailable", "Хранилище ссылок временно недоступно.")
	}
	return http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		path := r.URL.Path
		create := path == "/api/shared"
		if !create && !sharePath.MatchString(path) {
			next.ServeHTTP(w, r)
			return
		}
		w.Header().Set("X-Content-Type-Options", "nosniff")
		w.Header().Set("Cache-Control", "no-store")
		method := http.MethodGet
		if create {
			method = http.MethodPost
		}
		if r.Method != method {
			w.Header().Set("Allow", method)
			errJSON(w, 405, "method_not_allowed", "Неверный метод.")
			return
		}
		if r.URL.RawQuery != "" {
			errJSON(w, 400, "bad_query", "Недопустимые параметры.")
			return
		}
		if create {
			if strings.EqualFold(r.Header.Get("Sec-Fetch-Site"), "cross-site") {
				errJSON(w, 403, "cross_site", "Открой карту на этом сайте.")
				return
			}
			if r.ContentLength < 1 || r.ContentLength > 1024*1024 {
				errJSON(w, 413, "too_large", "Маршрут слишком большой для ссылки.")
				return
			}
			r.Body = http.MaxBytesReader(w, r.Body, 1024*1024)
		}
		proxy.ServeHTTP(w, r)
	})
}
