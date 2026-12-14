#!/bin/sh
# What does a change do to an instance that already exists?
#
# A from-scratch plan cannot say, and there is no AWS account to apply to. So
# this starts from tests/fixtures/applied-state.json, a synthetic state: what
# an apply of this module would have recorded, generated from its own plan,
# with made-up ids. It plans against it with the real provider. When the
# module's resources change the fixture is stale, and the first case fails.
# -refresh=false keeps Terraform from asking AWS about resources that exist
# only in that file.
#
# A mock provider would not do. It plans every change as an in-place update,
# even with user_data_replace_on_change = true, so a test built on one can
# check what the configuration says but never see a replacement happen.
#
# usage: sh tests/replacement.sh    needs terraform and a POSIX shell
set -eu

module=$(cd "$(dirname "$0")/.." && pwd)
repo=$(cd "$module/../.." && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# A scratch copy of both task folders: the cases below edit files.
mkdir -p "$work/intern-task-terraform"
cp -R "$repo/intern-task-app" "$work/intern-task-app"
cp -R "$module" "$work/intern-task-terraform/terraform"
cd "$work/intern-task-terraform/terraform"
rm -rf .terraform terraform.tfstate terraform.tfstate.backup
cp tests/fixtures/applied-state.json terraform.tfstate

export AWS_ACCESS_KEY_ID=fake AWS_SECRET_ACCESS_KEY=fake AWS_DEFAULT_REGION=us-east-1
terraform init -backend=false -input=false >/dev/null

failures=0

# expect <what the plan should say of the instance> <case> [plan arguments]
expect() {
    wanted=$1
    name=$2
    shift 2
    terraform plan -refresh=false -input=false -out=plan.bin \
        -var ssh_cidr=203.0.113.7/32 "$@" >/dev/null
    seen=$(terraform show -no-color plan.bin |
        sed -n 's/^  # aws_instance\.app \(.*\)$/\1/p')
    seen=${seen:-is not in the plan}
    mark=ok
    if [ "$seen" != "$wanted" ]; then
        mark=FAIL
        failures=$((failures + 1))
    fi
    printf '%-4s  %-36s  the instance %s\n' "$mark" "$name" "$seen"
}

# If this one fails, the fixture no longer matches what the module creates.
expect "is not in the plan" "nothing changed"

echo 'resource "terraform_data" "unrelated" {}' >unrelated.tf
expect "is not in the plan" "an unrelated resource added"

echo '# a later edit' >>../../intern-task-app/app/app.py
expect "is not in the plan" "app source edited, so new user_data"

# The security group follows these, so the host must follow them too.
replaced="will be replaced due to changes in replace_triggered_by"
cp ../../intern-task-app/Dockerfile "$work/Dockerfile"
sed 's/^ENV PORT=.*/ENV PORT=9090/' "$work/Dockerfile" >../../intern-task-app/Dockerfile
expect "$replaced" "the app's port changed"
cp "$work/Dockerfile" ../../intern-task-app/Dockerfile

expect "$replaced" "SSH opened in the host firewall" -var host_firewall_allows_ssh=true
expect "$replaced" "bootstrap_revision changed" -var bootstrap_revision=2

exit "$failures"
