# Copilot instructions

This repo's full build, test, and workflow guidance lives in [AGENTS.md](../AGENTS.md) — read it
before making any change. The points below are repeated here because they're easy to miss.

- Never modify `.github/workflows/`, repository settings, branch protection, or the `prod` namespace
  in `cdk/lib/pipeline-stack.ts` without explicit human approval.
- `pydip` is the sole authority for Diplomacy order legality and adjudication; never delegate
  either to an LLM.
- Extract messages and orders through forced tool use; never parse them from free text.
- Never commit credentials, account identifiers, secrets, or generated local environment files.
- Never commit directly to `main`; do the work on a new branch and open a pull request.
- Run the tests named by the task's acceptance criteria, review the diff against
  `docs/checklists/code-review.md`, and summarize validation results in the pull request
  description before considering work done.

## Codespaces and the coding agent environment

- `.devcontainer/` works in GitHub Codespaces. Real AWS access is optional: configure
  `AWS_ACCESS_KEY_ID` and `AWS_SECRET_ACCESS_KEY` as Codespaces secrets and `AWS_ROLE_ARN` as a
  Codespaces variable (not a secret; it isn't sensitive) to get a working `AWS_PROFILE=ai-diplomacy`
  (see `docs/iam/README.md`); without them, everything except live AWS calls (deploys, smoke games)
  still works.
- The async Copilot coding agent prepares its environment via
  `.github/workflows/copilot-setup-steps.yml`, which gets optional read/diagnostic access to the
  `AiDiplomacy-AgenticDeveloper` role via GitHub's OIDC identity provider (no static keys/secrets
  involved — just an `AWS_ROLE_ARN` variable; see `docs/iam/README.md`). Never use that access to
  run `cdk deploy`, `cdk destroy`, or other mutating AWS commands autonomously.

