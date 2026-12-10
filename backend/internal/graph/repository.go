// Package graph exposes the canonical legal data stored in Neo4j.
package graph

import (
	"bytes"
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"io"
	"net/http"
	"strings"
)

type Item = map[string]any

type Repository struct {
	URL, Password string
	Client        *http.Client
}

var ErrNotFound = errors.New("not found")

// Only fixed, read-only Cypher statements defined below are used; input is bound
// as parameters. The client never accepts arbitrary Cypher from API callers.
func (r Repository) query(ctx context.Context, statement string, params Item) ([]Item, error) {
	body, err := json.Marshal(Item{"statements": []Item{{"statement": statement, "parameters": params}}})
	if err != nil {
		return nil, err
	}
	req, err := http.NewRequestWithContext(ctx, http.MethodPost, strings.TrimRight(r.URL, "/")+"/db/neo4j/tx/commit", bytes.NewReader(body))
	if err != nil {
		return nil, err
	}
	req.SetBasicAuth("neo4j", r.Password)
	req.Header.Set("Content-Type", "application/json")
	client := r.Client
	if client == nil {
		client = http.DefaultClient
	}
	res, err := client.Do(req)
	if err != nil {
		return nil, err
	}
	defer res.Body.Close()
	if res.StatusCode != 200 {
		return nil, fmt.Errorf("Neo4j HTTP %d", res.StatusCode)
	}
	var out struct {
		Results []struct {
			Data []struct {
				Row []Item `json:"row"`
			} `json:"data"`
		} `json:"results"`
		Errors []struct {
			Code string `json:"code"`
		} `json:"errors"`
	}
	dec := json.NewDecoder(io.LimitReader(res.Body, 16<<20))
	if err = dec.Decode(&out); err != nil {
		return nil, err
	}
	if err = dec.Decode(new(any)); err != io.EOF {
		return nil, errors.New("unexpected trailing Neo4j data")
	}
	if len(out.Errors) > 0 {
		return nil, fmt.Errorf("Neo4j error: %s", out.Errors[0].Code)
	}
	if len(out.Results) != 1 || out.Results[0].Data == nil {
		return nil, errors.New("invalid Neo4j response")
	}
	items := []Item{}
	for _, row := range out.Results[0].Data {
		if len(row.Row) != 1 || row.Row[0] == nil {
			return nil, errors.New("invalid Neo4j row")
		}
		items = append(items, row.Row[0])
	}
	return items, nil
}

const actFields = `a{.id,.number_normalized,.title,.type,.adoption_date,.registration_date,.registration_number,.publication_date,.topic}`
const editionFields = `e{.id,.label,.publication_date,.source_url,.source_sha256,.retrieved_on,.coverage,.history_profile}`
const actsQuery = `MATCH (a:Act) RETURN ` + actFields + ` AS item ORDER BY a.adoption_date DESC,a.id SKIP $offset LIMIT $limit`
const actQuery = `MATCH (a:Act {id:$id}) RETURN ` + actFields + ` AS item`
const editionsQuery = `MATCH (:Act {id:$id})-[:HAS_EDITION]->(e:Edition) RETURN ` + editionFields + ` AS item ORDER BY e.publication_date DESC,e.id LIMIT 201`
const editionCheckQuery = `MATCH (:Act {id:$id})-[:HAS_EDITION]->(e:Edition {id:$edition}) RETURN e{.id} AS item`
const provisionsQuery = `MATCH (a:Act {id:$id})-[:HAS_EDITION]->(e:Edition {id:$edition})-[:INCLUDES]->(v:ProvisionVersion)<-[:HAS_VERSION]-(p:Provision)<-[:HAS_PROVISION]-(a)
RETURN p{.id,.path,version_id:v.id,edition_id:e.id,validity_verified:v.validity_verified} AS item ORDER BY p.path,p.id,v.id SKIP $offset LIMIT $limit`
const versionQuery = `MATCH (p:Provision)-[:HAS_VERSION]->(v:ProvisionVersion {id:$id})<-[:INCLUDES]-(e:Edition)<-[:HAS_EDITION]-(a:Act)
WHERE p.act_id=a.id
RETURN v{.id,.text,.source_url,.source_sha256,.source_first_page,.source_last_page,.validity_verified,.valid_from,.valid_to,.history_profile,.sources_json,provision_id:p.id,path:p.path,act:` + actFields + `,edition:` + editionFields + `} AS item`
const versionsQuery = `MATCH (p:Provision {id:$id})-[:HAS_VERSION]->(v:ProvisionVersion)<-[:INCLUDES]-(e:Edition)
RETURN v{.id,.validity_verified,.valid_from,.valid_to,.history_profile,edition:` + editionFields + `} AS item ORDER BY e.publication_date DESC,v.id LIMIT 201`
const neighborsQuery = `MATCH (p:Provision {id:$id})-[r:CONTAINS]-(other:Provision)
RETURN other{.id,.path,direction:CASE WHEN startNode(r)=p THEN 'child' ELSE 'parent' END} AS item ORDER BY other.path,other.id LIMIT 201`

// Terms are stored on the defining publication version. Project them into
// the act neighborhood for visualization, retaining the actual source version.
const edgesQuery = `CALL {
 MATCH (a:Act {id:$id})-[r:AMENDS|REPEALS|IMPLEMENTS|CITES]-(b)
 WHERE r.verified=true AND a.id<>b.id AND (b:Act OR b:ReferencedAct)
 OPTIONAL MATCH (b:ReferencedAct)-[:RESOLVES_TO]->(full:Act)
 WITH a,r,coalesce(full,b) AS n
 WHERE n.id<>a.id
 RETURN {source:CASE WHEN startNode(r)=a THEN a.id ELSE n.id END,target:CASE WHEN endNode(r)=a THEN a.id ELSE n.id END,type:type(r),review_id:r.review_id,source_url:r.source_url,source_sha256:r.source_sha256,evidence:r.evidence,source_path:r.source_path,source_version_id:r.source_version_id,note:r.note,neighbor:n{.id,.number_normalized,.title,.type,.adoption_date,node_kind:CASE WHEN n:ReferencedAct THEN 'reference' ELSE 'act' END}} AS item
 UNION ALL
 MATCH (b:Act)-[r:AMENDS|REPEALS|IMPLEMENTS|CITES]->(:ReferencedAct)-[:RESOLVES_TO]->(a:Act {id:$id})
 WHERE r.verified=true AND a.id<>b.id
 RETURN {source:b.id,target:a.id,type:type(r),review_id:r.review_id,source_url:r.source_url,source_sha256:r.source_sha256,evidence:r.evidence,source_path:r.source_path,source_version_id:r.source_version_id,note:r.note,neighbor:b{.id,.number_normalized,.title,.type,.adoption_date,node_kind:'act'}} AS item
 UNION ALL
 MATCH (a:Act {id:$id})-[:HAS_PROVISION]->(:Provision)-[:HAS_VERSION]->(v:ProvisionVersion)-[r:DEFINES]->(t:Term)
 WHERE r.verified=true AND v.history_profile IS NULL
 RETURN {source:a.id,target:t.id,type:type(r),review_id:r.review_id,source_url:r.source_url,source_sha256:r.source_sha256,evidence:r.evidence,source_path:r.source_path,source_version_id:v.id,note:r.note,neighbor:{id:t.id,number_normalized:t.name,title:t.name,type:'Термин',node_kind:'term'}} AS item
} RETURN item ORDER BY item.type,item.target,item.source_sha256,item.source_version_id LIMIT 41`

func one(rows []Item, err error) (Item, error) {
	if err != nil {
		return nil, err
	}
	if len(rows) == 0 {
		return nil, ErrNotFound
	}
	if len(rows) != 1 {
		return nil, errors.New("ambiguous identity")
	}
	return rows[0], nil
}
func page(rows []Item, offset, limit int) Item {
	more := len(rows) > limit
	if more {
		rows = rows[:limit]
	}
	return Item{"items": rows, "offset": offset, "limit": limit, "has_more": more}
}
func (r Repository) Acts(ctx context.Context, offset, limit int) (Item, error) {
	rows, err := r.query(ctx, actsQuery, Item{"offset": offset, "limit": limit + 1})
	if err != nil {
		return nil, err
	}
	return page(rows, offset, limit), nil
}
func (r Repository) Act(ctx context.Context, id string) (Item, error) {
	return one(r.query(ctx, actQuery, Item{"id": id}))
}
func (r Repository) ActDetail(ctx context.Context, id string) (Item, error) {
	a, err := r.Act(ctx, id)
	if err != nil {
		return nil, err
	}
	ed, err := r.query(ctx, editionsQuery, Item{"id": id})
	if err != nil {
		return nil, err
	}
	return Item{"act": a, "editions": page(ed, 0, 200)}, nil
}
func (r Repository) Provisions(ctx context.Context, id, edition string, offset, limit int) (Item, error) {
	p := Item{"id": id, "edition": edition, "offset": offset, "limit": limit + 1}
	if _, err := one(r.query(ctx, editionCheckQuery, p)); err != nil {
		return nil, err
	}
	rows, err := r.query(ctx, provisionsQuery, p)
	if err != nil {
		return nil, err
	}
	return page(rows, offset, limit), nil
}
func (r Repository) Version(ctx context.Context, id string) (Item, error) {
	v, err := one(r.query(ctx, versionQuery, Item{"id": id}))
	if err != nil {
		return nil, err
	}
	if raw, ok := v["sources_json"].(string); ok && raw != "" {
		var sources []Item
		if err := json.Unmarshal([]byte(raw), &sources); err != nil || len(sources) == 0 {
			return nil, errors.New("invalid source provenance")
		}
		v["sources"] = sources
	}
	delete(v, "sources_json")
	pid, ok := v["provision_id"].(string)
	if !ok || pid == "" {
		return nil, errors.New("missing provision identity")
	}
	versions, err := r.query(ctx, versionsQuery, Item{"id": pid})
	if err != nil {
		return nil, err
	}
	neighbors, err := r.query(ctx, neighborsQuery, Item{"id": pid})
	if err != nil {
		return nil, err
	}
	return Item{"version": v, "versions": page(versions, 0, 200), "structure": page(neighbors, 0, 200)}, nil
}
func (r Repository) Neighborhood(ctx context.Context, id string) (Item, error) {
	a, err := r.Act(ctx, id)
	if err != nil {
		return nil, err
	}
	edges, err := r.query(ctx, edgesQuery, Item{"id": id})
	if err != nil {
		return nil, err
	}
	more := len(edges) > 40
	if more {
		edges = edges[:40]
	}
	nodes := []Item{a}
	seen := map[string]bool{id: true}
	for _, e := range edges {
		b, ok := e["neighbor"].(map[string]any)
		if !ok {
			return nil, errors.New("missing neighbor")
		}
		bid, ok := b["id"].(string)
		if !ok || bid == "" {
			return nil, errors.New("missing neighbor identity")
		}
		if !seen[bid] {
			nodes = append(nodes, b)
			seen[bid] = true
		}
		delete(e, "neighbor")
	}
	return Item{"focus_id": id, "nodes": nodes, "edges": edges, "truncated": more, "scope": "verified_publication_relations_one_hop"}, nil
}
