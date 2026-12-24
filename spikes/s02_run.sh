#!/usr/bin/env bash
# GPU in Kubernetes on WSL2, from nothing: cluster (two nodes are enough here), device plugin, restricted pod that computes on the GPU.
set -euo pipefail; cd "$(dirname "$0")"
: "${KUBECONFIG:?set KUBECONFIG to a separate file, so that your own contexts stay unchanged}"
img=ghcr.io/astral-sh/uv:python3.13-bookworm-slim
kind get clusters 2>/dev/null | grep -qx nexus-spike || head -n -2 kind-nexus.yaml | kind create cluster -q --config - --kubeconfig "$KUBECONFIG"
for n in $(kind get nodes --name nexus-spike); do docker update --memory 1200m --memory-swap 1200m "$n" >/dev/null; done
plugin=nvcr.io/nvidia/k8s-device-plugin:v0.20.2
bash kind_load.sh $img nexus-spike-worker & x=$!
has() { docker exec nexus-spike-worker crictl inspecti -q $plugin >/dev/null 2>&1; }
if ! has; then   # fetched on the host: Docker's DNS failed for minutes at a time on this machine
  # PLUGIN_TAR may name an archive made earlier by fetch_image.py
  t=$(mktemp -d); [ -n "${PLUGIN_TAR:-}" ] && cp "$PLUGIN_TAR" "$t/i.tar" || python fetch_image.py $plugin "$(cygpath -m "$t" 2>/dev/null || echo "$t")/i.tar"
  docker exec -i nexus-spike-worker ctr -n k8s.io images import - < "$t/i.tar" >/dev/null; rm -r "$t"; fi
has || { echo "plugin image is not on the node"; exit 1; }; wait $x
k() { kubectl --context kind-nexus-spike "$@"; }
k apply -f s02_plugin.yaml >/dev/null
k wait node/nexus-spike-worker --for=jsonpath='{.status.allocatable.nvidia\.com/gpu}'=1 --timeout=60s
k delete ns gpu-test --ignore-not-found >/dev/null; k create ns gpu-test >/dev/null; k label ns gpu-test pod-security.kubernetes.io/enforce=restricted >/dev/null
k -n gpu-test create configmap t --from-file=s02_cuda_check.py >/dev/null
u=$(nvidia-smi --query-gpu=uuid --format=csv,noheader | tr -d '\r')
sed "s/NAME/with-gpu/;s/UUID\"/$u\"/;s/COUNT/1/" s02_pod.yaml | k apply -f - >/dev/null
k -n gpu-test wait pod/with-gpu --for=jsonpath='{.status.phase}'=Succeeded --timeout=60s; k -n gpu-test logs with-gpu
