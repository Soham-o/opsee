#!/bin/bash
# Both services, locked down as Kubernetes will run them, talking to each other.
set -euo pipefail
trap 'docker logs orders 2>&1 | tail -5; docker rm -f payments orders >/dev/null 2>&1; docker network rm cmp >/dev/null 2>&1' EXIT
docker network create cmp >/dev/null
lock=(--read-only --cap-drop ALL --security-opt no-new-privileges --memory 96m --pids-limit 64 --network cmp --detach)
docker run "${lock[@]}" --name payments cmp-payments payments >/dev/null
docker run "${lock[@]}" --name orders --env PAYMENTS_URL=http://payments:8080 --publish 127.0.0.1:18080:8080 cmp-orders orders >/dev/null
for _ in $(seq 30); do curl -fsS --max-time 2 http://127.0.0.1:18080/readyz >/dev/null 2>&1 && break; sleep 1; done
curl -fsS http://127.0.0.1:18080/readyz >/dev/null; sleep 1
body='{"customer_ref":"SYNTHETIC-CMP","currency":"INR","lines":[{"sku":"DEMO-DESK","quantity":1,"unit_price_minor":10000}]}'
curl -fsS -H 'content-type: application/json' -d "$body" http://127.0.0.1:18080/orders | jq -e '.status == "confirmed"' >/dev/null
for c in payments orders; do echo "FACT user_$c $(docker inspect -f '{{.Config.User}} readonly={{.HostConfig.ReadonlyRootfs}}' $c)"; echo "FACT memory_$c $(docker stats --no-stream --format '{{.MemUsage}}' $c)"; done
echo "FACT flow pass"
