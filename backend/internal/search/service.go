package search

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"math"
	"net/http"
	"sort"
	"strings"
	"time"
	"unicode"
	"unicode/utf8"
)

const (
	candidateLimit = 50
	rerankLimit    = 20
	rrfK           = 60
	embeddingModel = "intfloat/multilingual-e5-small"
	rerankModel    = "BAAI/bge-reranker-v2-m3"
	historyStart   = "2022-04-01"
	historyEnd     = "2026-12-10" // exclusive reviewed coverage boundary, not a repeal date
)

type Filters struct {
	Number  string `json:"number,omitempty"`
	Path    string `json:"path,omitempty"`
	Topic   string `json:"topic,omitempty"`
	ActType string `json:"act_type,omitempty"`
}
type Request struct {
	Query   string  `json:"query"`
	Mode    string  `json:"mode"`
	Limit   int     `json:"limit"`
	AsOf    string  `json:"as_of,omitempty"`
	Filters Filters `json:"filters,omitempty"`
}

type Passage struct {
	ID               string `json:"id"`
	ActID            string `json:"act_id"`
	EditionID        string `json:"edition_id"`
	ProvisionID      string `json:"provision_id"`
	VersionID        string `json:"provision_version_id"`
	Number           string `json:"number_normalized"`
	ActType          string `json:"act_type"`
	Topic            string `json:"topic"`
	Path             string `json:"path"`
	Title            string `json:"title"`
	Text             string `json:"text"`
	SourceURL        string `json:"source_url"`
	SourceSHA256     string `json:"source_sha256"`
	ValidFrom        string `json:"valid_from,omitempty"`
	ValidTo          string `json:"valid_to,omitempty"`
	ValidityVerified bool   `json:"validity_verified"`
}
type Result struct {
	Passage
	Rank         int      `json:"rank"`
	Score        *float64 `json:"score,omitempty"`
	LexicalScore *float64 `json:"lexical_score,omitempty"`
	VectorScore  *float64 `json:"vector_score,omitempty"`
	RRFScore     *float64 `json:"rrf_score,omitempty"`
	RerankScore  *float64 `json:"rerank_score,omitempty"`
}
type Response struct {
	Mode       string         `json:"mode"`
	ScoreKind  string         `json:"score_kind"`
	Results    []Result       `json:"results"`
	Candidates map[string]int `json:"candidates"`
	ElapsedMS  int64          `json:"elapsed_ms"`
	AsOf       string         `json:"as_of,omitempty"`
	Warnings   []string       `json:"warnings"`
	TextScope  string         `json:"text_scope"`
}
type Service struct {
	SearchURL, MLURL string
	Client           *http.Client
}

type object = map[string]any

type APIError struct{ Code, Message string }

func (e *APIError) Error() string { return e.Message }
func invalid(msg string) error    { return &APIError{"invalid_request", msg} }

// Normalizes the common Unicode dash variants used in act numbers, not paths.
func normalizeNumber(s string) string {
	return strings.Map(func(r rune) rune {
		if unicode.IsSpace(r) || r == '№' {
			return -1
		}
		if strings.ContainsRune("‐‑‒–—−", r) {
			return '-'
		}
		return unicode.ToUpper(r)
	}, s)
}
func (r *Request) Validate() error {
	r.Query = strings.TrimSpace(r.Query)
	if r.Mode == "" {
		r.Mode = "vector"
	}
	if r.Limit == 0 {
		r.Limit = 10
	}
	if r.Limit < 1 || r.Limit > 20 {
		return invalid("limit must be between 1 and 20")
	}
	r.Filters.Number = normalizeNumber(r.Filters.Number)
	r.Filters.Path = strings.TrimSpace(r.Filters.Path)
	r.Filters.Topic = strings.TrimSpace(r.Filters.Topic)
	r.Filters.ActType = strings.TrimSpace(r.Filters.ActType)
	if utf8.RuneCountInString(r.Query) > 4000 {
		return invalid("query must be at most 4000 characters")
	}
	for _, s := range []string{r.Filters.Number, r.Filters.Path, r.Filters.Topic, r.Filters.ActType} {
		if utf8.RuneCountInString(s) > 256 {
			return invalid("filter must be at most 256 characters")
		}
	}
	switch r.Mode {
	case "lexical", "vector", "hybrid", "hybrid+rerank":
		if r.Query == "" {
			return invalid("query is required")
		}
	case "exact":
		if r.Query != "" || r.Filters.Number == "" {
			return invalid("exact requires filters.number and an empty query")
		}
	default:
		return invalid("unknown mode: use lexical, vector, hybrid, hybrid+rerank or exact")
	}
	if r.AsOf != "" {
		d, err := time.Parse("2006-01-02", r.AsOf)
		if err != nil || d.Format("2006-01-02") != r.AsOf {
			return invalid("as_of must be YYYY-MM-DD")
		}
		if r.AsOf < historyStart || r.AsOf >= historyEnd {
			return invalid("Исторический поиск доступен с 2022-04-01 по 2026-12-09 включительно")
		}
	}
	return nil
}

func filters(r Request) []object {
	out := []object{}
	for _, f := range []struct{ key, val string }{{"number_normalized", r.Filters.Number}, {"path", r.Filters.Path}, {"topic", r.Filters.Topic}, {"act_type", r.Filters.ActType}} {
		if f.val != "" {
			out = append(out, object{"term": object{f.key: f.val}})
		}
	}
	if r.AsOf != "" {
		// An unverified or undated provision can never pass the as-of filter.
		out = append(out, object{"term": object{"validity_verified": true}}, object{"range": object{"valid_from": object{"lte": r.AsOf}}}, object{"bool": object{"minimum_should_match": 1, "should": []object{
			{"range": object{"valid_to": object{"gt": r.AsOf}}},
			{"bool": object{"must_not": []object{{"exists": object{"field": "valid_to"}}}}},
		}}})
	}
	return out
}
func queryBody(r Request, vector []float64) object {
	f := filters(r)
	body := object{"size": candidateLimit, "_source": object{"excludes": []string{"embedding"}}, "track_total_hits": false, "timeout": "10s"}
	if vector != nil {
		spec := object{"vector": vector, "k": candidateLimit}
		if len(f) > 0 {
			spec["filter"] = object{"bool": object{"filter": f}}
		}
		body["query"] = object{"knn": object{"embedding": spec}}
	} else if r.Mode == "exact" {
		// Bounded exact metadata lookup. Group on version before selecting the
		// representative passage; deterministic version and passage ID order.
		body["query"] = object{"bool": object{"filter": f}}
		body["collapse"] = object{"field": "provision_version_id"}
		body["sort"] = []object{{"provision_version_id": "asc"}, {"id": "asc"}}
	} else {
		body["query"] = object{"bool": object{"must": []object{{"multi_match": object{"query": r.Query, "fields": []string{"text", "title^1.5"}, "type": "best_fields"}}}, "filter": f}}
		body["sort"] = []object{{"_score": "desc"}, {"id": "asc"}}
	}
	return body
}

func (s Service) post(ctx context.Context, endpoint string, in, out any) error {
	raw, err := json.Marshal(in)
	if err != nil {
		return err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, endpoint, bytes.NewReader(raw))
	if err != nil {
		return err
	}
	req.Header.Set("Content-Type", "application/json")
	client := s.Client
	if client == nil {
		client = http.DefaultClient
	}
	res, err := client.Do(req)
	if err != nil {
		return err
	}
	defer res.Body.Close()
	if res.StatusCode < 200 || res.StatusCode >= 300 {
		return fmt.Errorf("upstream HTTP %d", res.StatusCode)
	}
	dec := json.NewDecoder(io.LimitReader(res.Body, 16<<20))
	if err = dec.Decode(out); err != nil {
		return err
	}
	if err = dec.Decode(new(any)); err != io.EOF {
		return errors.New("unexpected upstream trailing data")
	}
	return nil
}

type hit struct {
	ID     string   `json:"_id"`
	Score  *float64 `json:"_score"`
	Source Passage  `json:"_source"`
}

func (s Service) retrieve(ctx context.Context, r Request, vector []float64) ([]hit, error) {
	var out struct {
		TimedOut bool `json:"timed_out"`
		Shards   struct {
			Failed int `json:"failed"`
		} `json:"_shards"`
		Hits struct {
			Hits []hit `json:"hits"`
		} `json:"hits"`
	}
	index := "passages-v1"
	if r.AsOf != "" {
		index = "passages-history-v1"
	}
	err := s.post(ctx, strings.TrimRight(s.SearchURL, "/")+"/"+index+"/_search?allow_partial_search_results=false", queryBody(r, vector), &out)
	if err != nil {
		return nil, err
	}
	if out.TimedOut || out.Shards.Failed > 0 || out.Hits.Hits == nil {
		return nil, errors.New("incomplete search response")
	}
	for _, h := range out.Hits.Hits {
		p := h.Source
		if h.ID == "" || p.ID != h.ID || p.VersionID == "" || p.ProvisionID == "" || p.ActID == "" || p.EditionID == "" || p.SourceURL == "" || p.Text == "" || (r.Mode != "exact" && h.Score == nil) {
			return nil, errors.New("invalid search hit")
		}
		if r.AsOf != "" && (!p.ValidityVerified || p.Number != "762-П" || p.ValidFrom == "" || p.ValidTo == "" || p.ValidFrom > r.AsOf || p.ValidTo <= r.AsOf) {
			return nil, errors.New("history hit violates reviewed interval")
		}
	}
	return out.Hits.Hits, nil
}
func (s Service) embed(ctx context.Context, q string) ([]float64, error) {
	var out struct {
		Model     string      `json:"model"`
		Dimension int         `json:"dimension"`
		Vectors   [][]float64 `json:"vectors"`
	}
	if err := s.post(ctx, strings.TrimRight(s.MLURL, "/")+"/embed", object{"kind": "query", "texts": []string{q}}, &out); err != nil {
		return nil, err
	}
	if out.Model != embeddingModel || out.Dimension != 384 || len(out.Vectors) != 1 || len(out.Vectors[0]) != 384 {
		return nil, errors.New("invalid embedding response")
	}
	sum := 0.0
	for _, v := range out.Vectors[0] {
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return nil, errors.New("nonfinite embedding")
		}
		sum += v * v
	}
	if sum == 0 || math.IsInf(sum, 0) {
		return nil, errors.New("invalid embedding norm")
	}
	return out.Vectors[0], nil
}
func (s Service) rerank(ctx context.Context, q string, rows []Result) error {
	if len(rows) == 0 {
		return nil
	}
	passages := make([]string, len(rows))
	for i, v := range rows {
		passages[i] = v.Title + " | " + v.Path + " | " + v.Text
	}
	var out struct {
		Model  string    `json:"model"`
		Scores []float64 `json:"scores"`
	}
	if err := s.post(ctx, strings.TrimRight(s.MLURL, "/")+"/rerank", object{"query": q, "passages": passages}, &out); err != nil {
		return err
	}
	if out.Model != rerankModel || len(out.Scores) != len(rows) {
		return errors.New("invalid reranker response")
	}
	for i, v := range out.Scores {
		if math.IsNaN(v) || math.IsInf(v, 0) {
			return errors.New("nonfinite rerank score")
		}
		rows[i].RerankScore = &out.Scores[i]
		rows[i].Score = &out.Scores[i]
	}
	sort.SliceStable(rows, func(i, j int) bool { return *rows[i].Score > *rows[j].Score })
	return nil
}
func merge(mode string, lex, vec []hit) []Result {
	rows := map[string]Result{}
	orders := [][]string{}
	for j, hs := range [][]hit{lex, vec} {
		order := []string{}
		for _, h := range hs {
			r, ok := rows[h.ID]
			if !ok {
				r.Passage = h.Source
			}
			if mode == "exact" {
				// Exact metadata lookup has no relevance score.
			} else if j == 0 {
				r.LexicalScore = h.Score
			} else {
				r.VectorScore = h.Score
			}
			rows[h.ID] = r
			order = append(order, h.ID)
		}
		orders = append(orders, order)
	}
	ranked := []Result{}
	switch mode {
	case "hybrid", "hybrid+rerank":
		for _, h := range Fuse(rrfK, orders...) {
			r := rows[h.ID]
			v := h.Score
			r.RRFScore = &v
			r.Score = &v
			ranked = append(ranked, r)
		}
	default:
		order := orders[0]
		if mode == "vector" {
			order = orders[1]
		}
		for _, id := range order {
			r := rows[id]
			if mode == "vector" {
				r.Score = r.VectorScore
			} else if mode != "exact" {
				r.Score = r.LexicalScore
			}
			ranked = append(ranked, r)
		}
	}
	// Retain the best-ranked chunk for each provision version, not just act or provision.
	seen := map[string]bool{}
	out := []Result{}
	for _, r := range ranked {
		if !seen[r.VersionID] {
			out = append(out, r)
			seen[r.VersionID] = true
		}
	}
	return out
}

func (s Service) Search(ctx context.Context, r Request) (Response, error) {
	start := time.Now()
	if err := r.Validate(); err != nil {
		return Response{}, err
	}
	out := Response{Mode: r.Mode, Results: []Result{}, Candidates: map[string]int{}, Warnings: []string{}, AsOf: r.AsOf, TextScope: "passage_excerpt"}
	var lex, vec []hit
	var err error
	// Sequential branches avoid parallel ML work on the CPU-only local instance.
	if r.Mode != "vector" {
		lex, err = s.retrieve(ctx, r, nil)
		if err != nil {
			return Response{}, fmt.Errorf("lexical/metadata retrieval: %w", err)
		}
		key := "lexical"
		if r.Mode == "exact" {
			key = "exact"
		}
		out.Candidates[key] = len(lex)
	}
	if r.Mode == "vector" || r.Mode == "hybrid" || r.Mode == "hybrid+rerank" {
		vector, e := s.embed(ctx, r.Query)
		if e != nil {
			return Response{}, fmt.Errorf("embedding: %w", e)
		}
		vec, err = s.retrieve(ctx, r, vector)
		if err != nil {
			return Response{}, fmt.Errorf("vector retrieval: %w", err)
		}
		out.Candidates["vector"] = len(vec)
	}
	rows := merge(r.Mode, lex, vec)
	out.Candidates["unique_versions"] = len(rows)
	switch r.Mode {
	case "lexical":
		out.ScoreKind = "bm25"
	case "vector":
		out.ScoreKind = "opensearch_knn"
	case "hybrid":
		out.ScoreKind = "rrf"
	case "exact":
		out.ScoreKind = "none"
		out.Warnings = append(out.Warnings, "exact lookup is bounded to 50 distinct versions; representative passage is not the full provision")
	case "hybrid+rerank":
		if len(rows) > rerankLimit {
			rows = rows[:rerankLimit]
		}
		out.Candidates["reranked"] = len(rows)
		if err = s.rerank(ctx, r.Query, rows); err != nil {
			return Response{}, fmt.Errorf("rerank: %w", err)
		}
		out.ScoreKind = "bge_reranker"
	}
	if len(rows) > r.Limit {
		rows = rows[:r.Limit]
	}
	for i := range rows {
		rows[i].Rank = i + 1
	}
	out.Results = rows
	if r.AsOf != "" {
		out.Warnings = append(out.Warnings, "Проверенные интервалы только для основного текста 762-П (01.04.2022–09.12.2026); приложения не включены. Конечная граница покрытия не означает утрату силы. Отсутствие результата не означает отсутствия применимых норм.")
	} else {
		out.Warnings = append(out.Warnings, "Поиск по исходным публикациям, не по консолидированной редакции. Для исторической версии 762-П укажите дату.")
	}
	out.ElapsedMS = time.Since(start).Milliseconds()
	return out, nil
}
