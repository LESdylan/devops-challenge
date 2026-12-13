# How the answer is checked

The two task folders hold the answer. Everything here exists to prove it, and
was written first: `SPEC.md` lists each behaviour, the tests assert it, and
only then was the solution added.

```
make fast        static checks and the tools' own unit tests, no daemon
make image       builds the image and observes it: signals, zombies, cache, size
make cluster     a real kind cluster: rollout, Service, a frozen process
make terraform   real provider, fake credentials; plan graph, user_data, seeded state
make vm          boots the rendered user_data in Ubuntu under QEMU (Linux + KVM)
make             all of the above except vm
make mutate      breaks the solution 76 ways; each test must notice, for the stated reason
make compare     grades upstream pull requests with the same suite (PRS="102 93")
make trace       every README requirement and review point, against the reports
make fixture     regenerates the state file the module's own replacement test uses
make assess      runs the maintainers' own two workflows, step by step (Linux)
make clean       reports, containers and clusters the tests left
make fclean      also the tool cache and the virtualenv
```

## Layout

| Path | What it holds |
|---|---|
| `SPEC.md` | The contract: every test by id, tier and what it asserts |
| `lib/` | One module per concern: `docker`, `kube`, `manifests`, `terraform`, `plan`, `seed_state`, `userdata`, `workflow`, `vm` |
| `app/`, `terraform/`, `ci/` | The suites, one per deliverable |
| `../tools/mutate/` | Mutation runner and `mutants.yaml` |
| `../tools/compare/` | Fetches other submissions, runs the suite, writes the scoreboard |
| `../tools/trace/` | `requirements.yaml`: each demand in the maintainers' words, and the tests that verify it |
| `../tools/fixture/` | Builds the seeded state shipped with the module |

## Three tiers

- **required**: a README states it, or the maintainers' history names it as a
  planted fault.
- **reviewer**: a maintainer asked for it in a review, or a README asks whether
  it holds.
- **excellence**: beyond the brief. These are our opinions of what is better;
  a submission that fails one has not broken a rule.

A test marked `contract` pins a design choice of ours and is skipped for
anyone else.

## Grading someone else

The tests never use our file or variable names. They read the plan graph,
decode `user_data`, and watch running containers, so any submission can be
the subject:

```bash
make compare PRS="102"
# or one suite by hand
make terraform SUBJECT_ROOT=$PWD/.cache/subjects/pr-102 SUBJECT_NAME=pr-102
```

Other people's code is never executed on the host: images are built and run
by Docker, and their Terraform is planned in a container without network
access once the provider is installed.

## Two things worth knowing

**The stateful tests.** A from-scratch plan cannot show what a change does to
an instance that already exists, and there is no AWS account to apply to.
`lib/seed_state.py` writes the state file an apply would have produced, and
the scenarios run `terraform plan -refresh=false` against it with the real
provider.

**Mutation testing.** A passing test proves little unless it can fail.
`tools/mutate/mutants.yaml` lists realistic defects; each names the test that
must catch it and the message that test must print. A mutant killed by some
unrelated breakage counts as a failure of the run.
