#!/usr/bin/env bash
# What each pull policy does when the node lacks the image. Option: TAG.
set -euo pipefail
cd "$(dirname "$0")/.."
# shellcheck source=test/lib.sh
. test/lib.sh
need_cluster
tag=${TAG:-intern-task-app:not-loaded}
fails=0
reason_of() { k get pod "$1" -o jsonpath='{.status.containerStatuses[0].state.waiting.reason}'; }

for policy in Never IfNotPresent; do
  pod=pull-$(echo "$policy" | tr '[:upper:]' '[:lower:]')
  k delete pod "$pod" --ignore-not-found --wait >/dev/null
  k run "$pod" --image="$tag" --image-pull-policy="$policy" --restart=Never >/dev/null
  t0=$(date +%s) reason=''
  while [ $(($(date +%s) - t0)) -lt 20 ]; do
    reason=$(reason_of "$pod" 2>/dev/null || true)
    case $reason in ErrImageNeverPull | ErrImagePull | ImagePullBackOff) break ;; esac
    sleep 0.5
  done
  took=$(($(date +%s) - t0))
  echo "$policy: first reason '$reason' after $took s"
  sleep 12
  echo "  reason 12 s later: '$(reason_of "$pod")'"
  k get events --field-selector "involvedObject.name=$pod,type=Warning" --no-headers \
    -o custom-columns=REASON:.reason,MESSAGE:.message | sort -u | sed 's/^/  /' | cut -c1-200
  k delete pod "$pod" --wait=false >/dev/null
  case $policy:$reason in
    Never:ErrImageNeverPull) [ "$took" -le 5 ] || { echo "FAIL: Never took $took s"; fails=1; } ;;
    IfNotPresent:ErrImagePull | IfNotPresent:ImagePullBackOff) ;;
    *) echo "FAIL: $policy ended at '$reason'"; fails=1 ;;
  esac
done
[ "$fails" = 0 ] && echo PASS
