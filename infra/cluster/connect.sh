#!/usr/bin/env bash
# Connects OP.see and the cluster: a read-only Argo CD token for the worker, and a shared network. Safe to run again.
set -euo pipefail
cd "$(dirname "$0")/../.."
config="$(mktemp -d)"; trap 'rm -r "$config"' EXIT
password="$(kubectl --context k3d-opsee get secret argocd-initial-admin-secret -n argocd -o jsonpath='{.data.password}' | base64 -d)"
cli() { argocd --config "$config/argocd" "$@"; }
# A server that has just started may refuse the first connections.
for try in $(seq 10); do
  cli login localhost:30080 --plaintext --username admin --password "$password" >/dev/null && break
  [ "$try" -lt 10 ] || exit 1
  sleep 3
done
cli account generate-token --account opsee --expires-in 2160h > "$config/access" # 90 days; the account may only read applications
cat "$config/access" > secrets/argocd_access

grep -q '^COMPOSE_FILE=' .env 2>/dev/null || printf '\nCOMPOSE_FILE=compose.yaml:infra/cluster/compose.yaml\n' >> .env
docker compose up -d --wait --force-recreate api worker
echo "Connected. Next: make preflight"
