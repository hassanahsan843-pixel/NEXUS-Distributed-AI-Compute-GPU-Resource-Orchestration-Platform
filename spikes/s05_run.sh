#!/usr/bin/env bash
# Runs the S3 contract against a throwaway SeaweedFS.
set -euo pipefail; export MSYS_NO_PATHCONV=1
cd "$(dirname "$0")"; n=nexus-spike-s3${S3_SIGNATURE:+-$S3_SIGNATURE}
trap 'docker rm -fv $n >/dev/null 2>&1 || true; docker network rm $n >/dev/null 2>&1 || true' EXIT
docker network create $n >/dev/null
k=spike; p=$(openssl rand -hex 16)
docker run -d --name $n --network $n --memory 512m -e AWS_ACCESS_KEY_ID=$k -e AWS_SECRET_ACCESS_KEY="$p" \
  chrislusf/seaweedfs:4.59 server -dir=/data -s3 -master.volumeSizeLimitMB=1024 >/dev/null
docker run -i --rm --network $n --memory 512m -e S3_ENDPOINT=http://$n:8333 -e S3_SIGNATURE="${S3_SIGNATURE:-s3v4}" -e S3_KEY=$k -e S3_SECRET="$p" \
  ghcr.io/astral-sh/uv:python3.13-bookworm-slim sh -c '
  uv pip install -q --system --no-cache boto3 && for i in $(seq 60); do python -c "
import socket;socket.create_connection((\"'$n'\",8333),1)" 2>/dev/null && break; sleep 0.5; done; sleep 3; cat > /tmp/t.py; python /tmp/t.py' < s05_s3_contract.py && r=0 || r=$?
docker stats --no-stream --format 'SeaweedFS memory after the test: {{.MemUsage}}' $n
docker inspect -f 'killed for memory: {{.State.OOMKilled}}' $n; exit $r
