# Containerise the app, provision the instance that runs it, repair the Terraform CI

Both tasks in one branch, because the Terraform module builds the first task's
Dockerfile. The diff only touches `intern-task-app/`, `intern-task-terraform/`
and the one workflow file.

## Check it yourself

```bash
cd intern-task-app
docker build -t intern-task-app:local .
kind create cluster --name intern-task
kind load docker-image intern-task-app:local --name intern-task
kubectl apply -f k8s/ && kubectl rollout status deployment/intern-task-app --timeout=60s
kubectl port-forward svc/intern-task-app 8080:80 &
curl -sf localhost:8080/healthz   # ok
curl -sf localhost:8080/          # hello from intern-task

cd ../intern-task-terraform/terraform
export AWS_ACCESS_KEY_ID=fake AWS_SECRET_ACCESS_KEY=fake AWS_DEFAULT_REGION=us-east-1
terraform fmt -check -recursive && terraform init && terraform validate
terraform plan -var ssh_cidr=203.0.113.7/32   # 12 to add
sh tests/replacement.sh                       # what a change does to an existing instance
```

## Task 1: the app

- **Base image:** `python:3.14-alpine`, pinned by digest. The app is one file
  on the standard library, so nothing has to compile against musl, and the
  image is less than half of one built on `python:3.14-slim` (18 MB against
  43 MB on a GitHub runner).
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
and limits, read-only root, no capabilities. **No multi-stage build**: nothing
is compiled, so there is no build stage to discard.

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

`lifecycle { ignore_changes = [user_data] }`, with `replace_triggered_by` on a
`bootstrap_revision` variable.

cloud-init runs `user_data` once, at first boot. So when it changes, a
provider can only replace the instance (the one way the new script runs, at
the price of the machine) or update it in place (which stops and starts it for
a script that will never run again). `user_data_replace_on_change` picks
between those two, and neither suits a change that was not aimed at the
instance, such as an edit to the app source the module embeds.
`ignore_changes` states what is true: a later `user_data` cannot reach this
machine, so it is not a difference to act on. Rolling out a new bootstrap then
becomes a decision: change `bootstrap_revision` and the instance is replaced.

A plan from scratch cannot show any of this, so the module ships
`tests/replacement.sh`. It plans against the state an apply would have left,
with the real provider:

```
ok    nothing changed                       the instance is not in the plan
ok    an unrelated resource added           the instance is not in the plan
ok    app source edited, so new user_data   the instance is not in the plan
ok    bootstrap_revision changed            the instance will be replaced due to changes in replace_triggered_by
```

One measurement differs from the README. With the provider locked here
(6.75.0), a changed `user_data` is by default updated in place, not replaced;
replacement needs `user_data_replace_on_change = true`. I pinned the
provider's major version because this behaviour belongs to it.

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

<details>
<summary>Where the evidence lives</summary>

The tests behind each claim are on the `solution` branch of my fork, outside
this PR: a black-box suite written before the solution, a mutation run that
breaks the solution 76 ways to check the tests notice, and the VM boot above.
`docs/TRACEABILITY.md` there maps every sentence of both READMEs to the test
that verifies it.

</details>
