package main

import (
	"context"
	"errors"
	"finlex-graph/backend/internal/search"
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

type fakeSearcher struct{ err error }

func (f fakeSearcher) Search(ctx context.Context, r search.Request) (search.Response, error) {
	return search.Response{Mode: r.Mode, Results: []search.Result{}}, f.err
}
func TestSearchHandlerValidation(t *testing.T) {
	for _, tc := range []struct {
		body   string
		status int
		err    error
	}{
		{`{"query":"text"}`, 200, nil},
		{`{"query":"text","typo":1}`, 400, nil},
		{`{"query":"text"} {}`, 400, nil},
		{`{"query":""}`, 400, nil},
		{`{"query":"text"}`, 503, errors.New("dependency down")},
		{`{"query":"text"}`, 504, context.DeadlineExceeded},
	} {
		w := httptest.NewRecorder()
		searchHandler(fakeSearcher{tc.err})(w, httptest.NewRequest(http.MethodPost, "/api/v1/search", strings.NewReader(tc.body)))
		if w.Code != tc.status {
			t.Errorf("body %s status %d want %d response %s", tc.body, w.Code, tc.status, w.Body.String())
		}
	}
}
