#!/usr/bin/env bash
# Memory of the four-node cluster and of all service profiles at the same time, each under its designed limit.
# Services get a short burst of work first, because idle numbers are too kind.
set -uo pipefail; export MSYS_NO_PATHCONV=1; cd "$(dirname "$0")"; net=nexus-spike-mem
clean() { docker rm -fv $(docker ps -aq --filter name=nexus-spike-m-) >/dev/null 2>&1; docker network rm $net >/dev/null 2>&1; }
trap clean EXIT; docker network create $net >/dev/null
vm() { docker run --rm --network none alpine:3.24 "$@"; }
avail() { vm awk '/MemAvailable/{printf "%d\n",$2/1024}' /proc/meminfo; }
# The first attempt started with too little free memory and overloaded the machine for minutes (load 191).
b=$(avail); swap=$(vm awk '/SwapFree/{printf "%d\n",$2/1024}' /proc/meminfo); load=$(vm cut -d. -f1 /proc/loadavg)
[ "$b" -ge 9000 ] && [ "$swap" -ge 1500 ] && [ "$load" -lt 12 ] || { echo "not started: $b MiB available, $swap MiB swap free, load $load. Needs 9000, 1500, below 12"; exit 2; }
r() { local n=$1 m=$2; shift 2; docker run -d --name nexus-spike-m-$n --network $net --memory $m --memory-swap $m "$@" >/dev/null; }
r postgres 1g -e POSTGRES_HOST_AUTH_METHOD=trust postgres:18.7-alpine -c shared_buffers=256MB &
r redis 134m redis:8.12.2-alpine &
r kafka 1g -e KAFKA_HEAP_OPTS="-Xms256m -Xmx512m" apache/kafka:4.4.0 &
r s3 512m chrislusf/seaweedfs:4.59 server -dir=/data -s3 -master.volumeSizeLimitMB=1024 &
r prometheus 512m prom/prometheus:v3.17.0 & r grafana 307m grafana/grafana:13.4.1 &
r loki 307m grafana/loki:3.7.11 -config.file=/etc/loki/local-config.yaml & wait
x() { docker exec nexus-spike-m-"$@" >/dev/null 2>&1; }
for i in $(seq 40); do x postgres pg_isready -h 127.0.0.1 && x kafka /opt/kafka/bin/kafka-topics.sh --bootstrap-server localhost:9092 --list && break; sleep 0.5; done
x postgres sh -c 'pgbench -U postgres -i -s 20 -q && pgbench -U postgres -c 20 -j 4 -T 15' & p1=$!
x kafka /opt/kafka/bin/kafka-producer-perf-test.sh --topic t --num-records 200000 --record-size 1024 --throughput -1 --producer-props bootstrap.servers=localhost:9092 & p2=$!
wait $p1; echo "database work: exit $?"; wait $p2; echo "Kafka work: exit $?"
bash s04_mem.sh '^nexus-spike-(control|worker|m-)'
for n in $(docker ps -a --format '{{.Names}}' | grep nexus-spike-m-); do docker inspect -f '{{.State.Status}} {{.State.OOMKilled}}' $n; done | sort | uniq -c
echo "available in Docker: before $b MiB, with everything $(avail) MiB"
