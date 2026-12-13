# Containerise the app, provision an instance that runs it, repair the Terraform CI

Both tasks in one branch, because the second builds on the first's Dockerfile.
The pipeline problems and the Terraform work are separate sections below.

## Task 1: `intern-task-app`

### Choices

**Base image: `python:3.14-alpine`, pinned by digest.** The app is one file
using only the standard library, so there is nothing to compile against musl
and Alpine's usual drawback does not apply. The image is 77 MB on disk against
250 MB for `python:3.14-slim`; it pulls, loads into kind and builds on a small
instance that much faster. The cost I measured is about 20 ms on the first
response (0.20 s from `docker run` against 0.18 s for a Debian-based image),
once per container.

**PID 1 is `tini`, not Python.** I measured the image both ways:

| | Python as PID 1 | tini as PID 1 |
|---|---|---|
| `docker stop` | 10.2 s, then killed (exit 137) | 0.1 s (exit 143) |
| `kubectl delete pod` | the whole grace period: 10.7 s here, 31 s with the default | 1.5 s |
| Orphaned processes left as zombies | 5 of 5 | 0 |

The kernel does not apply a signal's default action to PID 1, so an app with
no SIGTERM handler ignores it there, and PID 1 is also the process that must
reap orphans. The app does neither. Every rollout would wait out the grace
period for each pod, and every `kubectl exec` that leaves a child behind would
leak a process table entry.

**No multi-stage build.** Nothing is compiled, so there is no build stage to
throw away. `tini` is installed with `apk` in the final image (30 kB), which
also keeps it visible to image scanners; a binary copied from another stage
would not be.

**Non-root, numeric `USER 10001:10001`.** Numeric so that `runAsNonRoot` can
verify it without resolving a name.

**Port 8080, set once in the Dockerfile.** Not the app's default 5000: macOS
keeps that port busy and the README already runs the image on 8080. The
Deployment sets `PORT` and `containerPort` side by side and everything else
refers to the port by name (`http`), so the number is written once per file.

**`imagePullPolicy: Never`.** The image only exists on the nodes. `Never`
makes a missing image fail immediately with `ErrImageNeverPull`;
`IfNotPresent` would ask Docker Hub for `intern-task-app:local` and end in
`ImagePullBackOff`, which hides the real mistake (forgetting `kind load`).

**Probes.** Both hit `/healthz`. The server handles one request at a time, so
a stuck handler stops `/healthz` from answering, and that is the failure the
probes detect. I checked it rather than assumed it: with the process frozen
(`SIGSTOP`) in a kind node, the pod left the Service endpoints and was
restarted 34 s after it froze. Readiness is set to react first (2 failures, 5 s apart)
so traffic moves away before liveness (3 failures, 10 s apart) restarts the
container.

**Also:** read-only root filesystem, all capabilities dropped, no privilege
escalation, `RuntimeDefault` seccomp, no service account token, requests and
limits. The app writes nothing and needs none of it.

### What I ran

```bash
cd intern-task-app
docker build -t intern-task-app:local .
kind create cluster --name intern-task
kind load docker-image intern-task-app:local --name intern-task
kubectl apply -f k8s/
kubectl rollout status deployment/intern-task-app --timeout=60s   # successfully rolled out
kubectl port-forward svc/intern-task-app 8080:80 &
curl -sf localhost:8080/healthz    # ok
curl -sf localhost:8080/           # hello from intern-task

docker run --rm -p 8080:8080 -e PORT=8080 intern-task-app:local   # the README's direct run
```

## Task 2a: what was wrong with the pipeline

Two structural faults. Neither turns the check red, which is why a green run
proved nothing.

1. **It validated nothing.** No working directory: `terraform validate` ran at
   the repository root, where there is no `.tf` file, and reported "Success"
   on an empty configuration. I confirmed it: with a deliberately invalid
   `.tf` in the module, the original workflow still passes. (`fmt -check
   -recursive` did reach the module, but only by recursing from the root.)
2. **It never ran `terraform init`.** Once pointed at the module, `validate`
   fails with "Missing required provider" because it needs the provider
   schema. Added with `-backend=false -lockfile=readonly`: no backend, no
   credentials, and the committed lock file is the one that is used.

Fixing the first without the second makes the pipeline fail on any module;
fixing the second without the first changes nothing. They have to go together.

Things I changed beyond those, which are judgement rather than repair:

- The path filter now lists the workflow file itself, and
  `intern-task-app/Dockerfile` and `app/`, which the module embeds. A change
  to either is a change to what this pipeline checks.
- A read-only token (`contents: read`), actions pinned to a commit instead of
  a movable tag, superseded runs cancelled, a job timeout.

It still only runs `fmt` and `validate`. `plan` was removed upstream because
no shared workflow can supply every candidate's variables, and I left it out.

## Task 2b: the Terraform module

**The instance runs the real app.** `user_data` is cloud-config. It embeds
`intern-task-app/Dockerfile` and `app/app.py` byte for byte (read with
`file()`, so there is no copy to drift), builds them with the same command as
the app's README, and runs the result from a systemd unit that is enabled,
restarts on failure and depends on Docker. No provisioner block.

**The port is read, not retyped.** `local.app_port` is parsed from the
Dockerfile's `ENV PORT=`. The security group rule, the host firewall rule, the
container's `PORT` and the `app_port` output all come from that one value, so
they cannot disagree with the image. If the Dockerfile stops declaring a port,
the plan fails instead of guessing.

**The subnet is public for four reasons, all present:** an internet gateway on
the VPC, a `0.0.0.0/0` route to it, that route table associated with the
subnet, and a public address on the instance. The instance `depends_on` the
route and the association, because cloud-init needs the internet on its first
and only run.

**Security group:** tcp/22 from `var.ssh_cidr` and the app port from anywhere,
nothing else inbound. `ssh_cidr` has no default, must be a valid IPv4 CIDR,
and a `/0` is refused at plan time.

**Host firewall:** `ufw`, default deny inbound, the app port allowed. The
container uses the host network. With Docker's default bridge, a published
port is NATed before `ufw`'s rules are evaluated and bypasses them, so a
"deny by default" would not actually deny.

One point where the brief pulls two ways: it asks for SSH in the security
group, and for the host firewall to leave *only* the app port reachable. I
followed the second literally, so by default SSH is allowed by AWS and blocked
by the host. `host_firewall_allows_ssh = true` opens it in `ufw` too, from
`ssh_cidr` only.

### `user_data` and replacement

Mechanism: `lifecycle { ignore_changes = [user_data] }`, the general Terraform
one, together with `replace_triggered_by` on a `bootstrap_revision` variable.

Why the problem exists: cloud-init runs `user_data` once per instance, at
first boot, and EC2 only lets it be modified on a stopped instance. So when
`user_data` differs from what is in state, a provider has two options and both
are poor. It can replace the instance, which is the only way the new script
actually runs but destroys a machine for what may be a comment. Or it can
update in place, which keeps the machine but stops and starts it for a script
that will never run again, leaving state and reality quietly different.
`user_data_replace_on_change` chooses between those two.

Neither is what I want for a change that was not meant for the instance, such
as an edit to the app's source that the module embeds. `ignore_changes` says
what is true: a later `user_data` can never reach this machine, so it is not a
difference to act on. The instance stays out of the plan entirely.

That alone would make a new bootstrap impossible to roll out, so there is a
second half: changing `bootstrap_revision` replaces the instance, and the new
one boots with the current `user_data`. Replacement becomes a decision someone
makes, not a side effect.

One thing I measured that differs from the README: it says the provider's
default is to replace. With the AWS provider locked here (6.75.0), planning a
changed `user_data` against an existing instance gives an **in-place update**
by default, and replacement only with `user_data_replace_on_change = true`.
Setting that argument to `false` is therefore a no-op on this version. I
pinned the provider's major version for this reason: the behaviour of this
attribute is the provider's, and it has changed before.

How I checked it without an AWS account: a from-scratch plan cannot show what
happens to an *existing* instance. The module ships the state an apply would
have left (`tests/fixtures/applied.tfstate.json`) and a script that plans
against it with the real provider:

```
$ sh tests/replacement.sh
ok    nothing changed                       the instance is not in the plan
ok    an unrelated resource added           the instance is not in the plan
ok    app source edited, so new user_data   the instance is not in the plan
ok    bootstrap_revision changed            the instance will be replaced due to changes in replace_triggered_by
```

I did not use `terraform test` with a mock provider for this, because it
cannot see the thing being tested. I tried: with
`user_data_replace_on_change = true`, which the real provider plans as "must
be replaced", a mock plans "updated in-place" and an assertion that the
instance id is unchanged passes. The script above fails in both directions
when the protection is removed: without `ignore_changes` the third line
becomes "will be updated in-place", and with replacement forced it becomes
"must be replaced".

### Does the bootstrap do what it claims

I did not want to rely on the script looking right. The rendered `user_data`
is booted in an Ubuntu 24.04 VM (QEMU on a GitHub runner, NoCloud seed, the
same bytes EC2 would deliver) and observed from outside:

- cloud-init finishes with status `done` and no error;
- the app answers `hello from intern-task` on its port from outside the VM;
- a second listener started inside the VM on another port is **not** reachable
  from outside, and neither is SSH;
- after a reboot the app answers again with nobody logged in;
- the created user can run `sudo -n true`.

### What I ran

```bash
cd intern-task-terraform/terraform
export AWS_ACCESS_KEY_ID=fake AWS_SECRET_ACCESS_KEY=fake AWS_DEFAULT_REGION=us-east-1
terraform fmt -check -recursive
terraform init
terraform validate
terraform plan -var ssh_cidr=203.0.113.7/32       # 12 to add
terraform plan -var ssh_cidr=0.0.0.0/0            # refused
sh tests/replacement.sh                           # 4 ok
```

## Limits

- Nothing was applied to AWS, as the brief intends. The VM boot is the closest
  I could get: same image family and same `user_data`, but QEMU, not EC2. The
  metadata service, the real AMI and the security group itself are untested.
- The default AMI id is the us-east-1 Ubuntu 24.04 image. In another region it
  must be overridden.
- The image is built on the instance at first boot, so a registry outage at
  that moment fails the bootstrap. A real deployment would pull a built image.
- The lock file carries hashes for five platforms (Linux and macOS on amd64
  and arm64, Windows on amd64), so `-lockfile=readonly` works on a reviewer's
  laptop as well as in CI.
