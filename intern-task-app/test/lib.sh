# shellcheck shell=bash
# Sourced by the cluster scripts. The client pod reuses the app image, already on the node.
cluster=${CLUSTER:-intern-task-e2e}
k() { kubectl --context "kind-$cluster" "$@"; }

client_pod() {
  k get pod client >/dev/null 2>&1 || k run client --image="${IMAGE:-intern-task-app:local}" \
    --restart=Never --overrides='{"apiVersion": "v1", "spec": {
      "automountServiceAccountToken": false,
      "securityContext": {"runAsNonRoot": true, "runAsUser": 10001, "runAsGroup": 10001,
                          "seccompProfile": {"type": "RuntimeDefault"}},
      "containers": [{"name": "client", "image": "'"${IMAGE:-intern-task-app:local}"'",
                      "imagePullPolicy": "Never", "command": ["sleep", "3600"],
                      "securityContext": {"allowPrivilegeEscalation": false,
                                          "readOnlyRootFilesystem": true,
                                          "capabilities": {"drop": ["ALL"]}}}]}}' >/dev/null
  k wait --for=condition=Ready pod/client --timeout=60s >/dev/null
}

need_cluster() {
  k get deployment/intern-task-app >/dev/null 2>&1 \
    || { echo "no intern-task-app on kind-$cluster; run make e2e KEEP=1 first" >&2; exit 1; }
}
