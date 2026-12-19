# Verify intern-task-app

Run from `intern-task-app/`. The host needs docker, curl, kind, kubectl and python3. Everything
else comes from the pinned toolbox image (`toolbox.Dockerfile`), which is built on first use.

| Target | Time here | What it checks |
| --- | --- | --- |
| `make lint` | 3 s | hadolint, shellcheck, kubeconform `-strict` against 1.37.0 schemas, kube-linter with every built-in check (`kube-linter.yaml`), trivy config, and `policy/contract.rego`: the Dockerfile's PORT and USER match containerPort, both probes, targetPort and runAsUser/runAsGroup |
| `make image` | 15 s | builds `intern-task-app:local`, then `structure.yaml` (user, entrypoint, env, file modes, no pip), exact bodies, `docker stop` under 2 s, and no HIGH or CRITICAL CVE outside `trivyignore.yaml` |
| `make e2e` | 50 s | fresh kind cluster `intern-task-e2e`: rollout, exact bodies in-cluster and through the README's port-forward, 0 restarts, 0 Warning events, the restricted Pod Security level, strict server-side dry-run. Deleted afterwards unless `KEEP=1` |
| `make drill` | 2.5 min | on the kept cluster: a 15 s stall costs readiness only, a 60 s hang gets a liveness restart, and an image the node lacks fails at once under `Never` |
| `make measure` | 40 s | cgroup memory and CPU of the app pod, idle and under load |
| `make verify` | 3.3 min | lint, image, e2e and drill in that order, stopping at the first red |

Times are from one arm64 laptop on Docker Desktop.

Each check was also run against a broken copy and went red:

- `make e2e MUTATE=port` adds env PORT=9999. Both probes fail and the rollout times out.
- `make e2e MUTATE=targetport` breaks the Service. The pods stay healthy, with no events, and
  only the body checks catch it.
- `PROBES=tcpsocket HANG=40 test/drill.sh`: the hung pod never leaves the Service.
- `TAG=intern-task-app:local test/pull-policy.sh`: an image the node has runs, so the check fails.

The e2e never touches the README's `intern-task` cluster. It refuses an existing
`intern-task-e2e` unless `REUSE=1`.

`make` (`all`) only builds `intern-task-app:local`. `make clean` deletes the `intern-task-e2e`
cluster. `make fclean` also removes the image, the toolbox image and the `intern-task-app-cache`
volume (trivy's DB). `make re` runs fclean, then all.
