#!/usr/bin/env bash
# Runs `n8n` or `node` from the pinned n8n image as if it were installed here. The name of the link to this file says which:
#   ln -s verification/phase-4/in-docker.sh /tmp/n8n        N8N_COMMAND=/tmp/n8n NODE_COMMAND=/tmp/node pytest verification/phase-4
set -euo pipefail
root="$(cd "$(dirname "$(readlink -f "$0")")/../.." && pwd)"
image="$(grep -om1 'n8nio/n8n:[^ ]*' "$root/compose.yaml")"
pass=()
while IFS='=' read -r name _; do pass+=(--env "$name"); done < <(env | grep -E '^(N8N_|OPSEE_|CHAT_ID|EVENT_KEY|CHANNEL_)[A-Z_]*=')
exec docker run --rm --init --network host --user "$(id -u):$(id -g)" --entrypoint "$(basename "$0")" "${pass[@]}" \
  --env N8N_COMMAND=n8n --env HOME="$N8N_USER_FOLDER" --volume "$N8N_USER_FOLDER:$N8N_USER_FOLDER" --volume "$root:$root:ro" "$image" "$@"
