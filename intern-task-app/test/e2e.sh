#!/usr/bin/env bash
# End to end on a throwaway kind cluster. Options: KEEP, REUSE, MUTATE=port|targetport, LOCAL_PORT.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=test/lib.sh
. test/lib.sh
image=${IMAGE:-intern-task-app:local}
fails=0
pass() { echo "ok    $*"; }
fail() { echo "FAIL  $*"; fails=$((fails + 1)); }
die() { echo "$*" >&2; exit 1; }

docker image inspect "$image" >/dev/null 2>&1 || die "no image $image; run make image"

created=0 pf=''
tmp=$(mktemp -d)
cleanup() {
  [ -z "$pf" ] || kill "$pf" 2>/dev/null || true
  rm -rf "$tmp"
  if [ "$created" = 1 ] && [ "${KEEP:-0}" != 1 ]; then
    kind delete cluster --name "$cluster" >/dev/null 2>&1 || true
  fi
}
trap cleanup EXIT

if grep -qx "$cluster" <<<"$(kind get clusters 2>/dev/null)"; then
  [ "${REUSE:-0}" = 1 ] || die "cluster $cluster exists: make clean deletes it, REUSE=1 uses it"
else
  kind create cluster --name "$cluster" --wait 60s
  created=1
fi
node=$(k get nodes -o jsonpath='{.items[0].status.nodeInfo.kubeletVersion}')
echo "kind $(kind version | cut -d' ' -f2), node $node"
kind load docker-image "$image" --name "$cluster"

src=k8s/
case ${MUTATE:-} in
  '') ;;
  port)
    k patch --local -f k8s/deployment.yaml --type=json -o yaml -p \
      '[{"op": "add", "path": "/spec/template/spec/containers/0/env",
         "value": [{"name": "PORT", "value": "9999"}]}]' >"$tmp/deployment.yaml"
    cp k8s/service.yaml "$tmp/" ;;
  targetport)
    k patch --local -f k8s/service.yaml --type=json -o yaml -p \
      '[{"op": "replace", "path": "/spec/ports/0/targetPort", "value": "nope"}]' \
      >"$tmp/service.yaml"
    cp k8s/deployment.yaml "$tmp/" ;;
  *) echo "unknown MUTATE=$MUTATE" >&2; exit 2 ;;
esac
[ -z "${MUTATE:-}" ] || { src=$tmp/; echo "MUTATE=$MUTATE: applying a broken copy of k8s/"; }
k apply -f "$src"
if [ "$created" = 0 ]; then
  k delete events --all >/dev/null
  k rollout restart deployment/intern-task-app
fi

if k rollout status deployment/intern-task-app --timeout=60s; then
  pass "rollout finished"
else
  fail "rollout did not finish in 60 s"
  k get events --field-selector type=Warning --no-headers \
    -o custom-columns=REASON:.reason,MESSAGE:.message | sort | uniq -c | cut -c1-160
  exit 1
fi

client_pod
for check in "/healthz|ok" "/|hello from intern-task"; do
  path=${check%%|*} want=${check#*|}
  got=$(k exec client -- wget -qO- -T 3 "http://intern-task-app$path" 2>&1) || true
  if [ "$got" = "$want" ]; then pass "in-cluster http://intern-task-app$path -> $got"
  else fail "in-cluster http://intern-task-app$path: want '$want', got '$got'"; fi
done

lp=${LOCAL_PORT:-8080}
k port-forward svc/intern-task-app "$lp:80" >"$tmp/pf.log" 2>&1 &
pf=$!
for _ in $(seq 50); do
  curl -fs -o /dev/null "localhost:$lp/healthz" 2>/dev/null && break
  sleep 0.1
done
for check in "/healthz|ok" "/|hello from intern-task"; do
  path=${check%%|*} want=${check#*|}
  got=$(curl -fsS "localhost:$lp$path" 2>&1) || true
  if [ "$got" = "$want" ]; then pass "port-forward localhost:$lp$path -> $got"
  else fail "port-forward localhost:$lp$path: want '$want', got '$got' $(head -c 200 "$tmp/pf.log")"
  fi
done
kill "$pf" 2>/dev/null || true
pf=''

sleep "${SOAK:-20}"
restarts=$(k get pods -l app=intern-task-app \
  -o jsonpath='{range .items[*]}{.status.containerStatuses[0].restartCount}{" "}{end}')
total=0
for r in $restarts; do total=$((total + r)); done
if [ "$total" = 0 ]; then pass "restartCount 0"; else fail "restartCount: $restarts"; fi

warn=$(k get events --field-selector type=Warning --no-headers \
  -o custom-columns=OBJECT:.involvedObject.name,REASON:.reason,MESSAGE:.message)
if [ -z "$warn" ]; then pass "no Warning events in the namespace"
else fail "Warning events:"; echo "$warn" | cut -c1-160; fi

psa=$(k label --dry-run=server --overwrite ns default \
  pod-security.kubernetes.io/enforce=restricted 2>&1)
if grep -q '^Warning' <<<"$psa"; then fail "restricted Pod Security level:"; echo "$psa"
else pass "restricted Pod Security level: no warnings"; fi

if out=$(k apply --dry-run=server --validate=strict -f k8s/ 2>&1); then
  pass "strict server-side dry-run: $(echo "$out" | tr '\n' ';')"
else fail "strict server-side dry-run: $out"; fi

if [ "$fails" = 0 ]; then echo PASS; else echo "FAIL: $fails checks"; exit 1; fi
