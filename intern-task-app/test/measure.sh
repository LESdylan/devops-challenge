#!/usr/bin/env bash
# cgroup memory and CPU of the app pod, idle and under load. Options: LOAD_S, THREADS.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=test/lib.sh
. test/lib.sh
need_cluster
load_s=${LOAD_S:-20}
threads=${THREADS:-20}
client_pod
pod=$(k get pods -l app=intern-task-app -o jsonpath='{.items[0].metadata.name}')
cg() { k exec "$pod" -- cat "/sys/fs/cgroup/$1"; }
cpustat() { cg cpu.stat | awk -v key="$1" '$1 == key {print $2}'; }
mib() { awk -v b="$1" 'BEGIN {printf "%.1f", b / 1048576}'; }
clock() { python3 -c 'import time; print(time.time())'; }
millicores() { awk -v u="$1" -v a="$2" -v b="$3" 'BEGIN {printf "%.1f", u / (b - a) / 1000}'; }

echo "pod $pod, resources $(k get pod "$pod" -o jsonpath='{.spec.containers[0].resources}')"
sleep 10
u0=$(cpustat usage_usec) t0=$(clock)
sleep 10
u1=$(cpustat usage_usec) t1=$(clock)
echo "idle:       memory.current $(mib "$(cg memory.current)") MiB," \
  "cpu $(millicores $((u1 - u0)) "$t0" "$t1") m"

u0=$(cpustat usage_usec) th0=$(cpustat nr_throttled) t0=$(clock)
k exec client -- python3 -c "
import threading, time, urllib.request
end = time.time() + $load_s
ok = [0] * $threads
bad = [0] * $threads
def run(i):
    while time.time() < end:
        try:
            urllib.request.urlopen('http://intern-task-app/', timeout=2).read()
            ok[i] += 1
        except Exception:
            bad[i] += 1
ts = [threading.Thread(target=run, args=(i,)) for i in range($threads)]
[t.start() for t in ts]
[t.join() for t in ts]
print(f'load:       {sum(ok)} ok, {sum(bad)} failed, {sum(ok) / $load_s:.0f} req/s', end='')
print(' ($threads threads, $load_s s)')"
u1=$(cpustat usage_usec) th1=$(cpustat nr_throttled) t1=$(clock)
echo "under load: cpu $(millicores $((u1 - u0)) "$t0" "$t1") m average," \
  "$((th1 - th0)) throttled periods"
echo "peak:       memory.peak $(mib "$(cg memory.peak)") MiB since the container started"
restarts=$(k get pod "$pod" -o jsonpath='{.status.containerStatuses[0].restartCount}')
echo "restarts:   $restarts"
[ "$restarts" = 0 ]
