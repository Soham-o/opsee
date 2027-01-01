#!/usr/bin/env bash
# Puts the pinned k3d, kubectl and argocd for 64-bit Linux (also WSL and Codespaces) into ~/.local/bin. Safe to run again.
set -euo pipefail
target="${1:-$HOME/.local/bin}"
mkdir -p "$target"
work="$(mktemp -d)"; trap 'rm -r "$work"' EXIT
cd "$work"
get() { curl --fail --silent --show-error --location --retry 6 --retry-all-errors --connect-timeout 10 -o "$1" "$2"; }
get k3d https://github.com/k3d-io/k3d/releases/download/v5.9.0/k3d-linux-amd64
get kubectl "https://github.com/k3s-io/k3s/releases/download/v1.37.3%2Bk3s1/k3s" # k3s acts as kubectl when it is called so
get argocd https://github.com/argoproj/argo-cd/releases/download/v3.6.6/argocd-linux-amd64
sha256sum -c <<'SUMS'
06d8f25bc3a971c4eb29e0ff08429b180402db0f4dec838c9eac427e296800a0  k3d
08ff1663d3e1aa392785c3d8928a33b296ccb6753037e00b490ce35a9810ec3c  kubectl
7d501846c7fadf6e2cd3d077fb522f5464f9000b795c0530a154ed080dba8a51  argocd
SUMS
install -m 755 k3d kubectl argocd "$target/"
case ":$PATH:" in *":$target:"*) ;; *) echo "Add $target to PATH:  export PATH=\"$target:\$PATH\"" ;; esac
