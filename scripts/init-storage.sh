#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/.."
docker compose exec -T neo4j sh -c 'cypher-shell -u neo4j -p "${NEO4J_AUTH#*/}"' < infra/neo4j/schema.cypher
url=http://127.0.0.1:9200/passages-v1
status=$(curl -s -o /dev/null -w '%{http_code}' -I "$url")
case "$status" in
  200) echo 'passages-v1 already exists; no destructive changes made';;
  404) curl --fail-with-body -sS -X PUT "$url" -H 'Content-Type: application/json' --data-binary @infra/opensearch/passages.json; echo;;
  *) echo "Unexpected OpenSearch status: $status" >&2; exit 1;;
esac
