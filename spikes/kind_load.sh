#!/usr/bin/env bash
# "kind load" fails when Docker's containerd store holds only one platform of a multi-platform image.
# Usage: kind_load.sh IMAGE NODE...
set -euo pipefail; img=$1; shift; f=$(mktemp)
docker save --platform linux/amd64 "$img" -o "$(cygpath -m "$f" 2>/dev/null || echo "$f")"
p=(); for n in "$@"; do docker exec -i "$n" ctr -n k8s.io images import --platform linux/amd64 - < "$f" >/dev/null & p+=($!); done
for x in "${p[@]}"; do wait "$x"; done; rm -f "$f"; echo "loaded $img"
