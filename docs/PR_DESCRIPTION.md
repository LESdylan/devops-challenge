# Containerise the app, provision the instance that runs it, repair the Terraform CI

Both tasks in one branch, because the Terraform module builds the first task's
Dockerfile. The diff only touches `intern-task-app/`, `intern-task-terraform/`
and the one workflow file.

## What I ran

```bash
cd intern-task-app
docker build -t intern-task-app:local .
kind create cluster --name intern-task
kind load docker-image intern-task-app:local --name intern-task
kubectl apply -f k8s/ && kubectl rollout status deployment/intern-task-app --timeout=60s
#   deployment "intern-task-app" successfully rolled out      (about 6 s)
kubectl port-forward svc/intern-task-app 8080:80 &
curl -sf localhost:8080/healthz   # ok
curl -sf localhost:8080/          # hello from intern-task

cd ../intern-task-terraform/terraform
export AWS_ACCESS_KEY_ID=fake AWS_SECRET_ACCESS_KEY=fake AWS_DEFAULT_REGION=us-east-1
terraform fmt -check -recursive && terraform init && terraform validate
terraform plan -var ssh_cidr=203.0.113.7/32   # Plan: 12 to add
sh tests/replacement.sh                       # re-plans against an applied state, output below
```

## Task 1: the app

- **Base image:** `python:3.14-alpine`, pinned by digest. The app is one file
  on the standard library, so nothing has to compile against musl. The image
  is 18 MB, against 43 MB for the same app on `python:3.14-slim`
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
  check: the pod left the Service and was restarted 34 s after it froze.
- **Port 8080**, set in the Dockerfile. The Deployment sets `PORT` next to its
  `containerPort`; probes and Service use the port by name.

Nice-to-haves: non-root (numeric UID, so `runAsNonRoot` can verify it), requests
and limits, read-only root, no capabilities. The image also carries bytecode
for what the app imports: the base ships none, and a read-only container
cannot write any, so each start compiled 60 modules again (80 ms).
**No multi-stage build**: nothing is compiled, so there is no build stage to
discard.

## Task 2a: what was wrong with the pipeline

Two structural faults. Neither turned the check red.

1. **It validated nothing.** With no working directory, `terraform validate`
   ran at the repository root, which has no `.tf` file, and reported success.
   I confirmed it: the original workflow still passes with a broken `.tf` in
   the module.
2. **It never ran `terraform init`.** Pointed at the module, `validate` fails
   for lack of the provider schema. Added with `-backend=false`.

They have to be fixed together: the first alone makes every module fail, the
second alone changes nothing.

Beyond those, by judgement rather than repair: the path filter now includes
the workflow file and the app files the module embeds; the token is read-only;
actions are pinned to a commit. It still runs only `fmt` and `validate`.

## Task 2b: the Terraform module

- **It runs the real app.** cloud-init embeds `intern-task-app/Dockerfile` and
  `app/app.py` byte for byte, builds them with the README's command, and runs
  the image from an enabled systemd unit. The bootstrap ends by asking the app
  on localhost, so cloud-init reports an error if the container is not serving.
- **The port is read from the Dockerfile**, not typed again. Security group,
  host firewall, container and output all follow that one value.
- **The subnet is public** because of four things, all present: a gateway, a
  default route to it, the route table association, and a public address. The
  instance depends on the route and association, since cloud-init needs the
  internet on its only run.
- **Security group:** tcp/22 from `ssh_cidr` (no default, validated, `/0`
  refused) and the app port from anywhere. Outbound is open: the bootstrap
  needs package mirrors and a registry, and I did not want to guess a port
  list I cannot test without AWS.
- **Host firewall:** `ufw`, default deny, the app port allowed. The container
  uses the host network, because a port published through Docker's bridge is
  NATed before `ufw` and would skip its rules.

One place where the brief pulls two ways: SSH is in the security group, but
the host firewall is to leave only the app port reachable. I followed the
second literally, so SSH is closed on the host by default.
`host_firewall_allows_ssh = true` opens it there too, to `ssh_cidr` only.

### `user_data` and replacement

The general mechanism: `lifecycle { ignore_changes = [user_data] }`, with
`replace_triggered_by` on a `terraform_data` that lists what must reach the
machine.

cloud-init runs `user_data` once, at first boot, so a later `user_data`
cannot reach a running instance. Replacing it on every difference destroys
the machine for an edit to a comment; updating it in place stops and starts
it for a script that will not run again. So differences are ignored, and the
instance is replaced only for what the rest of the plan depends on:

- the port and the SSH settings, because the security group follows them,
  and a group on the new port in front of a host on the old one would be
  wrong while the plan says nothing changed;
- `bootstrap_revision`, the deliberate way to roll out a new version of the
  app, whose source the module embeds.

A plan from scratch cannot show any of this, so the module ships
`tests/replacement.sh`. It plans against the state an apply would have left,
with the real provider:

```
ok    nothing changed                       the instance is not in the plan
ok    an unrelated resource added           the instance is not in the plan
ok    app source edited, so new user_data   the instance is not in the plan
ok    the app's port changed                the instance will be replaced due to changes in replace_triggered_by
ok    SSH opened in the host firewall       the instance will be replaced due to changes in replace_triggered_by
ok    bootstrap_revision changed            the instance will be replaced due to changes in replace_triggered_by
```

A note on the provider: with the version locked here (6.75.0), a changed
`user_data` is updated in place by default, and replacement needs
`user_data_replace_on_change = true`. The mechanism above gives the same
result either way; I pinned the provider's major version because the default
belongs to it.

## What I could not test

- Nothing was applied to AWS. The closest I got: the rendered `user_data`
  booted in an Ubuntu 24.04 VM, checked from outside (details below). The
  security group, the AMI and the metadata service are untested.
- The default AMI id is a plausible us-east-1 one, as the brief allows; check
  it before a real apply.
- The image is built on the instance, so the first boot depends on a registry
  being reachable. The build is retried, but a real deployment would pull.

<details>
<summary>The VM boot</summary>

The exact bytes EC2 would deliver, on a NoCloud seed under QEMU, observed over
the network:

- cloud-init finishes `done` with no error, in under a minute;
- the app answers `hello from intern-task` from outside the VM;
- a second listener started inside the VM on another port is not reachable
  from outside, and neither is SSH;
- after a reboot the app answers again with nobody logged in;
- the created user can run `sudo -n true`;
- with `host_firewall_allows_ssh = true`, SSH answers and the other port stays
  closed.

</details>

<details>
<summary>Why not <code>terraform test</code> with a mock provider</summary>

It cannot see a replacement. With `user_data_replace_on_change = true`, which
the real provider plans as "must be replaced", a mock plans "updated in-place"
and an assertion that the instance id is unchanged passes. `replacement.sh`
fails both ways the protection can be removed: without `ignore_changes` the
third line reads "will be updated in-place", and with replacement forced it
reads "must be replaced".

</details>

The tests behind these claims, the VM boot included, are on the `solution`
branch of my fork, outside this PR.
