# Test contract

The tests are written before the solution. They are black-box: they read the
files a candidate was asked to produce and observe what those files do. They
never assume our file names, variable names or design, so the same suite can
grade any submission (`SUBJECT_ROOT=<checkout> SUBJECT_NAME=pr-102`).

## Rules for every test

- Python 3.9 compatible, `pytest` + `PyYAML` only, no other dependency.
- One behaviour per test. Name: `test_<id>_<what>`, e.g. `test_a12_zombies_reaped`.
- Exactly one tier marker (`required`, `reviewer`, `excellence`) and one kind
  marker (`static`, `docker`, `k8s`, `terraform`, `vm`). See `pytest.ini`.
- `contract` marks a test that pins *our* design; it is skipped for others.
- A missing deliverable is a failure, never a skip. Skip only when the host
  cannot run the test (no KVM, no daemon) or when a probe is inconclusive.
- Never write inside the subject tree. Work on a copy under pytest's tmp dir.
- Every resource a test creates carries the subject slug in its name and is
  removed in a `finally` / fixture teardown, also on failure.
- Failure messages say what was expected, what was seen, and why it matters.
- Use `lib.sh.run`, the `subject` fixture and the `metrics` fixture
  (`metrics.record(name, value, unit)`), all defined in `tests/`.
- No test depends on another test's side effect; share work through
  session-scoped fixtures.

## Derived facts (fixtures, computed once)

- `image_port`: the port the image binds to with no `PORT` override. Found by
  running the container and reading `listening on 0.0.0.0:<port>` from its
  log; falls back to probing 5000 and 8080.
- `k8s_port`: `PORT` from the Deployment's `env` if present, else `image_port`.
- `host_port`: `PORT` passed to the container in the rendered `user_data` if
  present, else `image_port`.

## A. Application (`tests/app/`)

Static, `intern-task-app/Dockerfile` and `intern-task-app/k8s/*.y*ml`:

| id  | tier       | asserts |
|-----|------------|---------|
| a01 | required   | Dockerfile exists; `k8s/deployment.yaml` and `k8s/service.yaml` exist |
| a02 | required   | Deployment is named `intern-task-app`; pod template label `app: intern-task-app`; selector matches it |
| a03 | required   | the container has a readiness and a liveness probe, both `httpGet` on `/healthz` |
| a04 | required   | Service is named `intern-task-app`, selects `app: intern-task-app`, exposes port 80 |
| a05 | required   | `imagePullPolicy` is `Never` or `IfNotPresent`, and the image tag is not `latest`/empty (which would default to `Always`) |
| a06 | required   | port agreement: containerPort, both probe ports and the Service `targetPort` (resolved through named ports) all equal `k8s_port` |
| a07 | excellence | `imagePullPolicy: Never`: a missing image must fail fast, not attempt a registry that does not exist |
| a08 | excellence | final image stage runs as a numeric non-root `USER` (numeric so `runAsNonRoot` can verify it) |
| a09 | excellence | pod/container `securityContext`: `runAsNonRoot`, `allowPrivilegeEscalation: false`, `readOnlyRootFilesystem: true`, capabilities drop `ALL`, seccomp `RuntimeDefault` |
| a10 | excellence | resource requests and limits set for cpu and memory |
| a11 | excellence | base image pinned by digest (`@sha256:`) |
| a12 | reviewer   | probes can tell failure apart: liveness has `timeoutSeconds` and `failureThreshold` such that a hung process is restarted in under 60 s; readiness period is not longer than liveness detection |
| a13 | excellence | a `.dockerignore` exists and the build context sent to the daemon is under 64 kB |
| a14 | required   | `kubeconform -summary -strict k8s/` accepts the manifests: the one check the challenge's own app CI makes besides building the image |

Image, needs Docker (`docker` marker). The image is built once per session
as `intern-task-app:<slug>` from the subject's Dockerfile:

| id  | tier       | asserts |
|-----|------------|---------|
| a20 | required   | the image builds |
| a21 | required   | default run: `/healthz` returns `200` body `ok`, `/` returns `200` body `hello from intern-task` on `image_port` |
| a22 | required   | `-e PORT=18123` makes it listen on 18123 (the README's "run directly" example must hold) |
| a23 | excellence | the process runs as a non-root uid (`docker exec id -u` is not 0) |
| a24 | excellence | starts and serves with `--read-only --cap-drop ALL --security-opt no-new-privileges` |
| a25 | excellence | zombies are reaped: spawn 5 orphans with `docker exec <c> python -c "import subprocess; subprocess.Popen(['python','-c','pass'])"`, wait 2 s, count processes in state `Z` by reading `/proc/[0-9]*/stat` inside the container; must be 0 |
| a26 | excellence | graceful stop: `docker stop -t 10` returns in under 3 s and the container was not SIGKILLed (exit code is not 137) |
| a27 | excellence | layer cache: after appending a comment to a *copy* of `app/app.py`, a rebuild re-runs at most 2 steps (parse `--progress=plain`: count steps not marked `CACHED`) |
| a28 | excellence | image size is at most the base image size + 5 MB |
| a29 | excellence | first response within 2 s of `docker run` (median of 5 starts, asked from the host every 10 ms). Nothing slow, such as an install, may run at start |
| a30 | excellence | the image ships bytecode for the standard-library modules the app imports: in a read-only container started from the image, each of them has its cached `.pyc`. The official Python images ship none and a non-root or read-only container cannot write one, so without it every start compiles them again (about 80 ms measured) |

Metrics to record (no assertion on absolute time; machines differ):
`build_cold_seconds` (`--no-cache`, base already pulled), `build_warm_seconds`
(no change), `build_after_edit_seconds`, `image_size_bytes`,
`stop_seconds`, `zombies_leaked`, `startup_seconds` (median, run to first 200).

Live cluster, needs kind (`k8s` marker). One cluster per session named
`itt-<slug>`, image loaded as `intern-task-app:local` (the tag the README
prescribes), manifests applied unmodified with `kubectl apply -f k8s/`:

| id  | tier       | asserts |
|-----|------------|---------|
| a40 | required   | `kubectl rollout status deployment/intern-task-app --timeout=60s` succeeds with no manual patching |
| a41 | required   | no pod ever reports `ImagePullBackOff`/`ErrImagePull`; restart count is 0 after rollout |
| a42 | required   | through the Service on port 80 (port-forward): `/healthz` is `ok`, `/` is `hello from intern-task` |
| a43 | reviewer   | probes catch a real failure: freeze the app with `SIGSTOP` (`docker exec <node> pkill -STOP -f app.py`); within 90 s the pod leaves the Service endpoints (readiness) and its `restartCount` increases (liveness); it then becomes Ready again |
| a44 | excellence | graceful termination: `kubectl delete pod` of a Ready pod returns in under 6 s (a PID 1 that ignores SIGTERM waits out the grace period, 30 s by default) |

Metrics: `k8s_rollout_seconds`, `k8s_pod_delete_seconds`,
`k8s_hang_detect_seconds`.

## T. Terraform (`tests/terraform/`)

All Terraform runs happen on a temp copy of the whole subject tree (the
module may read `../../intern-task-app`). Terraform is the native binary when
`terraform` is on PATH, else `docker run hashicorp/terraform:$TF_VERSION`
with the copy mounted. Fake credentials, `TF_PLUGIN_CACHE_DIR` under
`.cache/`, never a real AWS call (`-refresh=false` whenever a state exists).

Required variables are discovered from `configuration.root_module.variables`
(those without `default`) and answered by name: anything containing `ami` gets an AMI id, anything containing `cidr`, `ssh`
or `ip` gets `203.0.113.7/32`, anything else a plausible string.

| id  | tier       | asserts |
|-----|------------|---------|
| t01 | required   | `terraform fmt -check -recursive` passes |
| t02 | required   | `terraform init -backend=false` and `terraform validate` pass |
| t03 | required   | `terraform plan` succeeds with fake credentials |
| t04 | required   | the provider block sets `skip_credentials_validation`, `skip_requesting_account_id`, `skip_region_validation` |
| t05 | required   | exactly one `aws_instance`; no `provisioner` block anywhere; `user_data` (or `user_data_base64`) is non-empty |
| t10 | required   | an internet gateway is attached to the instance's VPC |
| t11 | required   | a `0.0.0.0/0` route targets that gateway |
| t12 | required   | the instance's subnet is associated with the route table holding that route |
| t13 | required   | the instance gets a public IPv4 (`associate_public_ip_address`, or `map_public_ip_on_launch`, or an EIP) |
| t14 | reviewer   | the instance `depends_on` (directly or through references) the route/association, so first boot has internet |
| t20 | required   | ingress is exactly two rules: tcp/22 and tcp/`host_port`. Collected from inline `ingress`, `aws_security_group_rule`, `aws_vpc_security_group_ingress_rule` |
| t21 | required   | the tcp/22 rule's source is exactly the supplied CIDR, comes from a variable, and that variable has no default |
| t22 | required   | the app rule is open to `0.0.0.0/0` on `host_port` only |
| t23 | excellence | setting the SSH variable to `0.0.0.0/0` is rejected at plan time (validation) |
| t25 | excellence | the whole internet written another way (`0.0.0.0/00`) is rejected too: Terraform reads it as `/0` |
| t24 | excellence | a malformed CIDR (`not-a-cidr`) is rejected at plan time |
| t30 | required   | an output exposes the instance public IP; an output equals `host_port` |
| t31 | required   | the AMI comes from a variable that has a default |
| t32 | excellence | `host_port` is derived from the app's Dockerfile, not typed twice: changing the port in a copy of the Dockerfile changes the planned security group rule, the output and the firewall rule together |
| t33 | excellence | IMDSv2 required (`metadata_options.http_tokens = "required"`) and root volume encrypted |
| t34 | excellence | the provider version is constrained and `.terraform.lock.hcl` is committed |

Stateful replacement tests. `lib/seed_state.py` turns a from-scratch plan
into a state file as if it had been applied: known values come from the plan,
unknown values are resolved through `configuration` references to already
seeded resources, else synthesised (ids with the right AWS prefix, empty but
non-null values otherwise); `schema_version` comes from
`terraform providers schema -json`. Every scenario then runs
`terraform plan -refresh=false` with the real provider.

| id  | tier       | asserts |
|-----|------------|---------|
| t40 | required   | control: re-plan with nothing changed. The seeded state must not by itself plan a replacement, else t41-t44 are skipped as inconclusive. Whatever it does plan is the baseline the scenarios are read against |
| t41 | required   | unrelated change (a new unrelated resource added in an extra `.tf`): the instance is not replaced |
| t42 | required   | bootstrap change (edit the copy of `app/app.py`; if `user_data` did not change, append `# probe` to the template files of the module): the instance is not replaced |
| t43 | excellence | same bootstrap change: nothing new is planned for the instance compared with the control. An in-place `user_data` update stops and starts the instance and cloud-init still never re-runs, so state and reality drift apart silently |
| t44 | contract   | there is a deliberate way to roll a new bootstrap: changing `bootstrap_revision` plans the instance for replacement |
| t45 | reviewer   | the module ships its own stateful test of this requirement: a `.tftest.hcl` that applies and then plans again, or a script under `tests/` that plans against a state. Asked for in review: a create-only plan does not verify it |
| t46 | excellence | that shipped test can fail. It is run as submitted (must pass) and again on a copy where `ignore_changes` no longer covers `user_data` and `user_data_replace_on_change = true` (must fail, by its own verdict: a crash is inconclusive). A mock provider plans every change as an in-place update and can never show a replacement, so a test built on one only has teeth if it asserts on the attributes themselves |
| t47 | contract   | SSH through the host firewall is off by default and, with `host_firewall_allows_ssh`, open to `ssh_cidr` only; the opted-in cloud-config authorises `ssh_public_key` and still passes the cloud-init schema |
| t48 | excellence | against the applied state, the app's port changed in the Dockerfile: if the security group now opens the new port, the instance is planned for replacement. Otherwise the plan moves the security group and leaves the running host, its firewall and its container on the old port, and calls the instance unchanged. Found by an independent review of this answer |
| t49 | contract   | against the applied state, turning `host_firewall_allows_ssh` on plans the instance for replacement: the flag is read only at first boot, so on a running instance it would otherwise change nothing |

Rendered `user_data` (decoded: base64, gzip, cloud-config `write_files`
with `b64`/`gz+b64` encodings are all unpacked before analysis):

| id  | tier       | asserts |
|-----|------------|---------|
| t50 | required   | creates a non-root user with passwordless sudo (`NOPASSWD`) |
| t51 | required   | installs Docker |
| t52 | required   | builds the real app: the payload carries the subject's own `Dockerfile` and `app/app.py` byte for byte, or fetches the repository; runs `docker build`; and the image that runs is the one that was built |
| t53 | required   | a systemd unit runs the container and is enabled (`systemctl enable`, `WantedBy=`), with a restart policy |
| t54 | required   | a host firewall is enabled, default-deny inbound, and allows `host_port` |
| t55 | reviewer   | the firewall is not bypassed by Docker: either host networking, or a loopback-only publish, or explicit `DOCKER-USER` rules |
| t56 | reviewer   | the container listens on the port the security group opens to the world: `PORT=<that port>` is passed, or it is the image default |
| t57 | excellence | under 16 kB once rendered (the EC2 `user_data` limit) |
| t58 | excellence | valid against the cloud-init schema (`cloud-init schema` in an `ubuntu:24.04` container) when it is `#cloud-config`; `shellcheck` clean when it is a script |
| t59 | excellence | the bootstrap checks its own result: after starting the service it asks the app on localhost, so cloud-init reports an error, not success, when the container did not come up. Learned from three other submissions |

Real boot (`vm` marker, Linux + `/dev/kvm` only, skipped elsewhere). Boot
the Ubuntu cloud image of the release the module targets under QEMU with the
rendered `user_data` on a NoCloud seed, user-mode networking forwarding the
app port, port 22 and one decoy port:

| id  | tier       | asserts |
|-----|------------|---------|
| t60 | required   | cloud-init finishes with status `done`, no errors |
| t61 | required   | the app answers `hello from intern-task` on `host_port` from outside the VM |
| t62 | required   | a decoy listener started inside the VM on another port is not reachable from outside |
| t63 | required   | after a reboot the app answers again without intervention |
| t64 | required   | the created user exists and `sudo -n true` works for it |
| t65 | contract   | a second boot with `host_firewall_allows_ssh = true` and `ssh_cidr` set to the test host: SSH answers, the app still answers, the decoy port is still closed |

## C. Pipeline (`tests/ci/`)

`.github/workflows/intern-task-terraform-ci.yml`. The maintainers' history
names the two faults they planted: a wrong working directory and a missing
`terraform init`. c01-c04 are those, checked by behaviour: the workflow's
`run:` steps are replayed in order, each from its effective
`working-directory`, against a copy of the subject tree.

| id  | tier       | asserts |
|-----|------------|---------|
| c01 | required   | replayed on the subject as is, every step passes |
| c02 | required   | it catches broken Terraform: with an invalid `.tf` added to the module (reference to an undeclared resource), the replay fails. The original workflow validates the repo root, which holds no `.tf`, and passes |
| c03 | required   | it catches unformatted Terraform inside the module |
| c04 | required   | `terraform init` runs before `validate` |
| c05 | excellence | the workflow triggers on changes to itself (`paths` lists the workflow file). Not one of the two planted faults: a finding of ours |
| c06 | excellence | it triggers on changes to what the module embeds from `intern-task-app/` |
| c07 | contract   | it still only runs `fmt` and `validate`. Our choice, following the maintainers' removal of `plan`; a candidate who plans with their own variables is not wrong |
| c08 | excellence | least privilege: `permissions` is set and grants nothing beyond `contents: read` |
| c09 | excellence | third-party actions are pinned to a full commit SHA |
| c10 | excellence | `actionlint` reports nothing (skipped when not installed) |
| c11 | excellence | `init` uses `-backend=false`, so CI never reaches for a backend or its credentials |

## D. Delivery (`tests/ci/test_delivery.py`)

| id  | tier       | asserts |
|-----|------------|---------|
| d01 | contract   | nothing under the deliverable paths is untracked, ignored or uncommitted. The suites read the working tree; a fixture that an ignore rule silently kept out of git passed every test here and was missing from the first push |
