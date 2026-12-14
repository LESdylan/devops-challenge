# intern-task-app: Dockerfile and Kubernetes manifests

## What I ran

```bash
cd intern-task-app
docker build -t intern-task-app:local .
kind create cluster --name intern-task
kind load docker-image intern-task-app:local --name intern-task
kubectl apply -f k8s/
kubectl rollout status deployment/intern-task-app --timeout=60s
#   deployment "intern-task-app" successfully rolled out
kubectl port-forward svc/intern-task-app 8080:80 &
curl -sf localhost:8080/healthz   # ok
curl -sf localhost:8080/          # hello from intern-task

docker run --rm -p 8080:8080 -e PORT=8080 intern-task-app:local   # the README's direct run: same two answers
```

## Choices

- **Base image:** `python:3.14-alpine`, pinned by digest. The app is one file
  on the standard library, so nothing has to compile against musl. The image
  is 19 MB, against 43 MB for the same app on `python:3.14-slim`
  (`docker image inspect` on a GitHub runner).
- **PID 1 is `tini`.** Python as PID 1 ignores SIGTERM and never reaps
  orphans. I measured both: `docker stop` took 10 s and ended in a kill, a pod
  took its whole grace period to go, and 5 of 5 orphaned processes stayed as
  zombies. With `tini`: 0.1 s, 1.3 s, none.
- **`imagePullPolicy: Never`.** The image exists only on the nodes. `Never`
  fails at once with a clear reason if it was not loaded; `IfNotPresent` would
  ask Docker Hub and end in `ImagePullBackOff`.
- **Probes** both hit `/healthz`. The server handles one request at a time, so
  a stuck handler stops it answering. I froze the process in a kind node to
  check that they catch it: the pod left the Service and was restarted 34 s
  after it froze. Readiness is the quicker of the two, so traffic moves away
  before the restart.
- **Port 8080**, set in the Dockerfile rather than the app's default 5000,
  because the README already runs the image on 8080. The Deployment sets
  `PORT` next to its `containerPort`; probes and Service use the port by name.

Nice-to-haves: non-root (a numeric UID, so `runAsNonRoot` can verify it),
requests and limits, read-only root, no capabilities. The image also carries
bytecode for what the app imports: the base ships none, and a read-only
container cannot write any, so each start compiled 60 modules again (80 ms).
**No multi-stage build**: nothing is compiled, so there is no build stage to
discard.

The tests behind these measurements are on the `solution` branch of my fork,
outside this PR.
