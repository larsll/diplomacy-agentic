#!/usr/bin/env bash
# Provisions the AgenticDeveloperPermissions policy (deploy + full access to what it
# deploys) and attaches it both to an IAM user (for local/human use, via a long-lived
# access key) and an IAM role assumable only via GitHub Actions OIDC (for the Copilot
# coding agent). Writes a local AWS CLI profile for the user.
#
# Run this ONCE, manually, with your own elevated AWS credentials (not an agent's sandbox
# role) -- it creates IAM entities and long-lived access keys. Safe to re-run: existing
# role/user/policies are updated in place; an existing access key is left untouched.
#
# Usage: docs/iam/setup-agentic-developer.sh
set -euo pipefail

QUALIFIER="${QUALIFIER:-aidiplo}"
REGION="${REGION:-eu-central-1}"
ROLE_NAME="${ROLE_NAME:-AiDiplomacy-AgenticDeveloper}"
USER_NAME="${USER_NAME:-AiDiplomacy-AgenticDeveloper}"
TOOLKIT_STACK_NAME="${TOOLKIT_STACK_NAME:-CDKToolkit-AiDiplomacy}"
PROFILE_NAME="${PROFILE_NAME:-ai-diplomacy}"
POLICY_NAME="${POLICY_NAME:-AiDiplomacy-AgenticDeveloperPermissions}"
GITHUB_REPO="${GITHUB_REPO:-larsll/diplomacy-agentic}"
# This repo's OIDC tokens use GitHub's immutable subject-claim format (repo:OWNER@OWNER_ID/
# REPO@REPO_ID:...), not the plain-name format -- confirmed via a temporary token-decoding
# step in copilot-setup-steps.yml. Override if the repo is ever renamed/transferred.
GITHUB_OWNER_ID="${GITHUB_OWNER_ID:-59617571}"
GITHUB_REPO_ID="${GITHUB_REPO_ID:-1347645897}"
GITHUB_OIDC_URL="token.actions.githubusercontent.com"

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
WORK_DIR="$(mktemp -d)"
trap 'rm -rf "${WORK_DIR}"' EXIT

ACCOUNT_ID="$(aws sts get-caller-identity --query Account --output text --no-cli-pager)"
echo "Account: ${ACCOUNT_ID}  Region: ${REGION}  Qualifier: ${QUALIFIER}"

# echo "==> Bootstrapping CDK (qualifier=${QUALIFIER})"
#(
#  cd "${REPO_ROOT}/cdk"
#  npx cdk bootstrap "aws://${ACCOUNT_ID}/${REGION}" \
#    --qualifier "${QUALIFIER}" \
#    --toolkit-stack-name "${TOOLKIT_STACK_NAME}"
#)

ROLE_ARN="arn:aws:iam::${ACCOUNT_ID}:role/${ROLE_NAME}"
OIDC_PROVIDER_ARN="arn:aws:iam::${ACCOUNT_ID}:oidc-provider/${GITHUB_OIDC_URL}"

echo "==> Creating/updating GitHub Actions OIDC identity provider"
if ! aws iam get-open-id-connect-provider --open-id-connect-provider-arn "${OIDC_PROVIDER_ARN}" --no-cli-pager >/dev/null 2>&1; then
  # Thumbprint is no longer validated by AWS for this well-known provider, but the API still
  # requires a value; GitHub's own docs use this one.
  aws iam create-open-id-connect-provider \
    --url "https://${GITHUB_OIDC_URL}" \
    --client-id-list "sts.amazonaws.com" \
    --thumbprint-list "6938fd4d98bab03faadb97b34396831e3780aea1" --no-cli-pager
fi

echo "==> Rendering permissions policy"
PERMISSIONS_POLICY="${WORK_DIR}/agentic-developer-policy.json"
sed \
  -e "s/ACCOUNT_ID/${ACCOUNT_ID}/g" \
  -e "s/QUALIFIER/${QUALIFIER}/g" \
  -e "s/eu-central-1/${REGION}/g" \
  "${SCRIPT_DIR}/agentic-developer-policy.json" >"${PERMISSIONS_POLICY}"

# Only the OIDC federation (the Copilot coding agent's GitHub Actions job) assumes this
# role; the human user gets the same managed policy attached directly instead (see below).
TRUST_POLICY="${WORK_DIR}/trust-policy.json"
cat >"${TRUST_POLICY}" <<EOF
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": { "Federated": "${OIDC_PROVIDER_ARN}" },
      "Action": "sts:AssumeRoleWithWebIdentity",
      "Condition": {
        "StringEquals": { "${GITHUB_OIDC_URL}:aud": "sts.amazonaws.com" },
        "StringLike": { "${GITHUB_OIDC_URL}:sub": "repo:${GITHUB_REPO%%/*}@${GITHUB_OWNER_ID}/${GITHUB_REPO#*/}@${GITHUB_REPO_ID}:*" }
      }
    }
  ]
}
EOF

echo "==> Creating/updating managed policy ${POLICY_NAME}"
POLICY_ARN="arn:aws:iam::${ACCOUNT_ID}:policy/${POLICY_NAME}"
if aws iam get-policy --policy-arn "${POLICY_ARN}" --no-cli-pager >/dev/null 2>&1; then
  # A policy keeps at most 5 versions; prune the oldest non-default one before adding another.
  VERSION_COUNT="$(aws iam list-policy-versions --policy-arn "${POLICY_ARN}" --query 'length(Versions)' --output text --no-cli-pager)"
  if [[ "${VERSION_COUNT}" -ge 5 ]]; then
    OLDEST_VERSION="$(aws iam list-policy-versions --policy-arn "${POLICY_ARN}" \
      --query 'Versions[?IsDefaultVersion==`false`]|sort_by(@, &CreateDate)[0].VersionId' --output text --no-cli-pager)"
    aws iam delete-policy-version --policy-arn "${POLICY_ARN}" --version-id "${OLDEST_VERSION}" --no-cli-pager
  fi
  aws iam create-policy-version --policy-arn "${POLICY_ARN}" \
    --policy-document "file://${PERMISSIONS_POLICY}" --set-as-default --no-cli-pager
else
  aws iam create-policy --policy-name "${POLICY_NAME}" \
    --policy-document "file://${PERMISSIONS_POLICY}" \
    --description "Deploys and administers the ai-diplomacy CDK stacks; scoped to their resources only." --no-cli-pager
fi

echo "==> Creating/updating user ${USER_NAME}"
if ! aws iam get-user --user-name "${USER_NAME}" --no-cli-pager >/dev/null 2>&1; then
  aws iam create-user --user-name "${USER_NAME}" --no-cli-pager
  aws iam wait user-exists --user-name "${USER_NAME}" --no-cli-pager
fi
# Superseded by the managed policy above; harmless no-op once it no longer exists.
aws iam delete-user-policy --user-name "${USER_NAME}" --policy-name "AgenticDeveloperPermissions" --no-cli-pager 2>/dev/null || true
aws iam attach-user-policy --user-name "${USER_NAME}" --policy-arn "${POLICY_ARN}" --no-cli-pager

echo "==> Creating/updating role ${ROLE_NAME}"
if aws iam get-role --role-name "${ROLE_NAME}" --no-cli-pager >/dev/null 2>&1; then
  aws iam update-assume-role-policy --role-name "${ROLE_NAME}" --policy-document "file://${TRUST_POLICY}" --no-cli-pager
else
  # Retry: the OIDC provider created above can take a moment to become a valid
  # trust-policy principal.
  for attempt in 1 2 3 4 5; do
    if aws iam create-role --role-name "${ROLE_NAME}" \
      --assume-role-policy-document "file://${TRUST_POLICY}" \
      --description "Deploys and administers the ai-diplomacy CDK stacks; scoped to their resources only." --no-cli-pager; then
      break
    fi
    if [[ "${attempt}" -eq 5 ]]; then
      echo "Failed to create role ${ROLE_NAME} after ${attempt} attempts" >&2
      exit 1
    fi
    echo "Principal not yet visible to IAM; retrying in 5s (attempt ${attempt}/5)..."
    sleep 5
  done
fi
# Superseded by the managed policy above; harmless no-op once it no longer exists.
aws iam delete-role-policy --role-name "${ROLE_NAME}" --policy-name "AgenticDeveloperPermissions" --no-cli-pager 2>/dev/null || true
aws iam attach-role-policy --role-name "${ROLE_NAME}" --policy-arn "${POLICY_ARN}" --no-cli-pager

# One profile, no role assumption: the user's access key already carries
# AgenticDeveloperPermissions directly (put-user-policy above).
AWS_DIR="${AWS_DIR:-${HOME}/.aws-ai-diplomacy}"
AWS_CREDENTIALS_FILE="${AWS_DIR}/credentials"
AWS_CONFIG_FILE_PATH="${AWS_DIR}/config"

if grep -q "^\[${PROFILE_NAME}\]" "${AWS_CREDENTIALS_FILE}" 2>/dev/null; then
  echo "==> Profile [${PROFILE_NAME}] already exists in ${AWS_CREDENTIALS_FILE}; leaving its access key untouched."
else
  EXISTING_KEY_COUNT="$(aws iam list-access-keys --user-name "${USER_NAME}" --query 'length(AccessKeyMetadata)' --output text --no-cli-pager)"
  if [[ "${EXISTING_KEY_COUNT}" -ge 2 ]]; then
    echo "User ${USER_NAME} already has 2 access keys but none are configured locally." >&2
    echo "Delete one manually (aws iam delete-access-key) before re-running, or add the existing key to ${AWS_CREDENTIALS_FILE} by hand." >&2
    exit 1
  fi
  echo "==> Creating access key for ${USER_NAME}"
  read -r ACCESS_KEY_ID SECRET_ACCESS_KEY <<<"$(aws iam create-access-key --user-name "${USER_NAME}" \
    --query 'AccessKey.[AccessKeyId,SecretAccessKey]' --output text --no-cli-pager)"

  mkdir -p "${AWS_DIR}"
  touch "${AWS_CREDENTIALS_FILE}" "${AWS_CONFIG_FILE_PATH}"
  {
    echo ""
    echo "[${PROFILE_NAME}]"
    echo "aws_access_key_id = ${ACCESS_KEY_ID}"
    echo "aws_secret_access_key = ${SECRET_ACCESS_KEY}"
  } >>"${AWS_CREDENTIALS_FILE}"
fi

if ! grep -q "^\[profile ${PROFILE_NAME}\]" "${AWS_CONFIG_FILE_PATH}" 2>/dev/null; then
  {
    echo ""
    echo "[profile ${PROFILE_NAME}]"
    echo "region = ${REGION}"
  } >>"${AWS_CONFIG_FILE_PATH}"
fi

echo "==> Verifying"
export AWS_CONFIG_FILE="${AWS_CONFIG_FILE_PATH}" AWS_SHARED_CREDENTIALS_FILE="${AWS_CREDENTIALS_FILE}"
for attempt in 1 2 3 4 5 6; do
  if aws sts get-caller-identity --profile "${PROFILE_NAME}" --no-cli-pager; then
    break
  fi
  if [[ "${attempt}" -eq 6 ]]; then
    echo "Access key/role not usable after ${attempt} attempts" >&2
    exit 1
  fi
  echo "Newly created access key not yet propagated; retrying in 5s (attempt ${attempt}/6)..."
  sleep 5
done

echo
echo "Done. Profile written to ${AWS_DIR} (NOT your default ~/.aws) -- this is the directory"
echo "bind-mounted into the devcontainer at ~/.aws. Use it with:"
echo "  AWS_CONFIG_FILE=${AWS_CONFIG_FILE_PATH} AWS_SHARED_CREDENTIALS_FILE=${AWS_CREDENTIALS_FILE} AWS_PROFILE=${PROFILE_NAME} aws sts get-caller-identity"
