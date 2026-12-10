package main

import (
	"context"
	"encoding/json"
	"errors"
	"log/slog"
	"net/http"
	"os"
	"os/signal"
	"sync"
	"syscall"
	"time"

	"finlex-graph/backend/internal/graph"
	"finlex-graph/backend/internal/search"
)

func env(key, fallback string) string {
	if value := os.Getenv(key); value != "" {
		return value
	}
	return fallback
}

func respond(w http.ResponseWriter, status int, body any) {
	w.Header().Set("Content-Type", "application/json; charset=utf-8")
	w.WriteHeader(status)
	if err := json.NewEncoder(w).Encode(body); err != nil {
		slog.Warn("write response", "error", err)
	}
}

// A connectivity check only; it does not claim a populated or searchable corpus.
func readyHandler(client *http.Client, targets map[string]string) http.HandlerFunc {
	return func(w http.ResponseWriter, r *http.Request) {
		ctx, cancel := context.WithTimeout(r.Context(), 3*time.Second)
		defer cancel()
		var wg sync.WaitGroup
		var mu sync.Mutex
		states := make(map[string]string, len(targets))
		for name, url := range targets {
			wg.Add(1)
			go func(name, url string) {
				defer wg.Done()
				state := "unreachable"
				req, err := http.NewRequestWithContext(ctx, http.MethodGet, url, nil)
				if err == nil {
					res, err := client.Do(req)
					if err == nil {
						res.Body.Close()
						if res.StatusCode >= 200 && res.StatusCode < 300 {
							state = "reachable"
						}
					}
				}
				mu.Lock()
				states[name] = state
				mu.Unlock()
			}(name, url)
		}
		wg.Wait()
		status, state := http.StatusOK, "reachable"
		for _, v := range states {
			if v != "reachable" {
				status, state = http.StatusServiceUnavailable, "unavailable"
				break
			}
		}
		respond(w, status, map[string]any{"status": state, "checks": states, "scope": "connectivity_only"})
	}
}

func main() {
	mux := http.NewServeMux()
	mux.HandleFunc("GET /healthz", func(w http.ResponseWriter, r *http.Request) {
		respond(w, 200, map[string]string{"status": "ok", "stage": "thematic"})
	})
	mux.HandleFunc("GET /readyz", readyHandler(&http.Client{Timeout: 3 * time.Second}, map[string]string{
		"neo4j":      env("GRAPH_URL", "http://localhost:7474") + "/",
		"opensearch": env("SEARCH_URL", "http://localhost:9200") + "/_cluster/health",
		"ml":         env("ML_URL", "http://localhost:8000") + "/healthz",
	}))
	mux.HandleFunc("POST /api/v1/search", searchHandler(search.Service{
		SearchURL: env("SEARCH_URL", "http://localhost:9200"),
		MLURL:     env("ML_URL", "http://localhost:8000"),
		Client:    &http.Client{Timeout: 120 * time.Second},
	}))
	registerGraph(mux, graph.Repository{URL: env("GRAPH_URL", "http://localhost:7474"), Password: os.Getenv("NEO4J_PASSWORD"), Client: &http.Client{Timeout: 8 * time.Second}})
	server := &http.Server{Addr: env("HTTP_ADDR", ":8080"), Handler: mux, ReadHeaderTimeout: 5 * time.Second, ReadTimeout: 10 * time.Second, WriteTimeout: 135 * time.Second, IdleTimeout: 60 * time.Second}
	ctx, stop := signal.NotifyContext(context.Background(), os.Interrupt, syscall.SIGTERM)
	defer stop()
	go func() {
		<-ctx.Done()
		shutdown, cancel := context.WithTimeout(context.Background(), 5*time.Second)
		defer cancel()
		if err := server.Shutdown(shutdown); err != nil {
			slog.Error("shutdown", "error", err)
		}
	}()
	slog.Info("starting API", "addr", server.Addr)
	if err := server.ListenAndServe(); err != nil && !errors.Is(err, http.ErrServerClosed) {
		slog.Error("server stopped", "error", err)
		os.Exit(1)
	}
}
