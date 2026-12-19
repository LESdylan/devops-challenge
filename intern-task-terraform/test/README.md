# Checks

Every tool runs in the toolbox image. The host needs Docker, make, bash and python3, plus the AWS
CLI and ssh for the AWS run. Run from `intern-task-terraform/`:

```sh
make           # all: build the toolbox and stand-in instance images, init against the lock file
make verify    # all, then lint, plan, test, replace-check, boot
```

`make clean` removes `.terraform` and plan files, never `terraform.tfstate`. `make fclean` also
deletes the state and both images, and refuses while the state still lists a resource. `make re`
runs fclean, then all.

From the repo root, `make verify` runs intern-task-app's verify, then this one. `make app-<target>`,
`make tf-<target>` and `make aws-<step>` reach either task.

| Target | What it shows |
| --- | --- |
| `lint` | fmt, validate, tflint, trivy config, shellcheck, actionlint and zizmor are clean |
| `plan` | the README's local flow: a plan with fake keys and no network at all, 13 to add |
| `test` | `terraform test` on a mocked provider: public subnet, security group, instance, user_data, outputs, variable validation |
| `replace-check` | against moto, a user_data edit plans no change to the instance, a `bootstrap_revision` bump replaces it, and `user_data_replace_on_change` (the control) would replace it |
| `boot` | the rendered user_data boots on the Ubuntu 24.04 cloud image: user, files, unit, firewall from two source hosts, reboot |

`boot` compares the image with task 1's `intern-task-app:local` when it is on the host, and
prints SKIP for that check when it is not.

## Real AWS

```sh
cp .env.example .env   # AWS_PROFILE, ssh_cidr (your /32), SSH_KEY; no keys go in it
make aws-validate
make aws-plan          # writes terraform/aws.tfplan; read it before applying
make aws-apply         # applies exactly that plan file
make aws-check         # /healthz and / on :8080, then systemd, ufw and cloud-init over SSH
make aws-replan        # must plan no change to the instance
make aws-destroy
make aws-leftovers     # counts what is still tagged Project=intern-task-app
```

Credentials come from `aws configure export-credentials` for the profile and reach the toolbox
through a pipe, so they are never written to a file or printed.
