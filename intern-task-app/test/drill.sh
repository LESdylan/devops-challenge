#!/usr/bin/env bash
# Hang a pod with an idle TCP connection and time the probes. Options: HANG, EXPECT_RESTART, PROBES.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=test/lib.sh
. test/lib.sh
hang=${HANG:-60}
want_restart=${EXPECT_RESTART:-0}
now() { python3 -c 'import time; print(f"{time.time():.2f}")'; }
since() { python3 -c "print(f'{$(now) - $1:.1f}')"; }
late() { python3 -c "import sys; sys.exit(0 if $1 > $2 else 1)"; }
jp() { local q=${!#}; k get "${@:1:$#-1}" -o jsonpath="$q"; }
need_cluster

tmp=$(mktemp -d)
cleanup() {
  jobs -p | xargs kill 2>/dev/null || true
  if [ "${PROBES:-}" = tcpsocket ]; then
    k replace -f k8s/deployment.yaml >/dev/null
  fi
  k scale deployment/intern-task-app --replicas=1 >/dev/null 2>&1 || true
  k rollout status deployment/intern-task-app --timeout=60s >/dev/null 2>&1 || true
  rm -rf "$tmp"
}
trap cleanup EXIT

if [ "${PROBES:-}" = tcpsocket ]; then
  echo "PROBES=tcpsocket: both probes swapped for tcpSocket on port http"
  k patch deployment/intern-task-app --type=json -p '[
    {"op": "remove", "path": "/spec/template/spec/containers/0/readinessProbe/httpGet"},
    {"op": "add", "path": "/spec/template/spec/containers/0/readinessProbe/tcpSocket",
     "value": {"port": "http"}},
    {"op": "remove", "path": "/spec/template/spec/containers/0/livenessProbe/httpGet"},
    {"op": "add", "path": "/spec/template/spec/containers/0/livenessProbe/tcpSocket",
     "value": {"port": "http"}}]' >/dev/null
fi
k scale deployment/intern-task-app --replicas=2 >/dev/null
k rollout status deployment/intern-task-app --timeout=60s >/dev/null
client_pod
read -r a _ <<<"$(jp pods -l app=intern-task-app --field-selector=status.phase=Running \
  '{.items[*].metadata.name}')"
d=deployment/intern-task-app rmax='' lmax=''
c='.spec.template.spec.containers[0]'
for kind in readinessProbe livenessProbe; do
  p=$(jp $d "{$c.$kind.periodSeconds} {$c.$kind.timeoutSeconds} {$c.$kind.failureThreshold} \
{$c.$kind.httpGet.path}{$c.$kind.tcpSocket.port}")
  read -r per to thr how <<<"$p"
  echo "$kind: $how period ${per}s timeout ${to}s threshold $thr:" \
    "expect a trip in ($((per * (thr - 1) + to)), $((per * thr + to))] s"
  if [ "$kind" = readinessProbe ]; then rmax=$((per * thr + to)); else lmax=$((per * thr + to)); fi
done
r0=$(jp "pod/$a" '{.status.containerStatuses[0].restartCount}')

k exec client -- sh -c "end=\$((\$(date +%s) + $hang + 20)); while [ \$(date +%s) -lt \$end ]; do
  if wget -qO- -T 2 http://intern-task-app/ >/dev/null 2>&1; then echo ok; else echo fail; fi
  sleep 0.5; done" >"$tmp/client" 2>&1 &

k exec "$a" -- python3 -c "import socket, time
s = socket.create_connection(('127.0.0.1', 8080)); print('open', flush=True); time.sleep($hang)" \
  >"$tmp/hang" 2>&1 &
until grep -q open "$tmp/hang" 2>/dev/null; do sleep 0.1; done
t0=$(now)
echo "t=0     idle connection open in pod $a"

t_nr='' t_rs='' t_back='' ep_min=9
end=$(python3 -c "print($t0 + $hang + 15)")
while python3 -c "import sys, time; sys.exit(0 if time.time() < $end else 1)"; do
  ready=$(jp "pod/$a" '{.status.conditions[?(@.type=="Ready")].status}')
  rc=$(jp "pod/$a" '{.status.containerStatuses[0].restartCount}')
  ep=$(jp endpointslices -l kubernetes.io/service-name=intern-task-app \
    '{range .items[*].endpoints[*]}{.conditions.ready}{" "}{end}' | tr ' ' '\n' \
    | grep -c true || true)
  [ "$ep" -lt "$ep_min" ] && ep_min=$ep
  if [ -z "$t_nr" ] && [ "$ready" = False ]; then
    t_nr=$(since "$t0"); echo "t=$t_nr  pod NotReady, ready endpoints $ep"
  fi
  if [ -z "$t_rs" ] && [ "$rc" -gt "$r0" ]; then
    t_rs=$(since "$t0"); echo "t=$t_rs  container restarted (restartCount $rc)"
  fi
  if [ -n "$t_nr" ] && [ -z "$t_back" ] && [ "$ready" = True ]; then
    t_back=$(since "$t0"); echo "t=$t_back  pod Ready again, ready endpoints $ep"
  fi
  [ -n "$t_back" ] && { [ "$want_restart" = 0 ] || [ -n "$t_rs" ]; } && break
  sleep 0.3
done
wait %1 2>/dev/null || true
echo "client via Service: $(grep -c '^ok' "$tmp/client" || true) ok," \
  "$(grep -c '^fail' "$tmp/client" || true) failed"
echo "lowest ready endpoint count: $ep_min of 2"
k get events --field-selector "involvedObject.name=$a,type=Warning" --no-headers \
  -o custom-columns=REASON:.reason,MESSAGE:.message | sort | uniq -c | cut -c1-160

fail() { echo "FAIL: $*"; exit 1; }
[ -n "$t_nr" ] || fail "pod never went NotReady during the hang"
! late "$t_nr" "$((rmax + 2))" || fail "NotReady at $t_nr s, readiness allows $rmax s"
if [ "$want_restart" = 1 ]; then
  [ -n "$t_rs" ] || fail "no liveness restart during the hang"
  ! late "$t_rs" "$((lmax + 5))" || fail "restart at $t_rs s, liveness allows $lmax s"
else
  [ -z "$t_rs" ] || fail "container restarted at $t_rs s; this hang should only cost readiness"
fi
[ -n "$t_back" ] || fail "pod did not come back Ready"
echo PASS
