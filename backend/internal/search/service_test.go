package search

import (
	"context"
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"reflect"
	"strings"
	"testing"
)

func sample(id, version string, score float64) hit {
	return hit{ID: id, Score: &score, Source: Passage{ID: id, VersionID: version, ActID: "act", EditionID: "edition", ProvisionID: "p" + version, Number: "762-П", Path: "п. 5.4", Title: "Title", Text: "Text " + id, SourceURL: "https://www.cbr.ru/doc.pdf#page=19", SourceSHA256: "hash"}}
}
func TestRequest(t *testing.T) {
	for _, r := range []Request{{}, {Mode: "bad", Query: "x"}, {Query: "x", Limit: -1}, {Query: "x", Limit: 21}, {Query: "x", AsOf: "2023-02-29"}, {Mode: "exact", Filters: Filters{Path: "1"}}, {Mode: "exact", Query: "x", Filters: Filters{Number: "762-П"}}} {
		if r.Validate() == nil {
			t.Errorf("expected invalid %+v", r)
		}
	}
	r := Request{Query: " abc ", Filters: Filters{Number: " № 762‑п "}, AsOf: "2024-02-29"}
	if err := r.Validate(); err != nil || r.Mode != "vector" || r.Limit != 10 || r.Query != "abc" || r.Filters.Number != "762-П" {
		t.Fatalf("validation: %+v %v", r, err)
	}
}
func TestDefaultSearchMode(t *testing.T) {
	for _, day := range []string{"", "2026-04-01"} {
		for _, mode := range []string{"", "vector", "hybrid", "lexical", "hybrid+rerank"} {
			r := Request{Query: "text", Mode: mode, AsOf: day}
			if err := r.Validate(); err != nil {
				t.Fatal(err)
			}
			want := mode
			if want == "" {
				want = "vector"
			}
			if r.Mode != want {
				t.Fatalf("mode=%q date=%q: got %q want %q", mode, day, r.Mode, want)
			}
		}
	}
}
func TestFiltersSameInBothBranches(t *testing.T) {
	r := Request{Query: "text", AsOf: "2023-08-11", Filters: Filters{Number: "762-П", Path: "п. 5.4", Topic: "payment_systems"}}
	lex := queryBody(r, nil)["query"].(object)["bool"].(object)["filter"]
	vec := queryBody(r, []float64{1})["query"].(object)["knn"].(object)["embedding"].(object)["filter"].(object)["bool"].(object)["filter"]
	if !reflect.DeepEqual(lex, vec) {
		t.Fatalf("different filters: %v vs %v", lex, vec)
	}
	b, _ := json.Marshal(lex)
	for _, s := range []string{`"validity_verified":true`, `"valid_from":{"lte":"2023-08-11"}`, `"valid_to":{"gt":"2023-08-11"}`, `"exists":{"field":"valid_to"}`, `"number_normalized":"762-П"`} {
		if !strings.Contains(string(b), s) {
			t.Errorf("missing %s from %s", s, b)
		}
	}
}
func TestMergeDistinctVersions(t *testing.T) {
	lex := []hit{sample("a", "v1", 5), sample("b", "v2", 4), sample("c", "v1", 3)}
	vec := []hit{sample("b", "v2", .9), sample("c", "v1", .8)}
	out := merge("hybrid", lex, vec)
	if len(out) != 2 || out[0].ID != "b" || out[1].ID != "c" || out[0].RRFScore == nil {
		t.Fatalf("unexpected merged results: %+v", out)
	}
	if out[0].LexicalScore == nil || out[0].VectorScore == nil {
		t.Fatal("missing branch scores")
	}
	out = merge("exact", lex, nil)
	if out[0].Score != nil || out[0].LexicalScore != nil {
		t.Fatal("exact has scores")
	}
}

// Exercise the real HTTP client and search service against mock OpenSearch and ML endpoints.
func TestSearchModes(t *testing.T) {
	for _, tc := range []struct {
		mode, kind, first string
		calls             []string
	}{
		{"lexical", "bm25", "a", []string{"lexical"}},
		{"vector", "opensearch_knn", "b", []string{"embed", "vector"}},
		{"hybrid", "rrf", "b", []string{"lexical", "embed", "vector"}},
		{"hybrid+rerank", "bge_reranker", "a", []string{"lexical", "embed", "vector", "rerank"}},
		{"exact", "none", "a", []string{"exact"}},
	} {
		t.Run(tc.mode, func(t *testing.T) {
			calls := []string{}
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				var body map[string]json.RawMessage
				if err := json.NewDecoder(r.Body).Decode(&body); err != nil {
					t.Error(err)
					w.WriteHeader(400)
					return
				}
				var resp any
				switch r.URL.Path {
				case "/embed":
					calls = append(calls, "embed")
					if string(body["kind"]) != `"query"` {
						t.Error("wrong embedding prefix")
					}
					v := make([]float64, 384)
					v[0] = 1
					resp = object{"model": embeddingModel, "dimension": 384, "vectors": [][]float64{v}}
				case "/rerank":
					calls = append(calls, "rerank")
					var passages []string
					_ = json.Unmarshal(body["passages"], &passages)
					if len(passages) != 2 || !strings.Contains(passages[0], "Text b") {
						t.Errorf("unexpected rerank input %v", passages)
					}
					resp = object{"model": rerankModel, "scores": []float64{.1, .9}}
				case "/passages-v1/_search":
					hs := []hit{sample("a", "v1", 5), sample("b", "v2", 3)}
					if strings.Contains(string(body["query"]), `"knn"`) {
						calls = append(calls, "vector")
						hs = []hit{sample("b", "v2", .9)}
					} else if body["collapse"] != nil {
						calls = append(calls, "exact")
					} else {
						calls = append(calls, "lexical")
					}
					if !strings.Contains(string(body["_source"]), "embedding") || r.URL.Query().Get("allow_partial_search_results") != "false" {
						t.Error("missing source/partial settings")
					}
					resp = object{"timed_out": false, "_shards": object{"failed": 0}, "hits": object{"hits": hs}}
				default:
					t.Errorf("unexpected endpoint %s", r.URL)
					w.WriteHeader(404)
					return
				}
				_ = json.NewEncoder(w).Encode(resp)
			}))
			defer srv.Close()
			req := Request{Mode: tc.mode, Query: "text", Limit: 1}
			if tc.mode == "exact" {
				req.Query = ""
				req.Filters.Number = "762-П"
			}
			out, err := (Service{srv.URL, srv.URL, srv.Client()}).Search(context.Background(), req)
			if err != nil {
				t.Fatal(err)
			}
			if out.ScoreKind != tc.kind || len(out.Results) != 1 || out.Results[0].ID != tc.first || out.Results[0].Rank != 1 || out.TextScope != "passage_excerpt" {
				t.Fatalf("unexpected response %+v", out)
			}
			if !reflect.DeepEqual(calls, tc.calls) {
				t.Fatalf("calls %v want %v", calls, tc.calls)
			}
		})
	}
}
func TestEmptyAndUpstreamFailures(t *testing.T) {
	for _, tc := range []struct {
		name, body string
		status     int
		wantErr    bool
	}{
		{"empty", `{"timed_out":false,"_shards":{"failed":0},"hits":{"hits":[]}}`, 200, false},
		{"timeout", `{"timed_out":true,"hits":{"hits":[]}}`, 200, true},
		{"partial", `{"_shards":{"failed":1},"hits":{"hits":[]}}`, 200, true},
		{"malformed", `{"hits":{}}`, 200, true},
		{"failure", `{}`, 503, true},
	} {
		t.Run(tc.name, func(t *testing.T) {
			srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
				w.WriteHeader(tc.status)
				_, _ = w.Write([]byte(tc.body))
			}))
			defer srv.Close()
			out, err := (Service{srv.URL, srv.URL, srv.Client()}).Search(context.Background(), Request{Mode: "lexical", Query: "text", AsOf: "2023-08-11"})
			if (err != nil) != tc.wantErr {
				t.Fatalf("unexpected error: %v", err)
			}
			if !tc.wantErr && (out.Results == nil || len(out.Results) != 0 || len(out.Warnings) == 0) {
				t.Fatalf("empty response %+v", out)
			}
		})
	}
}
func TestNoSilentHybridFallback(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/embed" {
			w.WriteHeader(503)
			return
		}
		_ = json.NewEncoder(w).Encode(object{"hits": object{"hits": []hit{sample("a", "v1", 3)}}})
	}))
	defer srv.Close()
	_, err := (Service{srv.URL, srv.URL, srv.Client()}).Search(context.Background(), Request{Mode: "hybrid", Query: "x"})
	if err == nil || !strings.Contains(err.Error(), "embedding") {
		t.Fatalf("expected explicit failure, got %v", err)
	}
}

func TestHistoryRoutingAndCoverage(t *testing.T) {
	for _, d := range []string{"2022-03-31", "2026-12-10"} {
		r := Request{Query: "x", AsOf: d}
		if r.Validate() == nil {
			t.Fatalf("out of coverage: %s", d)
		}
	}
	for _, day := range []string{"", "2022-04-01", "2026-12-09"} {
		srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
			expected := "/passages-v1/_search"
			if day != "" {
				expected = "/passages-history-v1/_search"
			}
			if r.URL.Path != expected {
				t.Errorf("got path %s, expected %s", r.URL.Path, expected)
			}
			h := sample("a", "v1", 3)
			h.Source.Number = "762-П"
			h.Source.ValidityVerified = true
			h.Source.ValidFrom = "2022-04-01"
			h.Source.ValidTo = "2026-12-10"
			_ = json.NewEncoder(w).Encode(object{"hits": object{"hits": []hit{h}}})
		}))
		out, err := (Service{srv.URL, srv.URL, srv.Client()}).Search(context.Background(), Request{Query: "x", Mode: "lexical", AsOf: day})
		srv.Close()
		if err != nil || len(out.Results) != 1 {
			t.Fatalf("day %s: %v", day, err)
		}
	}
}

func TestHistoryRejectsOutsideIntervalHit(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		h := sample("a", "v1", 3)
		h.Source.Number = "762-П"
		h.Source.ValidityVerified = true
		h.Source.ValidFrom = "2022-04-01"
		h.Source.ValidTo = "2023-08-11"
		_ = json.NewEncoder(w).Encode(object{"hits": object{"hits": []hit{h}}})
	}))
	defer srv.Close()
	_, err := (Service{srv.URL, srv.URL, srv.Client()}).Search(context.Background(), Request{Query: "x", Mode: "lexical", AsOf: "2023-08-11"})
	if err == nil || !strings.Contains(err.Error(), "violates reviewed interval") {
		t.Fatalf("expected boundary error, got %v", err)
	}
}
