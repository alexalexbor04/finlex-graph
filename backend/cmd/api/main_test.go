package main

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestReadyHandler(t *testing.T) {
	ok := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(200) }))
	defer ok.Close()
	bad := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(503) }))
	defer bad.Close()
	for _, tc := range []struct {
		url   string
		code  int
		state string
	}{{ok.URL, 200, "reachable"}, {bad.URL, 503, "unreachable"}} {
		rec := httptest.NewRecorder()
		readyHandler(http.DefaultClient, map[string]string{"dependency": tc.url})(rec, httptest.NewRequest("GET", "/readyz", nil))
		if rec.Code != tc.code || !strings.Contains(rec.Body.String(), tc.state) {
			t.Fatalf("unexpected result %d %s", rec.Code, rec.Body.String())
		}
	}
}
