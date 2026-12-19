#!/usr/bin/env bash
# Boot the rendered user_data on the Ubuntu 24.04 cloud image and check what it claims.
# Options: CHECKS, SSH_OPEN, EGRESS. A holder container's egress rules stand in for the SG.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
mod=$repo/intern-task-terraform/terraform
NET=intern-task-boot SUBNET=172.31.250.0/24 VM_IP=172.31.250.20
ALLOWED=172.31.250.10 DENIED=172.31.250.11
IMG=intern-task-terraform-instance TB=intern-task-terraform-toolbox
NAME=intern-task-instance HOLD=intern-task-instance-net
ADMIN=deploy PORT=8080
CHECKS=${CHECKS:-user files unit firewall reboot}
EGRESS=${EGRESS:-80,443}
key="ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBo2NY6NWbvA7FpQmMd4v2pXfivep4y+0yrjLbTSrfqN test"
run=$(mktemp -d)
fails=0 checks=0 skips=0
ok() { checks=$((checks + 1)); echo "ok    $1"; }
bad() { checks=$((checks + 1)); fails=$((fails + 1)); echo "FAIL  $1"; }
skip() { skips=$((skips + 1)); echo "SKIP  $1"; }
check() { local name=$1; shift; if "$@"; then ok "$name"; else bad "$name"; fi; }
x() { docker exec "$NAME" "$@"; }
tb() { NET=none TB_MOUNT=$run "$here/tb.sh" "$@" </dev/null; }
want() { [ "$1" = "$2" ] || { echo "      got: $1" >&2; echo "     want: $2" >&2; return 1; }; }
scan() { # scan <source-ip> <port>: prints nmap's state for that port
  docker run --rm --network "$NET" --ip "$1" "$TB" \
    nmap -Pn -T4 --max-retries 1 -p "$2" "$VM_IP" | awk -v p="$2/tcp" '$1 == p {print $2}'
}
wait_for() { # wait_for <seconds> <cmd...>
  local end=$(($(date +%s) + $1)); shift
  until "$@" >/dev/null 2>&1; do [ "$(date +%s)" -lt "$end" ] || return 1; sleep 2; done
}
app_up() { x curl -fsS -o /dev/null "http://127.0.0.1:$PORT/healthz"; }
teardown() { docker rm -fv "$NAME" "$HOLD" >/dev/null 2>&1 || true; }

[ -d "$mod/.terraform" ] || { echo "run terraform init in $mod first (make init)" >&2; exit 2; }
vars=(-var "ssh_cidr=$ALLOWED/32" -var "ssh_public_key=$key")
[ -z "${SSH_OPEN:-}" ] || vars+=(-var host_firewall_allows_ssh=true)
echo 'base64encode(local.user_data)' | (cd "$mod" && NET=none "$here/tb.sh" terraform console "${vars[@]}") > "$run/console.txt"
mkdir "$run/seed"
grep -E '^"[A-Za-z0-9+/=]+"$' "$run/console.txt" | tr -d '"' | base64 -d > "$run/seed/user-data"
printf 'instance-id: i-boot-%s\nlocal-hostname: %s\n' "$(date +%s)" "$NAME" > "$run/seed/meta-data"
echo "user_data: $(wc -c < "$run/seed/user-data" | tr -d ' ') bytes"

teardown
trap teardown EXIT
docker network inspect "$NET" >/dev/null 2>&1 || docker network create --subnet "$SUBNET" "$NET" >/dev/null
docker run -d --name "$HOLD" --hostname "$NAME" --network "$NET" --ip "$VM_IP" --cap-add NET_ADMIN \
  --entrypoint sleep "$IMG" infinity >/dev/null
docker exec "$HOLD" sh -euc "
  iptables -t mangle -A POSTROUTING -o eth0 -m conntrack --ctstate NEW -p tcp -m multiport --dports $EGRESS -j ACCEPT
  iptables -t mangle -A POSTROUTING -o eth0 -m conntrack --ctstate NEW -p udp -m multiport --dports 53,123 -j ACCEPT
  iptables -t mangle -A POSTROUTING -o eth0 -m conntrack --ctstate NEW -p tcp --dport 53 -j ACCEPT
  iptables -t mangle -A POSTROUTING -o eth0 -m conntrack --ctstate NEW -j DROP"
echo "egress allowed: tcp $EGRESS,53, udp 53,123"
t0=$(date +%s)
docker run -d --name "$NAME" --network "container:$HOLD" --privileged --cgroupns=private \
  --tmpfs /run --tmpfs /run/lock -v "$run/seed:/var/lib/cloud/seed/nocloud:ro" "$IMG" >/dev/null
wait_for 60 x cloud-init status
x cloud-init status --wait >/dev/null 2>&1 || true
echo "cloud-init finished after $(($(date +%s) - t0)) s"
x cloud-init status --format json > "$run/status.json" || true
tb jq -c '{status, errors, recoverable_errors}' "$run/status.json"
check "cloud-init status is done with no errors" \
  tb jq -e '.status == "done" and (.errors | length) == 0' "$run/status.json"
check "user_data passes cloud-init schema" x sh -c 'cloud-init schema --system 2>&1 | grep -q "Valid schema user-data"'

for group in $CHECKS; do
  echo "== $group"
  case $group in
  user)
    check "$ADMIN exists and is not root" x sh -c "[ \"\$(id -u $ADMIN)\" -ge 1000 ]"
    check "$ADMIN has passwordless sudo" x runuser -u "$ADMIN" -- sudo -n true
    check "$ADMIN password is locked" want "$(x passwd -S "$ADMIN" | awk '{print $2}')" L
    check "$ADMIN authorized_keys is the key, byte for byte" \
      want "$(x cat "/home/$ADMIN/.ssh/authorized_keys")" "$key"
    check "default user ubuntu kept" x id -u ubuntu
    ;;
  files)
    check "docker engine answers" x docker version --format '{{.Server.Version}}'
    for f in Dockerfile app/app.py; do
      check "/opt/intern-task-app/$f matches the repo" want \
        "$(x sha256sum "/opt/intern-task-app/$f" | cut -d' ' -f1)" \
        "$(tb sha256sum "$repo/intern-task-app/$f" | cut -d' ' -f1)"
    done
    ;;
  unit)
    wait_for 600 app_up && echo "app answered $(($(date +%s) - t0)) s after start" || true
    check "unit enabled" want "$(x systemctl is-enabled intern-task-app.service 2>&1)" enabled
    check "unit active" want "$(x systemctl is-active intern-task-app.service 2>&1)" active
    check "GET /healthz is ok" want "$(x curl -fsS "http://127.0.0.1:$PORT/healthz")" ok
    check "GET / is the app's body" want "$(x curl -fsS "http://127.0.0.1:$PORT/")" "hello from intern-task"
    f='{{.Config.User}} {{.Config.Entrypoint}} {{.Config.Cmd}} {{json .Config.ExposedPorts}} {{.Config.WorkingDir}}'
    if docker image inspect intern-task-app:local >/dev/null 2>&1; then
      check "image config equals task 1's intern-task-app:local" \
        want "$(x docker image inspect -f "$f" intern-task-app:local)" "$(docker image inspect -f "$f" intern-task-app:local)"
    else
      skip "image config equals task 1's (no intern-task-app:local on this host to compare with)"
    fi
    check "image built with BuildKit, as in task 1" \
      x sh -c 'journalctl -b 0 -u intern-task-app.service --no-pager | grep -q "naming to docker.io/library/intern-task-app:local done"'
    check "image env sets PORT=$PORT" x sh -c "docker image inspect -f '{{json .Config.Env}}' intern-task-app:local | grep -q '\"PORT=$PORT\"'"
    check "container: host network, read-only, no caps, no-new-privileges, no docker restart" \
      want "$(x docker inspect -f '{{.HostConfig.NetworkMode}} {{.HostConfig.ReadonlyRootfs}} {{.HostConfig.CapDrop}} {{.HostConfig.SecurityOpt}} {{.HostConfig.RestartPolicy.Name}}' intern-task-app)" \
      "host true [ALL] [no-new-privileges] no"
    check "app runs as uid 10001" want "$(x docker exec intern-task-app id -u)" 10001
    before=$(x systemctl show -p NRestarts --value intern-task-app.service)
    x docker kill intern-task-app >/dev/null
    sleep 1
    wait_for 60 app_up || true
    after=$(x systemctl show -p NRestarts --value intern-task-app.service)
    check "systemd restarts a killed container (NRestarts $before -> $after)" test "$after" -gt "$before"
    ;;
  firewall)
    # 8080 needs a listener, or a pass through ufw reads as "closed" and fails for the wrong reason.
    wait_for 600 app_up || echo "app never answered; the 8080 checks below will say closed"
    check "ufw active, default deny incoming" x sh -c 'ufw status verbose | grep -q "^Default: deny (incoming)"'
    ssh_want=filtered; [ -z "${SSH_OPEN:-}" ] || ssh_want=open
    check "$PORT open from the ssh_cidr host" want "$(scan "$ALLOWED" "$PORT")" open
    check "$PORT open from another host" want "$(scan "$DENIED" "$PORT")" open
    check "22 $ssh_want from the ssh_cidr host" want "$(scan "$ALLOWED" 22)" "$ssh_want"
    check "22 filtered from another host" want "$(scan "$DENIED" 22)" filtered
    x sh -c 'nohup python3 -m http.server 9000 >/dev/null 2>&1 &'
    wait_for 10 x curl -fsS -o /dev/null http://127.0.0.1:9000/ || true
    check "control: a stray listener on 9000 is filtered" want "$(scan "$ALLOWED" 9000)" filtered
    x docker run -d --name bypass -p 9001:8080 intern-task-app:local >/dev/null || true
    wait_for 20 x curl -fsS -o /dev/null http://127.0.0.1:9001/healthz || true
    check "control: docker -p 9001 is open despite ufw (why the app uses --network host)" \
      want "$(scan "$ALLOWED" 9001)" open
    x docker rm -f bypass >/dev/null 2>&1 || true
    ;;
  reboot)
    t1=$(date +%s)
    docker restart "$NAME" >/dev/null
    wait_for 180 app_up && echo "app answered $(($(date +%s) - t1)) s after the reboot" || true
    check "after reboot: unit active" want "$(x systemctl is-active intern-task-app.service 2>&1)" active
    check "after reboot: GET /healthz is ok" want "$(x curl -fsS "http://127.0.0.1:$PORT/healthz" 2>&1)" ok
    check "after reboot: ufw active" x sh -c 'ufw status | grep -q "^Status: active"'
    check "after reboot: $PORT open, 22 filtered from another host" \
      want "$(scan "$DENIED" "$PORT") $(scan "$DENIED" 22)" "open filtered"
    ;;
  esac
done

x cat /var/log/cloud-init-output.log > "$run/cloud-init-output.log" 2>/dev/null || true
x journalctl -b 0 -u intern-task-app.service --no-pager -o short-monotonic > "$run/unit.log" 2>/dev/null || true
echo "logs: $run"
teardown
echo "checks run: $checks, failed: $fails, skipped: $skips"
[ "$fails" -eq 0 ]
