package graph

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func mock(t *testing.T, run func(string, Item) ([]Item, bool)) (Repository, func()) {
	t.Helper()
	server := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.Method != "POST" || r.URL.Path != "/db/neo4j/tx/commit" {
			t.Error("unexpected endpoint")
		}
		user, pass, ok := r.BasicAuth()
		if !ok || user != "neo4j" || pass != "test-password" {
			t.Error("missing auth")
		}
		var req struct {
			Statements []struct {
				Statement  string `json:"statement"`
				Parameters Item   `json:"parameters"`
			} `json:"statements"`
		}
		if err := json.NewDecoder(r.Body).Decode(&req); err != nil || len(req.Statements) != 1 {
			t.Error("invalid request")
			w.WriteHeader(400)
			return
		}
		s := req.Statements[0]
		rows, bad := run(s.Statement, s.Parameters)
		if bad {
			json.NewEncoder(w).Encode(Item{"results": []Item{}, "errors": []Item{{"code": "Neo.ClientError.Statement.SyntaxError"}}})
			return
		}
		data := []Item{}
		for _, row := range rows {
			data = append(data, Item{"row": []Item{row}})
		}
		json.NewEncoder(w).Encode(Item{"results": []Item{{"data": data}}, "errors": []Item{}})
	}))
	return Repository{URL: server.URL, Password: "test-password", Client: server.Client()}, server.Close
}
func TestVersionReturnsFullTextAndStructure(t *testing.T) {
	repo, close := mock(t, func(q string, p Item) ([]Item, bool) {
		switch q {
		case versionQuery:
			if p["id"] != "version" {
				t.Error("wrong id")
			}
			return []Item{{"id": "version", "provision_id": "provision", "text": "complete text", "source_first_page": 19}}, false
		case versionsQuery:
			if p["id"] != "provision" {
				t.Error("wrong provision")
			}
			return []Item{{"id": "version"}}, false
		case neighborsQuery:
			return []Item{{"id": "parent", "direction": "parent"}}, false
		default:
			t.Error("unexpected query")
			return nil, true
		}
	})
	defer close()
	data, err := repo.Version(context.Background(), "version")
	if err != nil {
		t.Fatal(err)
	}
	if data["version"].(Item)["text"] != "complete text" || len(data["versions"].(Item)["items"].([]Item)) != 1 || len(data["structure"].(Item)["items"].([]Item)) != 1 {
		t.Fatalf("unexpected result %v", data)
	}
}
func TestGraphDirectionDedupAndBound(t *testing.T) {
	repo, close := mock(t, func(q string, p Item) ([]Item, bool) {
		if q == actQuery {
			return []Item{{"id": "focus"}}, false
		}
		if q != edgesQuery || !strings.Contains(q, "r.verified=true") {
			t.Error("unfiltered graph query")
		}
		edges := []Item{}
		for i := 0; i < 41; i++ {
			edges = append(edges, Item{"source": "neighbor", "target": "focus", "type": "AMENDS", "neighbor": Item{"id": "neighbor"}})
		}
		return edges, false
	})
	defer close()
	data, err := repo.Neighborhood(context.Background(), "focus")
	if err != nil {
		t.Fatal(err)
	}
	edges := data["edges"].([]Item)
	if len(edges) != 40 || len(data["nodes"].([]Item)) != 2 || data["truncated"] != true || edges[0]["source"] != "neighbor" || edges[0]["target"] != "focus" {
		t.Fatalf("unexpected graph: %v", data)
	}
}
func TestEditionScopeAndPage(t *testing.T) {
	repo, close := mock(t, func(q string, p Item) ([]Item, bool) {
		if p["id"] != "act" || p["edition"] != "edition" {
			t.Error("incorrect edition scope")
		}
		if q == editionCheckQuery {
			return []Item{{"id": "edition"}}, false
		}
		if q != provisionsQuery || p["limit"] != float64(2) || p["offset"] != float64(10) {
			t.Error("incorrect query or pagination")
		}
		return []Item{{"id": "p1"}, {"id": "p2"}}, false
	})
	defer close()
	data, err := repo.Provisions(context.Background(), "act", "edition", 10, 1)
	if err != nil {
		t.Fatal(err)
	}
	if data["has_more"] != true || len(data["items"].([]Item)) != 1 {
		t.Fatalf("unexpected page: %v", data)
	}
}
func TestNeo4jErrorAndNotFound(t *testing.T) {
	for _, bad := range []bool{false, true} {
		repo, close := mock(t, func(q string, p Item) ([]Item, bool) { return nil, bad })
		_, err := repo.Version(context.Background(), "missing")
		close()
		if err == nil || (!bad && err != ErrNotFound) || (bad && err == ErrNotFound) {
			t.Fatalf("incorrect error: %v", err)
		}
	}
}

func TestHistoryProvenance(t *testing.T) {
	repo, close := mock(t, func(q string, p Item) ([]Item, bool) {
		switch q {
		case versionQuery:
			return []Item{{"id": "history", "provision_id": "provision", "sources_json": `[{"act_number":"7079-У","path":"п. 1.3"}]`}}, false
		case versionsQuery, neighborsQuery:
			return []Item{}, false
		default:
			return nil, true
		}
	})
	defer close()
	data, err := repo.Version(context.Background(), "history")
	if err != nil {
		t.Fatal(err)
	}
	v := data["version"].(Item)
	if v["sources"].([]Item)[0]["act_number"] != "7079-У" || v["sources_json"] != nil {
		t.Fatalf("wrong provenance %v", v)
	}
}

func TestGraphReviewedReferencesAndTerms(t *testing.T) {
	repo, close := mock(t, func(q string, p Item) ([]Item, bool) {
		switch q {
		case actQuery:
			return []Item{{"id": "a", "number_normalized": "762-П"}}, false
		case edgesQuery:
			for _, token := range []string{"b:ReferencedAct", "RESOLVES_TO", "coalesce(full,b)", "source:b.id,target:a.id", "r:DEFINES", "v.history_profile IS NULL", "source_version_id:v.id", "r.verified=true"} {
				if !strings.Contains(q, token) {
					t.Errorf("missing query scope: %s", token)
				}
			}
			return []Item{{"source": "a", "target": "b", "type": "REPEALS", "source_version_id": "v", "evidence": "explicit wording", "neighbor": Item{"id": "b", "node_kind": "reference"}}, {"source": "a", "target": "c", "type": "DEFINES", "source_version_id": "v2", "neighbor": Item{"id": "c", "node_kind": "term"}}}, false
		default:
			t.Error("unexpected query")
			return nil, true
		}
	})
	defer close()
	data, err := repo.Neighborhood(context.Background(), "a")
	if err != nil {
		t.Fatal(err)
	}
	nodes := data["nodes"].([]Item)
	edges := data["edges"].([]Item)
	if len(nodes) != 3 || nodes[1]["node_kind"] != "reference" || nodes[2]["node_kind"] != "term" || edges[0]["evidence"] != "explicit wording" || edges[1]["source_version_id"] != "v2" {
		t.Fatalf("unexpected graph: %v", data)
	}
}
