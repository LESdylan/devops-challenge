#!/usr/bin/env bash
# Apply the module to moto, make a CHANGE (app, tag, revision), and exit 1 unless the instance's
# planned actions equal EXPECT. VARIANT: module, default, replace_on_change, no_trigger. APPLY=1.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
repo=$(cd "$here/../.." && pwd)
mod=$repo/intern-task-terraform/terraform
MOTO_IMAGE=motoserver/moto:5.2.6@sha256:344e076f31ad1f5ff1ec4492f741e7d42911d1c7a1ef9b1590f56c340b968513
MOTO=intern-task-moto
VARIANT=${VARIANT:-module}
CHANGE=${CHANGE:-app tag}
EXPECT=${EXPECT:-}
[ -d "$mod/.terraform" ] || { echo "run terraform init in $mod first (make init)" >&2; exit 2; }

c=$(mktemp -d)
mkdir -p "$c/intern-task-app/app" "$c/intern-task-terraform/terraform"
cp "$repo/intern-task-app/Dockerfile" "$c/intern-task-app/"
cp "$repo/intern-task-app/app/app.py" "$c/intern-task-app/app/"
m=$c/intern-task-terraform/terraform
cp "$mod"/*.tf "$mod/.terraform.lock.hcl" "$m/"
cp -R "$mod/files" "$m/"
ln -s "$mod/.terraform" "$m/.terraform"
cat > "$m/moto_override.tf" <<'EOF'
provider "aws" {
  access_key = "test"
  secret_key = "test"
  endpoints {
    ec2 = "http://127.0.0.1:5000"
    sts = "http://127.0.0.1:5000"
  }
}
EOF
# moto's RunInstances wants a volume size in the root mapping (EC2 reads it from the AMI's snapshot).
python3 -I -c '
import re, sys
blocks = re.findall(r"\n  root_block_device \{\n(.*?)\n  \}\n", open(sys.argv[1]).read(), re.S)
assert len(blocks) == 1, f"expected one root_block_device block, found {len(blocks)}"
print("resource \"aws_instance\" \"app\" {\n  root_block_device {\n" + blocks[0] + "\n    volume_size = 8\n  }\n}")
' "$m/compute.tf" >> "$m/moto_override.tf"

edit() { # edit <file> <old> <new>: replace once, fail if old is absent
  python3 -I -c '
import pathlib, sys
p = pathlib.Path(sys.argv[1]); s = p.read_text()
assert sys.argv[2] in s, f"{sys.argv[2]!r} not in {sys.argv[1]}"
p.write_text(s.replace(sys.argv[2], sys.argv[3], 1))' "$@"
}
drop_line() { grep -v -E "$1" "$m/compute.tf" > "$m/compute.tf.new" && mv "$m/compute.tf.new" "$m/compute.tf"; }
case $VARIANT in
  module) ;;
  default) drop_line 'ignore_changes += \[user_data\]' ;;
  replace_on_change)
    drop_line 'ignore_changes += \[user_data\]'
    edit "$m/compute.tf" '  user_data              = local.user_data
' '  user_data              = local.user_data
  user_data_replace_on_change = true
' ;;
  no_trigger) drop_line 'replace_triggered_by = ' ;;
  *) echo "unknown VARIANT $VARIANT" >&2; exit 2 ;;
esac
echo "variant: $VARIANT"
grep -n -E 'ignore_changes|replace_on_change|replace_triggered_by' "$m/compute.tf" | sed 's/^/  compute.tf:/' || echo "  compute.tf: no lifecycle replacement settings"

docker rm -f "$MOTO" >/dev/null 2>&1 || true
trap 'docker rm -f "$MOTO" >/dev/null 2>&1 || true' EXIT
# moto knows only its own sample AMIs; seed it with the module's default one.
cat > "$c/amis.json" <<'EOF'
[{"ami_id": "ami-02a9cdd4e98bc3c78", "state": "available", "public": true, "owner_id": "099720109477",
  "image_location": "amazon/ubuntu", "sriov": "simple", "root_device_type": "ebs",
  "root_device_name": "/dev/sda1", "description": "Canonical, Ubuntu, 24.04, amd64 noble image",
  "image_type": "machine", "platform": null, "architecture": "x86_64",
  "name": "ubuntu/images/hvm-ssd-gp3/ubuntu-noble-24.04-amd64-server-20261017",
  "virtualization_type": "hvm", "hypervisor": "xen"}]
EOF
# No published port: the toolbox joins moto's network namespace and reaches it on 127.0.0.1:5000.
docker run -d --name "$MOTO" -e MOTO_AMIS_PATH=/seed/amis.json -v "$c/amis.json:/seed/amis.json:ro" "$MOTO_IMAGE" >/dev/null
tf() { (cd "$m" && NET="container:$MOTO" TB_MOUNT=$c "$here/tb.sh" terraform "$@"); }
jqc() { (cd "$m" && NET=none TB_MOUNT=$c "$here/tb.sh" jq -r "$@" </dev/null); }
vars=(-var ssh_cidr=203.0.113.7/32 -var "ssh_public_key=ssh-ed25519 AAAAC3NzaC1lZDI1NTE5AAAAIBo2NY6NWbvA7FpQmMd4v2pXfivep4y+0yrjLbTSrfqN test")
for _ in $(seq 30); do docker exec "$MOTO" python3 -c 'import urllib.request; urllib.request.urlopen("http://127.0.0.1:5000/moto-api/")' >/dev/null 2>&1 && break; sleep 1; done

actions() { # actions <label>: plan to a file, print every resource that is not a no-op
  tf plan -no-color -input=false -lock=false -out=zz.tfplan "${vars[@]}" > "$m/zz.plan.txt" 2>&1 || { cat "$m/zz.plan.txt"; exit 1; }
  echo "== plan $1: $(grep -E '^(Plan:|No changes)' "$m/zz.plan.txt")"
  tf show -json zz.tfplan > "$m/zz.plan.json"
  jqc '.resource_changes[] | select(.change.actions != ["no-op"]) | "  \(.address): \(.change.actions | join(","))"' zz.plan.json
  inst=$(jqc '.resource_changes[] | select(.address == "aws_instance.app") | .change.actions | join(",")' zz.plan.json)
  echo "  instance: $inst"
  grep -E '# aws_instance.app (must be replaced|will be updated in-place)|forces replacement' "$m/zz.plan.txt" | sed 's/^/  | /' || true
}

tf apply -no-color -input=false -lock=false -auto-approve "${vars[@]}" > "$m/zz.apply.txt" 2>&1 || { tail -40 "$m/zz.apply.txt"; exit 1; }
echo "apply: $(grep -E '^Apply complete' "$m/zz.apply.txt")"
echo "outputs: app_port=$(tf output -raw app_port) public_ip=$(tf output -raw public_ip)"
actions "right after apply"

for ch in $CHANGE; do
  case $ch in
    app) edit "$c/intern-task-app/app/app.py" 'hello from intern-task' 'hello again from intern-task' ;;
    tag) edit "$m/network.tf" '    Name = var.name
' '    Name  = var.name
    Owner = "platform"
' ;; # the first Name = var.name in network.tf is the VPC's
    revision) vars+=(-var bootstrap_revision=2) ;;
    *) echo "unknown CHANGE $ch" >&2; exit 2 ;;
  esac
done
echo "changed: $CHANGE"
actions "after the change"
if [ -n "${APPLY:-}" ]; then
  rc=0
  (cd "$m" && NET="container:$MOTO" TB_MOUNT=$c "$here/tb.sh" env TF_LOG=DEBUG terraform apply -no-color -input=false -lock=false zz.tfplan) > "$m/zz.apply2.txt" 2>&1 || rc=$?
  echo "apply of that plan: exit $rc"
  echo "EC2 calls that change the instance, in order:"
  grep -oE 'Action=(RunInstances|TerminateInstances|StopInstances|StartInstances|ModifyInstanceAttribute)&' "$m/zz.apply2.txt" \
    | sed -E 's/^Action=(.*)&$/  \1/' | uniq -c || true
  grep -oE 'api error [A-Za-z.]+: [^"]*' "$m/zz.apply2.txt" | sort -u | sed 's/^/  moto: /' || true
fi
echo "logs: $m"
if [ -n "$EXPECT" ]; then
  if [ "$inst" = "$EXPECT" ]; then echo "instance actions: $inst (expected $EXPECT)"
  else echo "instance actions: $inst, expected $EXPECT"; exit 1; fi
fi
