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

# Locally, docs/iam/setup-agentic-developer.sh writes the scoped ai-diplomacy profile into
# ~/.aws-ai-diplomacy, which devcontainer.json bind-mounts to ~/.aws. That host directory
# doesn't exist in Codespaces, so build the same base-user + assumed-role profile pair from
# Codespaces secrets/variables instead (repo Settings > Secrets and variables > Codespaces:
# AWS_ACCESS_KEY_ID + AWS_SECRET_ACCESS_KEY secrets, AWS_ROLE_ARN variable). No-op if those
# aren't configured or the profile already exists (e.g. from the bind mount). See docs/iam/README.md.
AWS_CREDENTIALS_FILE="${HOME}/.aws/credentials"
AWS_CONFIG_FILE_PATH="${HOME}/.aws/config"
if [ -n "${CODESPACES:-}" ] && [ -n "${AWS_ACCESS_KEY_ID:-}" ] && [ -n "${AWS_SECRET_ACCESS_KEY:-}" ] \
  && [ -n "${AWS_ROLE_ARN:-}" ] && ! grep -q '^\[ai-diplomacy-base\]' "${AWS_CREDENTIALS_FILE}" 2>/dev/null; then
  echo "Configuring AWS profile 'ai-diplomacy' from Codespaces secrets"
  mkdir -p "${HOME}/.aws"
  {
    echo ""
    echo "[ai-diplomacy-base]"
    echo "aws_access_key_id = ${AWS_ACCESS_KEY_ID}"
    echo "aws_secret_access_key = ${AWS_SECRET_ACCESS_KEY}"
  } >>"${AWS_CREDENTIALS_FILE}"
  {
    echo ""
    echo "[profile ai-diplomacy]"
    echo "role_arn = ${AWS_ROLE_ARN}"
    echo "source_profile = ai-diplomacy-base"
    echo "region = ${AWS_REGION:-eu-central-1}"
  } >>"${AWS_CONFIG_FILE_PATH}"
  # Unset so nothing downstream (including this script's own docker login below) uses the
  # raw base-user key directly instead of going through AWS_PROFILE=ai-diplomacy.
  unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY
fi

# Authenticate docker to AWS public ECR (public.ecr.aws) so pulling the SAM/Lambda base
# images used for bundling isn't limited to anonymous-pull rate limits.
if aws sts get-caller-identity --no-cli-pager >/dev/null 2>&1; then
  aws ecr-public get-login-password --region us-east-1 --no-cli-pager \
    | docker login --username AWS --password-stdin public.ecr.aws
else
  echo "Skipping docker login to public.ecr.aws: no AWS credentials found" >&2
fi
