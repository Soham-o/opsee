#!/usr/bin/env bash
# Creates the local cluster, or brings an existing one back to the state in Git. Safe to run again.
#   GITOPS=~/opsee-gitops infra/cluster/up.sh
set -euo pipefail
cd "$(dirname "$0")"
gitops="${GITOPS:-$HOME/opsee-gitops}"
version=v3.6.6
[ -d "$gitops/argocd" ] || { echo "GITOPS must name a checkout of opsee-gitops" >&2; exit 1; }

k3d cluster list opsee >/dev/null 2>&1 || k3d cluster create --config k3d.yaml
kube() { kubectl --context k3d-opsee "$@"; }

install="$(mktemp -d)"; trap 'rm -r "$install"' EXIT
curl -sSfL -o "$install/argocd-install.yaml" "https://raw.githubusercontent.com/argoproj/argo-cd/$version/manifests/install.yaml"
(cd "$install" && sha256sum -c) < argocd.sha256

kube create namespace argocd --dry-run=client -o yaml | kube apply -f -
kube apply --server-side --force-conflicts -n argocd -f "$install/argocd-install.yaml"
# Right after they are created they have no status yet, and then `kubectl wait` ends with an error instead of waiting.
for try in $(seq 12); do
  kube wait --for=condition=Established crd/applications.argoproj.io crd/appprojects.argoproj.io --timeout=5s && break
  [ "$try" -lt 12 ] || exit 1
  sleep 2
done
kube apply -f "$gitops/argocd/settings.yaml"
# Plain HTTP, but published on 127.0.0.1 only. Traffic never leaves this computer.
kube patch configmap argocd-cmd-params-cm -n argocd --type merge -p '{"data":{"server.insecure":"true"}}'
kube patch service argocd-server -n argocd --type merge -p '{"spec":{"type":"NodePort","ports":[{"name":"http","port":80,"targetPort":8080,"nodePort":30080}]}}'
kube rollout restart deployment/argocd-server -n argocd
kube apply -f "$gitops/cluster/namespaces.yaml" -f "$gitops/cluster/admission.yaml"
kube apply -f "$gitops/argocd/projects.yaml" -f "$gitops/argocd/applications.yaml"

kube apply -f monitoring.yaml
kube create configmap prometheus -n monitoring --from-file=../../observability/prometheus/prometheus.yaml --from-file=../../observability/prometheus/alerts.yaml \
  --dry-run=client -o yaml | kube apply -f -
kube rollout status deployment/argocd-server -n argocd --timeout=300s
kube rollout status deployment/prometheus -n monitoring --timeout=300s
echo "The cluster is ready. Argo CD: http://localhost:30080  Prometheus: http://localhost:30090"
