# intern-task-terraform: EC2 module that runs the app, and the CI pipeline fixed

This branch starts from my intern-task-app branch, because the module builds
that task's Dockerfile. Its first two commits are that pull request; this one
adds the last two, the module and then the workflow.

## What I ran

```bash
cd intern-task-terraform/terraform
export AWS_ACCESS_KEY_ID=fake AWS_SECRET_ACCESS_KEY=fake AWS_DEFAULT_REGION=us-east-1
terraform fmt -check -recursive && terraform init && terraform validate
terraform plan -var ssh_cidr=203.0.113.7/32   # Plan: 12 to add
sh tests/replacement.sh                       # re-plans against an applied state, output below
```

## The pipeline: what was wrong

Two structural faults. Neither turned the check red.

1. **It validated nothing.** With no working directory, `terraform validate`
   ran at the repository root, which has no `.tf` file, and reported success.
   I confirmed it: the original workflow still passes with a `.tf` in the
   module that references an undeclared resource. (`fmt -check -recursive`
   does reach the module, so a syntax error would fail; nothing else would.)
2. **It never ran `terraform init`.** Pointed at the module, `validate` fails
   for lack of the provider schema. Added with `-backend=false`.

They have to be fixed together: the first alone makes every module fail, the
second alone changes nothing.

Beyond those, by judgement rather than repair: the path filter now includes
the workflow file and the app files the module embeds; the token is read-only;
actions are pinned to a commit. It still runs only `fmt` and `validate`.

## The Terraform module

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
- **Security group:** tcp/22 from `ssh_cidr` and the app port from anywhere.
  `ssh_cidr` has no default and is validated; the whole internet is refused
  however it is written (`0.0.0.0/00` parses as `/0`, so the check reads the
  parsed mask, not the text). Outbound is open: the bootstrap needs package
  mirrors and a registry, and I did not want to guess a port list I cannot
  test without AWS.
- **Host firewall:** `ufw`, default deny, the app port allowed. The container
  uses the host network, because a port published through Docker's bridge is
  NATed before `ufw` and would skip its rules.

One place where the brief pulls two ways: SSH is in the security group, but
the host firewall is to leave only the app port reachable. I followed the
second literally, so SSH is closed on the host by default.
`host_firewall_allows_ssh = true` opens it there too, to `ssh_cidr` only. To log
in, set that and `ssh_public_key`, the key authorised for the sudo user.

### `user_data` and replacement

The general mechanism: `lifecycle { ignore_changes = [user_data] }`, with
`replace_triggered_by` on a `terraform_data` that lists what must reach the
machine.

cloud-init runs `user_data` once, at first boot, so a later `user_data`
cannot reach a running instance. Replacing it on every difference destroys
the machine for an edit to a comment; updating it in place stops and starts
it for a script that will not run again. `ignore_changes` exists for arguments
that only matter at creation, or that something outside Terraform changes;
`replace_triggered_by` exists to tie a resource's life to a change elsewhere.
Together: differences are ignored, and the instance is replaced only for what
the rest of the plan depends on:

- the port and the SSH settings, because the security group follows them,
  and a group on the new port in front of a host on the old one would be
  wrong while the plan says nothing changed;
- `bootstrap_revision`, the deliberate way to roll out a new version of the
  app, whose source the module embeds.

A plan from scratch cannot show any of this, so the module ships
`tests/replacement.sh`. It plans with the real provider against
`tests/fixtures/applied-state.json`, a synthetic state: what an apply would
have recorded, generated from this module's own plan, with made-up ids. Its
first case fails if the module's resources change and the fixture is stale.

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

The VM boot and the measurements come from a test suite I kept outside this
PR; I can share it if it helps.
