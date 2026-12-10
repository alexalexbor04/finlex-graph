package main

import (
	"context"
	"errors"
	"finlex-graph/backend/internal/graph"
	"log/slog"
	"net/http"
	"strconv"
	"strings"
	"time"
)

type graphReader interface {
	Acts(context.Context, int, int) (graph.Item, error)
	ActDetail(context.Context, string) (graph.Item, error)
	Provisions(context.Context, string, string, int, int) (graph.Item, error)
	Version(context.Context, string) (graph.Item, error)
	Neighborhood(context.Context, string) (graph.Item, error)
}

func validID(s string) bool {
	if len(s) != 64 {
		return false
	}
	for _, r := range s {
		if !strings.ContainsRune("0123456789abcdef", r) {
			return false
		}
	}
	return true
}
func pagination(r *http.Request) (int, int, bool) {
	offset, limit := 0, 100
	var err error
	if raw := r.URL.Query().Get("offset"); raw != "" {
		offset, err = strconv.Atoi(raw)
		if err != nil {
			return 0, 0, false
		}
	}
	if raw := r.URL.Query().Get("limit"); raw != "" {
		limit, err = strconv.Atoi(raw)
		if err != nil {
			return 0, 0, false
		}
	}
	return offset, limit, offset >= 0 && offset <= 100000 && limit >= 1 && limit <= 200
}
func graphResponse(w http.ResponseWriter, data graph.Item, err error) {
	if errors.Is(err, graph.ErrNotFound) {
		apiError(w, 404, "not_found", "document or version not found")
		return
	}
	if err != nil {
		slog.Warn("graph read failed", "error", err)
		apiError(w, 503, "graph_unavailable", "could not read knowledge graph")
		return
	}
	respond(w, 200, data)
}
func registerGraph(mux *http.ServeMux, g graphReader) {
	mux.HandleFunc("GET /api/v1/acts", func(w http.ResponseWriter, r *http.Request) {
		o, l, ok := pagination(r)
		if !ok {
			apiError(w, 400, "invalid_request", "invalid pagination")
			return
		}
		ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
		defer cancel()
		data, err := g.Acts(ctx, o, l)
		graphResponse(w, data, err)
	})
	handle := func(pattern string, read func(context.Context, string, *http.Request) (graph.Item, error)) {
		mux.HandleFunc(pattern, func(w http.ResponseWriter, r *http.Request) {
			id := r.PathValue("id")
			if !validID(id) {
				apiError(w, 400, "invalid_request", "invalid identifier")
				return
			}
			ctx, cancel := context.WithTimeout(r.Context(), 8*time.Second)
			defer cancel()
			data, err := read(ctx, id, r)
			if errors.Is(err, errGraphInput) {
				apiError(w, 400, "invalid_request", "invalid edition_id or pagination")
				return
			}
			graphResponse(w, data, err)
		})
	}
	handle("GET /api/v1/acts/{id}", func(ctx context.Context, id string, r *http.Request) (graph.Item, error) { return g.ActDetail(ctx, id) })
	handle("GET /api/v1/acts/{id}/provisions", func(ctx context.Context, id string, r *http.Request) (graph.Item, error) {
		o, l, ok := pagination(r)
		e := r.URL.Query().Get("edition_id")
		if !ok || !validID(e) {
			return nil, errGraphInput
		}
		return g.Provisions(ctx, id, e, o, l)
	})
	handle("GET /api/v1/versions/{id}", func(ctx context.Context, id string, r *http.Request) (graph.Item, error) { return g.Version(ctx, id) })
	handle("GET /api/v1/acts/{id}/graph", func(ctx context.Context, id string, r *http.Request) (graph.Item, error) {
		return g.Neighborhood(ctx, id)
	})
}

var errGraphInput = errors.New("invalid graph input")
