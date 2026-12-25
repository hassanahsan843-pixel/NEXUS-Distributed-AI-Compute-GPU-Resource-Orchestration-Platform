#!/usr/bin/env bash
# The agent's view (NVML in one container) of a load in another container, next to nvidia-smi on the host.
set -uo pipefail; export MSYS_NO_PATHCONV=1; mkdir -p "${1:?output folder}"; w() { (cd "$1" && { pwd -W 2>/dev/null || pwd; }); }
o=$(w "$1"); cd "$(dirname "$0")"; here=$(w .)
img=ghcr.io/astral-sh/uv:python3.13-bookworm-slim
python -m pip download -q --disable-pip-version-check --no-deps -d "$o/nvml" nvidia-ml-py || exit 1
run() { docker run --rm --gpus all --network none --memory 400m --cpus 1 -v "$here:/s:ro" -v "$o:/o:ro" "$@"; }
run --name nexus-spike-agent $img sh -c 'PYTHONPATH=$(ls /o/nvml/*.whl) python /s/s01_sampler.py 48' > "$o/agent.jsonl" & a=$!
sleep 14; run --name nexus-spike-load $img python /s/s01_load.py 20 1500 > "$o/load.txt" & l=$!
for i in $(seq 32); do nvidia-smi --query-gpu=memory.used,utilization.gpu,temperature.gpu,power.draw --format=csv,noheader,nounits | sed "s/^/$(date +%s), /"; sleep 1; done > "$o/host.csv"
nvidia-smi --query-compute-apps=pid,name,used_memory --format=csv > "$o/host_apps.csv"; wait $l; echo "load exit $?"; wait $a; echo "agent exit $?"; cat "$o/load.txt"
