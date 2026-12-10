package main

import (
	"context"
	"finlex-graph/backend/internal/graph"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type fakeGraph struct{}

func (fakeGraph) Acts(ctx context.Context, o, l int) (graph.Item, error) {
	return graph.Item{"offset": o, "limit": l}, nil
}
func (fakeGraph) ActDetail(context.Context, string) (graph.Item, error) {
	return nil, graph.ErrNotFound
}
func (fakeGraph) Provisions(context.Context, string, string, int, int) (graph.Item, error) {
	return graph.Item{"items": []graph.Item{}}, nil
}
func (fakeGraph) Version(context.Context, string) (graph.Item, error) {
	return graph.Item{"version": graph.Item{"text": "complete"}}, nil
}
func (fakeGraph) Neighborhood(context.Context, string) (graph.Item, error) {
	return graph.Item{"nodes": []graph.Item{}}, nil
}
func TestGraphRoutes(t *testing.T) {
	mux := http.NewServeMux()
	registerGraph(mux, fakeGraph{})
	id := strings.Repeat("a", 64)
	for _, tc := range []struct {
		url  string
		code int
	}{{"/api/v1/acts", 200}, {"/api/v1/acts?limit=201", 400}, {"/api/v1/acts?offset=-1", 400}, {"/api/v1/acts/no", 400}, {"/api/v1/acts/" + id, 404}, {"/api/v1/versions/" + id, 200}, {"/api/v1/acts/" + id + "/graph", 200}, {"/api/v1/acts/" + id + "/provisions", 400}, {"/api/v1/acts/" + id + "/provisions?edition_id=" + id, 200}} {
		r := httptest.NewRecorder()
		mux.ServeHTTP(r, httptest.NewRequest("GET", tc.url, nil))
		if r.Code != tc.code {
			t.Fatalf("%s: %d != %d, %s", tc.url, r.Code, tc.code, r.Body.String())
		}
	}
}
