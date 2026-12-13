# How this answer compares with the others

Everything here is measured, and says where. The head-to-head numbers are from
the `quality` workflow on this fork, run 49157446137 on commit `2e27a9f`
(GitHub `ubuntu-latest`, amd64). To reproduce: `make compare`, then `make trace`.

Submissions are named by their pull request number on
`atomityhq/devops-challenge`. 166 existed when this was written (2026-12-13).

## 1. Head to head

Eight submissions went through the same black-box tests as this one, on the
same runner: the six strongest by a static pass over all 166, the one a
maintainer reviewed (#69) and the one a maintainer approved (#5).

| Subject | required | reviewer | excellence |
| --- | --- | --- | --- |
| **ours** | 44/44 | 6/6 | 30/30 |
| #150 | 44/44 | 6/6 | 25/30 |
| #102 | 44/44 | 6/6 | 23/30 |
| #156 | 44/44 | 6/6 | 22/30 |
| #166 | 44/44 | 6/6 | 22/30 |
| #93 | 44/44 | 6/6 | 18/30 |
| #69 | 44/44 | 6/6 | 14/30 |
| #5 | 44/44 | 4/6 | 14/30 |
| #124 | 44/44 | 3/6 | 22/30 |

- **required**: a sentence of one of the two READMEs. Five of these run on a
  real boot of the rendered `user_data` in a VM.
- **reviewer**: a point the maintainer raised in the review of #69, or a
  question the README says reviewers ask.
- **excellence**: my judgement of what a careful answer adds. It is an opinion
  and is scored apart for that reason.

All nine pass every required test. **On what the READMEs literally ask, the
best submissions are equal to this one.** The difference is in the two other
columns, and there is no test that a rival passes and this answer fails.

### What separates them

| Test | What it checks | Fails for |
| --- | --- | --- |
| a25 | orphaned processes are reaped (5 spawned, 0 zombies left) | all eight |
| a11 | base image pinned by digest | all eight |
| c09 | actions pinned to a commit | all eight |
| a26 | `docker stop` ends cleanly in under 3 s, no SIGKILL | all but #150 |
| a44 | `kubectl delete pod` returns in under 6 s | all but #150 |
| t32 | the port follows the Dockerfile: change it there and the security group, firewall and output move together | all but #150 |
| t46 | the shipped no-replacement test fails once the protection is removed | #156, #93, #5, #124 (#69: Terraform crashed, inconclusive) |
| t59 | the bootstrap asks the app on localhost before cloud-init reports success | #150, #102, #5, #124 |
| a09 | hardened `securityContext` | #156, #93, #69, #5 |
| a08 | numeric non-root `USER` | #166, #93, #69 |
| a10 | requests and limits | #93, #69, #5 |
| a13 | `.dockerignore` | #93, #69, #5 |
| t14 | *(reviewer)* instance waits for the route and association | #5, #124 |
| t45 | *(reviewer)* a stateful test of no-replacement is shipped | #5, #124 |
| t55 | *(reviewer)* Docker does not bypass the host firewall | #124 |
| a07 | `imagePullPolicy: Never` | #69, #5 |
| a23 | the process is not root at runtime | #93, #69 |
| t33 | IMDSv2 required, root volume encrypted | #69, #5 |
| c08 | read-only workflow token | #69, #5 |
| t23 | `0.0.0.0/0` for SSH refused at plan time | #5 |
| t34 | provider constrained and lock file committed | #150 |
| t43 | a bootstrap change plans nothing for the instance | #166 |
| c06 | workflow triggers on the app files the module embeds | #69 |
| c11 | `init -backend=false` | #5 |

### Measurements

| Metric | ours | best rival | rivals' range |
| --- | --- | --- | --- |
| image size | **18.2 MB** | 43.3 MB | 43.3 to 53.8 MB |
| `docker stop` | **0.09 s** | 0.20 s (#150) | 10.1 s for the other seven |
| zombies left of 5 orphans | **0** | 5 | 5 for all eight |
| pod deletion | 1.28 s | **1.09 s** (#150) | 30.8 to 31.8 s for the other seven |
| hung process detected and restarted | **33.6 s** | 52.8 s | 52.8 to 55.4 s |
| rollout to Ready | **5.6 s** | 5.9 s | 5.9 to 6.4 s |
| VM reboot until the app answers | **15.9 s** | 16.3 s (#150) | 25.3 to 26.3 s for the other seven |
| VM first boot until the app answers | 48.0 s | **44.6 s** (#150) | 44.6 to 53.4 s |
| build, nothing cached | 0.89 s | **0.30 s** | 0.30 to 0.60 s |
| build after an app edit | 0.31 s | **0.29 s** | 0.29 to 0.41 s |
| start until first response | 0.55 s | **0.41 s** | 0.41 to 0.45 s |
| rendered `user_data` | 4.8 kB | **2.3 kB** | 2.3 to 3.5 kB |

**Where others are ahead, and why I left it:**

- *Build with nothing cached, 0.6 s slower.* The image installs `tini` from
  Alpine's repository; the others only copy a file. That one step is what buys
  the 10 s on every stop and the reaped zombies. With a cache, and after an
  app edit, the builds are level.
- *Start, 0.1 s slower.* I have not isolated the cause; Alpine's C library is
  the likely one. The readiness probe's period is 5 s, so this cannot be seen
  in a rollout, which is the fastest of the nine.
- *`user_data` twice the size.* It carries the firewall opt-in, the build
  retry and the self-check. It is 30% of the 16 kB limit, and the plan fails
  with a clear message if it ever goes over.
- *First boot, 3 s slower than #150.* Mid-field. Package installation
  dominates it for everyone, and I did not try to shave it.

## 2. The whole field

A static pass over all 166. Static means read from the files: no build, no
cluster. Only tests that can be decided that way are listed.

| Test | Tier | Checks | Pass (of 166) | Share |
| --- | --- | --- | --- | --- |
| a01 | required | Dockerfile and both manifests exist | 147 | 89% |
| a02 | required | Deployment name, pod label, selector | 151 | 91% |
| a03 | required | readiness and liveness probes on /healthz | 151 | 91% |
| a04 | required | Service name, selector, port 80 | 151 | 91% |
| a05 | required | imagePullPolicy fits a local-only image | 149 | 90% |
| a06 | required | container port, probes and targetPort agree | 150 | 90% |
| a14 | required | manifests pass kubeconform -strict | 151 | 91% |
| c04 | required | terraform init runs before validate | 96 | 58% |
| a12 | reviewer | liveness would restart a hung process within 60 s | 144 | 87% |
| a07 | excellence | imagePullPolicy: Never | 96 | 58% |
| a08 | excellence | numeric non-root USER | 92 | 55% |
| a09 | excellence | hardened securityContext | 36 | 22% |
| a10 | excellence | requests and limits | 99 | 60% |
| a11 | excellence | base image pinned by digest | 1 | 1% |
| a13 | excellence | .dockerignore | 39 | 23% |
| c05 | excellence | workflow triggers on itself | 89 | 54% |
| c06 | excellence | workflow triggers on the app files it embeds | 43 | 26% |
| c08 | excellence | read-only workflow token | 37 | 22% |
| c09 | excellence | actions pinned by commit | 0 | 0% |
| c11 | excellence | init with -backend=false | 69 | 42% |

The first task is solved by nine in ten. The pipeline repair is where the
field thins: 58% run `init` at all.

## 3. Do the submissions pass the challenge's own checks?

The `run:` steps of the two upstream workflows, replayed on each submission.

| Check | Pass | Of | Failures |
| --- | --- | --- | --- |
| image builds (`intern-task-app ci`) | 122 | 132 | 9 have no Dockerfile, 1 does not build |
| manifests are schema-valid | 118 | 132 | all 14 have no manifests |
| the submission's own Terraform workflow, on its own module | 67 | 77 | 4 on `plan`, 3 on `validate`, 3 on `fmt` |

Of the 132, 55 ship no Terraform module, which leaves 77.

**This table is incomplete.** 132 of 166 were replayed; the sweep was stopped
when it filled my disk, 19 were never run and 15 results were discarded as
unreliable. It was run on macOS (arm64), not on the runner the challenge
uses, so a lock file with hashes for one platform may count differently here.
This answer was replayed on `ubuntu-latest` instead: both workflows pass (job
`the challenge's own CI`).

## 4. What "passing" has meant upstream

All 332 workflow runs on the upstream repository:

| Outcome | Runs | What it is |
| --- | --- | --- |
| waiting for approval | 134 | a first-time contributor's workflow, never started |
| "failure", no job ever ran | 188 | the same, closed by GitHub 30 days after creation |
| ran on a candidate's pull request | 6 | 5 passed; 1 failed on a `Plan` step the maintainers later removed |
| maintainers' own pushes | 4 | 1 passed, 3 failed |

A red cross on a submission there almost never means the work failed; it
means nobody approved the run. Only six submissions were ever executed by the
maintainers' CI. Nothing can be learned from the colour of the check, so the
comparison above replays the steps instead.

Upstream commit `c058e88` names the two faults planted in the Terraform
workflow: a wrong working directory and a missing `terraform init`. Both are
traced in `TRACEABILITY.md` (H1, H2).

## 5. What the maintainers said

Across 166 pull requests there are seven comments or reviews by someone other
than the author, and one of them is a real review.

**The review of #69** asked four things. Each has a test:

| Asked | Here | Test |
| --- | --- | --- |
| The port variable changes the mapping but the image still listens on 8080 | there is no port variable; the port is read from the Dockerfile and passed to the container | t32, t56 |
| Docker-published ports can bypass UFW; show the filtering holds | host networking, and a second listener inside a real VM is not reachable from outside | t55, t62 |
| The bootstrap needs internet; have the route and association ready first | `depends_on` both | t14 |
| Add a stateful test of no-replacement; a create plan does not verify it | `tests/replacement.sh`, real provider against a seeded state | t45, t46 |

**#4 and #5 were approved** without a comment, and nothing has been merged.
#5 scores lowest of the eight on the reviewer's own four points (it has no
stateful test and no ordering), so **these scores do not predict the
maintainers' verdict**. What #5 has is a short description and a module that
is easy to read. I took that as a constraint on this answer: the write-up was
cut to what a reviewer can check in a few minutes.

One real disagreement with #5: it opens port 22 in the host firewall, and the
VM boot confirms SSH answers there. The README says the firewall should leave
*only* the app's port reachable. This answer follows the sentence and keeps
SSH closed on the host by default, with `host_firewall_allows_ssh` to open it
to `ssh_cidr`. Both readings are defensible; the write-up says which one was
taken and why.

## 6. What I took from other submissions

- **The bootstrap checking itself** (t59). #156, #166, #93 and #69 ask the
  app before their `user_data` ends; mine did not at first.
- **A `region` variable**, from #5.
- **The idea of shipping a test for no-replacement**, from the review of #69
  and from #69 and #102, which ship `.tftest.hcl` files with a mock provider. A mock
  plans "update in-place" even where the real provider would replace
  (measured), so the test here uses the real provider.

## 7. Limits of this comparison

- I wrote the tests and the answer. The required tier quotes the READMEs, and
  `tools/trace` ties each test to a sentence, but the excellence tier is my
  own taste and a rival is not wrong for failing it.
- Eight of 166 were built, deployed and booted. The other 158 were only read.
- Five tests are specific to this answer's own interface (`bootstrap_revision`,
  the SSH opt-in, the workflow's exact steps, the git state). They are marked
  `contract`, are skipped for rivals and count in nobody's score.
- Timings are one run on a shared runner. Differences of a few tenths of a
  second between rivals are noise; the 10 s and 30 s gaps are not.
- Nothing, here or in any submission, was applied to AWS.
