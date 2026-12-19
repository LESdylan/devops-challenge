#!/usr/bin/env bash
# Run a command in the toolbox image from the current directory, with the repo mounted at its path.
# Options: NET (default bridge), TB_MOUNT, AWS_ENV_FILE (real credentials, else fake keys).
set -euo pipefail
repo=$(cd "$(dirname "$0")/../.." && pwd)
mounts=(-v "$repo:$repo")
[ -z "${TB_MOUNT:-}" ] || mounts+=(-v "$TB_MOUNT:$TB_MOUNT")
if [ -n "${AWS_ENV_FILE:-}" ]; then
  creds=(--env-file "$AWS_ENV_FILE")
else
  creds=(-e AWS_ACCESS_KEY_ID=fake -e AWS_SECRET_ACCESS_KEY=fake -e AWS_DEFAULT_REGION=us-east-1)
fi
exec docker run --rm -i "${mounts[@]}" -w "$PWD" -u "$(id -u):$(id -g)" -e HOME=/tmp \
  "${creds[@]}" -e TF_IN_AUTOMATION=1 -e CHECKPOINT_DISABLE=1 --network "${NET:-bridge}" \
  intern-task-terraform-toolbox "$@"
