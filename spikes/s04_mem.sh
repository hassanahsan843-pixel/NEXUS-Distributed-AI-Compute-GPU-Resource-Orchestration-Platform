#!/usr/bin/env bash
# Memory that cannot be reclaimed (anonymous + kernel), and with file cache, of containers matching a pattern.
export MSYS_NO_PATHCONV=1
t=0; T=0
for n in $(docker ps --format '{{.Names}}' | grep -E "$1"); do
  read -r a k c < <(docker exec "$n" sh -c "awk '/^anon /{a=\$2}/^kernel /{k=\$2}END{printf \"%d %d \",a/1048576,k/1048576}' /sys/fs/cgroup/memory.stat; awk '{printf \"%d\\n\",\$1/1048576}' /sys/fs/cgroup/memory.current")
  printf '%-34s needed %5d MiB   with cache %5d MiB\n' "$n" $((a+k)) "$c"; t=$((t+a+k)); T=$((T+c)); done
printf '%-34s needed %5d MiB   with cache %5d MiB\n' TOTAL $t $T
