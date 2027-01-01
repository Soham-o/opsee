#!/usr/bin/env bash
# Prepares a throwaway Linux machine for the cluster tests: pinned tools, a k3s cluster, PostgreSQL 16 and the published demo images.
# Needs root, Docker, PostgreSQL 16 and redis-server. It changes the machine, so use it only on one that is thrown away.
#   sudo RIG=/tmp/rig verification/e2e/setup.sh
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
rig="${RIG:-/tmp/rig}"
mkdir -p "$rig/bin" "$rig/dl" && cd "$rig/dl"

get() { [ -s "$1" ] || curl --fail --silent --show-error --location --retry 5 --retry-all-errors --connect-timeout 15 -o "$1" "$2"; }
get k3s "https://github.com/k3s-io/k3s/releases/download/v1.37.3%2Bk3s1/k3s"
get argocd https://github.com/argoproj/argo-cd/releases/download/v3.6.6/argocd-linux-amd64
get prometheus.tar.gz https://github.com/prometheus/prometheus/releases/download/v3.16.0/prometheus-3.16.0.linux-amd64.tar.gz
get jaeger.tar.gz https://github.com/jaegertracing/jaeger/releases/download/v2.22.0/jaeger-2.22.0-linux-amd64.tar.gz
get helm.tar.gz https://get.helm.sh/helm-v4.3.3-linux-amd64.tar.gz # the version inside Argo CD v3.6.6
get argocd-install.yaml https://raw.githubusercontent.com/argoproj/argo-cd/v3.6.6/manifests/install.yaml
get git-verify-wrapper.sh https://raw.githubusercontent.com/argoproj/argo-cd/v3.6.6/hack/git-verify-wrapper.sh # part of Argo CD's own image
sha256sum -c "$here/tools.sha256"

install -m 755 k3s argocd git-verify-wrapper.sh "$rig/bin/"
ln -sf k3s "$rig/bin/kubectl"
tar xzf prometheus.tar.gz -C "$rig/bin" --strip-components=1 --wildcards '*/prometheus'
tar xzf jaeger.tar.gz -C "$rig/bin" --strip-components=1 --wildcards '*/jaeger'
tar xzf helm.tar.gz -C "$rig/bin" --strip-components=1 linux-amd64/helm

# The two published demo images, by digest. The tests build new versions on top of them.
payments=sha256:374b167334d34268b722d3f8cbdbf55b24759136e2e1e99e46fa0b41bdf8abd6
orders=sha256:9d022fce4679fad14badc7dc3c537aae4f3d67fb79fbb03ce6179f025871ef8f
for service in payments orders; do
  docker pull --quiet "ghcr.io/soham-o/opsee-demo-$service@${!service}"
  docker tag "ghcr.io/soham-o/opsee-demo-$service@${!service}" "opsee-build:$service"
done

# A database of its own, because one test stops it without warning. The address is the one that test expects.
if [ ! -d /tmp/pgt ]; then
  install -d -o postgres -g postgres /tmp/pgt
  su postgres -c "/usr/lib/postgresql/16/bin/initdb -D /tmp/pgt --auth=trust --encoding=UTF8 --locale=C.UTF-8" >/dev/null
fi
su postgres -c "/usr/lib/postgresql/16/bin/pg_ctl -D /tmp/pgt -w start -o '-p 5544 -k /tmp' -l /tmp/pg.log"

"$rig/bin/k3s" server --disable=traefik,servicelb,metrics-server,local-storage --write-kubeconfig="$rig/kubeconfig" >"$rig/k3s.log" 2>&1 &
export KUBECONFIG="$rig/kubeconfig"
for _ in $(seq 90); do
  "$rig/bin/kubectl" wait --for=condition=Available deployment/coredns -n kube-system --timeout=2s >/dev/null 2>&1 && break
  sleep 2
done
"$rig/bin/kubectl" wait --for=condition=Available deployment/coredns -n kube-system --timeout=10s
"$rig/bin/kubectl" get nodes
