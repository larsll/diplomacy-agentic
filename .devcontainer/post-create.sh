#!/usr/bin/env bash
# Runs once after the devcontainer is created. Idempotent so it is also safe on rebuild.
set -euo pipefail

cd "$(dirname "${BASH_SOURCE[0]}")/.."

# VS Code forwards docker credential requests to the host's credential helper, which fails
# here (e.g. Windows hosts using docker-credential-wincred). Use a container-local docker
# config so `docker login`/pull auth works the same in and outside the devcontainer.
DOCKER_CONFIG="${HOME}/.docker-devcontainer"
mkdir -p "${DOCKER_CONFIG}"
[ -f "${DOCKER_CONFIG}/config.json" ] || echo '{}' >"${DOCKER_CONFIG}/config.json"
export DOCKER_CONFIG

python3.14 -m venv .venv
# shellcheck disable=SC1091
source .venv/bin/activate
pip install --upgrade pip
pip install -r requirements-dev.txt

npm install --prefix cdk
npm install -g aws-cdk@^2.1139.0

# Authenticate docker to AWS public ECR (public.ecr.aws) so pulling the SAM/Lambda base
# images used for bundling isn't limited to anonymous-pull rate limits.
if aws sts get-caller-identity --no-cli-pager >/dev/null 2>&1; then
  aws ecr-public get-login-password --region us-east-1 --no-cli-pager \
    | docker login --username AWS --password-stdin public.ecr.aws
else
  echo "Skipping docker login to public.ecr.aws: no AWS credentials found" >&2
fi
