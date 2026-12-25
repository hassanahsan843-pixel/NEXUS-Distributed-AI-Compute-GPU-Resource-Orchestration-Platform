#!/usr/bin/env bash
# Does the cluster's network plug-in enforce network policies? Needs KUBECONFIG of the spike cluster.
set -uo pipefail; export MSYS_NO_PATHCONV=1; cd "$(dirname "$0")"
k() { kubectl --context kind-nexus-spike "$@"; }
pod() { cat <<Y
apiVersion: v1
kind: Pod
metadata: { name: $2, namespace: $1, labels: { attempt: "$3" } }
spec:
  nodeName: $4
  automountServiceAccountToken: false
  terminationGracePeriodSeconds: 0
  containers: [{ name: c, image: "busybox:1.36", imagePullPolicy: Never, command: [sh, -c, "echo ok > /tmp/index.html; exec httpd -f -p 8080 -h /tmp"] }]
---
Y
}
for ns in org-a org-b; do k create ns $ns --dry-run=client -o yaml | k apply -f - >/dev/null; done
{ pod org-a client 1 nexus-spike-worker2; pod org-a peer 1 nexus-spike-worker3; pod org-a other 2 nexus-spike-worker3
  pod org-b foreign 1 nexus-spike-worker2; } | k apply -f - >/dev/null
k wait -n org-a --for=condition=Ready pod --all --timeout=25s >/dev/null || { k get pods -A | grep org-; exit 2; }; k wait -n org-b --for=condition=Ready pod --all --timeout=60s >/dev/null
ip() { k get pod -n $1 $2 -o jsonpath='{.status.podIP}'; }
api=$(k get svc kubernetes -o jsonpath='{.spec.clusterIP}'); node=$(k get node nexus-spike-worker3 -o jsonpath='{.status.addresses[0].address}')
own=$(k get node nexus-spike-worker2 -o jsonpath='{.status.addresses[0].address}')
probe() { k exec -n org-a client -- sh -c "
  t() { if nc -w 2 -z \$2 \$3 2>/dev/null; then echo \"\$1 open\"; else echo \"\$1 blocked\"; fi; }
  t peer-same-attempt $(ip org-a peer) 8080; t same-org-other-job $(ip org-a other) 8080; t other-org-same-label $(ip org-b foreign) 8080
  t kubernetes-api $api 443; t kubelet-other-node $node 10250; t kubelet-own-node $own 10250; t internet 1.1.1.1 443
  nslookup -type=a kubernetes.default.svc.cluster.local >/dev/null 2>&1 && echo 'dns open' || echo 'dns blocked'"; }
probe | tr -d '\r' > /tmp/before
k apply -n org-a -f s03_policy.yaml >/dev/null; sleep 5
probe | tr -d '\r' > /tmp/after
printf '%-24s %-9s %-9s %s\n' target before after wanted
r=0; while read -r t b; do a=$(awk -v t="$t" '$1==t{print $2}' /tmp/after); case $t in peer*|dns) w=open;; *) w=blocked;; esac
  [ "$b" = open ] && [ "$a" = $w ] && m= || { m=" <--"; r=1; }; printf '%-24s %-9s %-9s %s%s\n' $t $b $a $w "$m"; done < /tmp/before
k delete ns org-a org-b --wait=false >/dev/null; exit $r
