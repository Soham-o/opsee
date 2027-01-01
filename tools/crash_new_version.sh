#!/usr/bin/env bash
# Controlled failure for a demonstration: waits for the next version of a service, lets it become healthy, then keeps deleting its pods
# until Git asks for another version. OP.see must notice, and go back by itself. The image and Git are not touched.
#   tools/crash_new_version.sh payments prod-sim        start it BEFORE you approve the deployment
set -euo pipefail
service="$1" place="$2"
kube() { ${KUBECTL:-kubectl --context k3d-opsee} -n "$place" "$@"; }
image() { kube get deployment "$service" -o 'jsonpath={.spec.template.spec.containers[0].image}'; }
short() { local digest="${1#*@sha256:}"; echo "${digest:0:12}"; }

old="$(image)"
echo "$(date +%T) $service in $place runs $(short "$old"). Waiting for another version."
deadline=$((SECONDS + ${WAIT_SECONDS:-1800}))
until new="$(image)"; [ "$new" != "$old" ]; do [ $SECONDS -lt $deadline ] || { echo "no new version came" >&2; exit 1; }; sleep 1; done
kube rollout status "deployment/$service" --timeout=300s >/dev/null
echo "$(date +%T) $(short "$new") is running and ready. It may look healthy for a moment."
sleep "${HEALTHY_SECONDS:-15}" # OP.see must have seen it healthy; otherwise this is a slow start and not a crash
echo "$(date +%T) Crashing it from now on."
deadline=$((SECONDS + 300)) count=0
while [ "$(image)" = "$new" ]; do
  [ $SECONDS -lt $deadline ] || { echo "OP.see did not go back within five minutes" >&2; exit 1; }
  kube delete pod -l "app.kubernetes.io/name=$service" --grace-period=0 --force --wait=false >/dev/null 2>&1 && count=$((count + 1))
  sleep 1
done
echo "$(date +%T) Stopped after $count rounds: Git asks for $(short "$(image)") again."
kube rollout status "deployment/$service" --timeout=300s >/dev/null
[ "$(image)" = "$old" ] && echo "$(date +%T) The old version $(short "$old") runs again."
