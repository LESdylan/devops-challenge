#!/usr/bin/env bash
# Run the image as the README does, check exact bodies, then time a stop.
set -euo pipefail
image=${1:-intern-task-app:local}
name=intern-task-app-check-$$
port=$(docker image inspect -f '{{range .Config.Env}}{{println .}}{{end}}' "$image" \
  | sed -n 's/^PORT=//p')
fail() { echo "FAIL: $*"; exit 1; }
[ -n "$port" ] || fail "$image sets no PORT"

docker run -d --name "$name" -p "127.0.0.1::$port" "$image" >/dev/null
trap 'docker rm -f "$name" >/dev/null 2>&1 || true' EXIT
hostport=$(docker port "$name" "$port/tcp" | head -n 1 | cut -d: -f2)

for _ in $(seq 100); do
  curl -fs -o /dev/null "http://127.0.0.1:$hostport/healthz" && break
  sleep 0.1
done
healthz=$(curl -fsS "http://127.0.0.1:$hostport/healthz")
root=$(curl -fsS "http://127.0.0.1:$hostport/")
echo "GET /healthz -> $healthz"
echo "GET /        -> $root"
[ "$healthz" = ok ] || fail "/healthz body, want 'ok'"
[ "$root" = 'hello from intern-task' ] || fail "/ body, want 'hello from intern-task'"

refused() {
  local want=$1 out
  shift
  if out=$(docker exec "$name" "$@" 2>&1); then fail "$* should fail as the app user"; fi
  case $out in *"$want"*) echo "refused: $*" ;; *) fail "$*: $out" ;; esac
}
refused "No module named 'pip'" python3 -c 'import pip'
refused "No module named ensurepip" python3 -m ensurepip --version
refused "Permission denied" touch /app/x

# -t 10 is explicit: the Docker 29.9 CLI with no -t killed after about 3 s, which hid the 10 s hang.
TIMEFORMAT=%R
took=$({ time docker stop -t 10 "$name" >/dev/null; } 2>&1)
code=$(docker inspect -f '{{.State.ExitCode}}' "$name")
echo "docker stop: ${took} s, exit ${code}"
awk -v t="$took" 'BEGIN { exit !(t < 2) }' || fail "stop took $took s; SIGTERM never got to the app"
docker image inspect -f 'image {{.Architecture}}, {{.Size}} bytes' "$image"
echo PASS
