package search

import "sort"

type RankedHit struct {
	ID    string
	Score float64
}

// Fuse implements rank-based RRF; scores of source engines are not compared.
// A duplicate within one input list contributes only once (its first rank).
// Ties are resolved by ID, making experiments reproducible.
func Fuse(k int, lists ...[]string) []RankedHit {
	if k <= 0 {
		k = 60
	}
	scores := map[string]float64{}
	for _, list := range lists {
		seen := map[string]bool{}
		for i, id := range list {
			if id == "" || seen[id] {
				continue
			}
			seen[id] = true
			scores[id] += 1 / (float64(k) + float64(i+1))
		}
	}
	out := make([]RankedHit, 0, len(scores))
	for id, score := range scores {
		out = append(out, RankedHit{ID: id, Score: score})
	}
	sort.Slice(out, func(i, j int) bool {
		if out[i].Score == out[j].Score {
			return out[i].ID < out[j].ID
		}
		return out[i].Score > out[j].Score
	})
	return out
}
