#!/usr/bin/env bash
# test/aws.sh validate | plan | apply | check | replan | destroy | leftovers, settings from .env.
# Credentials come from the AWS_PROFILE profile through a pipe: never a file, never printed.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
root=$(cd "$here/.." && pwd)
mod=$root/terraform
step=${1:?usage: test/aws.sh validate|plan|apply|check|replan|destroy|leftovers}

offline() { (cd "$mod" && NET=none "$here/tb.sh" "$@"); }
if [ "$step" = validate ]; then
  offline terraform fmt -check -recursive -diff && echo "fmt: clean"
  offline terraform validate -no-color
  exit
fi

[ -f "$root/.env" ] || { echo "copy .env.example to .env and fill it in" >&2; exit 2; }
set -a
# shellcheck source=/dev/null
. "$root/.env"
set +a
: "${AWS_PROFILE:?set in .env}" "${TF_VAR_ssh_cidr:?set in .env}" "${SSH_KEY:?set in .env}"
TF_VAR_ssh_public_key=$(cat "$SSH_KEY.pub")
export TF_VAR_ssh_public_key
region=${TF_VAR_region:-us-east-1}
admin=${TF_VAR_admin_user:-deploy}
project=${TF_VAR_name:-intern-task-app}

env_stream() { # the profile's short-lived credentials plus the TF_VAR_ settings, in env-file form
  aws configure export-credentials --profile "$AWS_PROFILE" --format env-no-export
  env | grep -E '^TF_VAR_'
}
tf() { (cd "$mod" && AWS_ENV_FILE=<(env_stream) "$here/tb.sh" terraform "$@"); }
public_ip() { tf output -raw public_ip; }
instance_actions() { # instance_actions <plan file>: the instance's planned actions, comma-joined
  (cd "$mod" && NET=none "$here/tb.sh" terraform show -json "$1") |
    NET=none "$here/tb.sh" jq -r '.resource_changes[] | select(.address == "aws_instance.app") | .change.actions | join(",")'
}

aws sts get-caller-identity --profile "$AWS_PROFILE" >/dev/null || {
  echo "profile $AWS_PROFILE has no working credentials: aws sso login --profile $AWS_PROFILE" >&2; exit 2; }

case $step in
  plan)
    tf init -input=false -no-color >/dev/null
    tf plan -input=false -no-color -out=aws.tfplan
    ;;
  apply)
    [ -f "$mod/aws.tfplan" ] || { echo "run plan first" >&2; exit 2; }
    tf apply -input=false -no-color aws.tfplan
    rm "$mod/aws.tfplan"
    ;;
  check)
    addr=$(public_ip)
    echo "public_ip: $addr"
    end=$(($(date +%s) + 600))
    until curl -fsS -m 5 -o /dev/null "http://$addr:8080/healthz"; do
      [ "$(date +%s)" -lt "$end" ] || { echo "no answer on :8080/healthz after 10 min" >&2; exit 1; }
      sleep 10
    done
    echo "GET /healthz: $(curl -fsS -m 5 "http://$addr:8080/healthz")"
    echo "GET /: $(curl -fsS -m 5 "http://$addr:8080/")"
    kh=$(mktemp)
    ssh -i "$SSH_KEY" -o IdentitiesOnly=yes -o StrictHostKeyChecking=accept-new -o UserKnownHostsFile="$kh" \
      -o ConnectTimeout=10 "$admin@$addr" \
      'systemctl is-enabled intern-task-app.service; systemctl is-active intern-task-app.service;
       systemctl status --no-pager --lines=0 intern-task-app.service; sudo ufw status verbose;
       cloud-init status --long'
    ;;
  replan)
    tf plan -input=false -no-color -detailed-exitcode -out=replan.tfplan && rc=0 || rc=$?
    acts=$(instance_actions replan.tfplan)
    rm -f "$mod/replan.tfplan"
    echo "plan exit code: $rc (0 = no changes), instance: $acts"
    [ "$acts" = no-op ] || { echo "the instance would change" >&2; exit 1; }
    ;;
  destroy)
    tf destroy -input=false -no-color -auto-approve
    ;;
  leftovers)
    echo "terraform state: $(tf state list | wc -l | tr -d ' ') resources"
    a=(--profile "$AWS_PROFILE" --region "$region" --output text)
    f=(--filters "Name=tag:Project,Values=$project")
    echo "instances not terminated: $(aws ec2 describe-instances "${a[@]}" "${f[@]}" "Name=instance-state-name,Values=pending,running,stopping,stopped,shutting-down" --query 'length(Reservations[].Instances[])')"
    echo "vpcs: $(aws ec2 describe-vpcs "${a[@]}" "${f[@]}" --query 'length(Vpcs)')"
    echo "subnets: $(aws ec2 describe-subnets "${a[@]}" "${f[@]}" --query 'length(Subnets)')"
    echo "security groups: $(aws ec2 describe-security-groups "${a[@]}" "${f[@]}" --query 'length(SecurityGroups)')"
    echo "internet gateways: $(aws ec2 describe-internet-gateways "${a[@]}" "${f[@]}" --query 'length(InternetGateways)')"
    echo "route tables: $(aws ec2 describe-route-tables "${a[@]}" "${f[@]}" --query 'length(RouteTables)')"
    ;;
  *) echo "unknown step $step" >&2; exit 2 ;;
esac
