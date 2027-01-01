#!/usr/bin/env bash
# Compares one service in three places: Git, Argo CD and the running pod. Reads only.
#   tools/show_running.sh payments prod-sim
set -euo pipefail
service="$1" place="$2"
kube() { ${KUBECTL:-kubectl --context k3d-opsee} "$@"; }

wanted="$(curl -fsSL "https://raw.githubusercontent.com/${GITOPS_REPO:-Soham-o/opsee-gitops}/main/apps/$service-$place.yaml" | grep -oE 'sha256:[0-9a-f]{64}' | head -1 || true)"
running="$(kube get pods -n "$place" -l "app.kubernetes.io/name=$service" --field-selector=status.phase=Running -o jsonpath='{range .items[*]}{.status.containerStatuses[0].imageID}{"\n"}{end}' | grep -oE 'sha256:[0-9a-f]{64}' | sort -u || true)"
echo "Git      ${wanted:-nothing}"
echo "Argo CD  $(kube get application "$service-$place" -n argocd -o jsonpath='{.status.sync.status} {.status.health.status} at commit {.status.sync.revision}')"
echo "Running  ${running:-nothing}"
kube get pods -n "$place" -l "app.kubernetes.io/name=$service"
[ -n "$wanted" ] && [ "$wanted" = "$running" ] && echo "The same digest." || { echo "Not the same digest (GitHub shows a new commit up to five minutes late)."; exit 1; }
