package main

import (
	"context"
	"encoding/json"
	"errors"
	"io"
	"log/slog"
	"net/http"
	"time"

	"finlex-graph/backend/internal/search"
)

type searcher interface {
	Search(context.Context, search.Request) (search.Response, error)
}

func apiError(w http.ResponseWriter, status int, code, message string) {
	respond(w, status, map[string]any{"error": map[string]string{"code": code, "message": message}})
}
func searchHandler(s searcher) http.HandlerFunc {
	// Limit concurrent requests to avoid unbounded CPU queues and memory pressure.
	slots := make(chan struct{}, 2)
	return func(w http.ResponseWriter, r *http.Request) {
		r.Body = http.MaxBytesReader(w, r.Body, 32<<10)
		var req search.Request
		dec := json.NewDecoder(r.Body)
		dec.DisallowUnknownFields()
		if err := dec.Decode(&req); err != nil {
			apiError(w, 400, "invalid_request", "expected a valid JSON search request (max 32 KiB)")
			return
		}
		if err := dec.Decode(new(any)); err != io.EOF {
			apiError(w, 400, "invalid_request", "expected a single JSON object")
			return
		}
		if err := req.Validate(); err != nil {
			apiError(w, 400, "invalid_request", err.Error())
			return
		}
		select {
		case slots <- struct{}{}:
			defer func() { <-slots }()
		default:
			apiError(w, 429, "busy", "search is busy; retry later")
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 120*time.Second)
		defer cancel()
		result, err := s.Search(ctx, req)
		if err != nil {
			var inputErr *search.APIError
			if errors.As(err, &inputErr) {
				apiError(w, 400, inputErr.Code, inputErr.Message)
				return
			}
			slog.Warn("search failed", "mode", req.Mode, "error", err)
			if errors.Is(err, context.DeadlineExceeded) || errors.Is(ctx.Err(), context.DeadlineExceeded) {
				apiError(w, 504, "search_timeout", "search exceeded its time budget")
				return
			}
			apiError(w, 503, "search_unavailable", "requested search mode could not complete; inspect API and dependency logs")
			return
		}
		respond(w, 200, result)
	}
}
