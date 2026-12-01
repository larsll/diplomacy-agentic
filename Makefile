## ----------------------------------------------------------------------------
## The purpose of this Makefile is to help document some of the commonly run
## tasks for AI Diplomacy (see AGENTS.md for the full build/test spec).
## There is no CDK pipeline (single-account, manual `cdk deploy` by design —
## see cdk/lib/application-stage.ts), so this only wraps direct/local commands.
## ----------------------------------------------------------------------------

VENV_PYTHON := .venv/bin/python3

# agents/api/config/orchestration live under lib/ (see pyproject.toml); engine/
# and scripts/ stay at the repo root and need lib/ on the import path too.
export PYTHONPATH := lib

# Optional local config file (gitignored). Copy build.config.example to
# `build.config` to set defaults; command-line values (make namespace=alice)
# always override it. `-include` (not `include`) means a missing file is fine.
-include build.config

# `make deploy namespace=alice retain=true` — see cdk/bin/ai-diplomacy.ts.
# `?=` keeps any value from build.config; these only apply when unset.
namespace ?= dev
retain ?=
webDomainName ?=
externalProviders ?=
hungAfterSeconds ?=
ifneq ($(strip $(retain)),)
retain_arg := -c retain=$(retain)
endif
ifneq ($(strip $(webDomainName)),)
web_domain_arg := -c webDomainName=$(webDomainName)
endif
ifneq ($(strip $(externalProviders)),)
external_providers_arg := -c externalProviders='$(strip $(externalProviders))'
endif
ifneq ($(strip $(hungAfterSeconds)),)
hung_after_arg := -c hungAfterSeconds=$(hungAfterSeconds)
endif
CDK_CONTEXT := -c namespace=$(namespace) $(retain_arg) $(web_domain_arg) $(external_providers_arg) $(hung_after_arg)

## ----------------------------------------------------------------------------
.PHONY: help
help:						## Show this help
	@awk 'BEGIN { \
	    FS = ":.*?## "; \
	    printf "\n\033[1mAI Diplomacy — common Makefile targets\033[0m\n\nUsage: \033[1mmake\033[0m \033[36m<target>\033[0m\n"; \
	  } \
	  /^##@ / { sub(/^##@ /, ""); printf "\n\033[1m%s\033[0m\n", $$0; next } \
	  /^[a-zA-Z_.][a-zA-Z0-9_.-]*:.*## / { \
	    match($$0, /## /); desc = substr($$0, RSTART + 3); \
	    match($$0, /^[a-zA-Z_.][a-zA-Z0-9_.-]*/); target = substr($$0, 1, RLENGTH); \
	    printf "  \033[36m%-24s\033[0m %s\n", target, desc; \
	  }' $(MAKEFILE_LIST)
	@printf "\n"

##@ Install / bootstrap

.PHONY: install install.python install.cdk install.web venv
install: install.python install.cdk install.web	## Install Python + CDK + web dependencies

.venv/.installed: requirements-dev.txt pyproject.toml	# (internal) rebuild venv when deps change
	python3.14 -m venv .venv --prompt ai-diplomacy
	.venv/bin/pip install --quiet -r requirements-dev.txt
	@touch .venv/.installed

venv: .venv/.installed					## Create/refresh the Python virtual environment
install.python: venv					## Alias for `venv`

install.cdk:						## Install CDK (npm) dependencies
	cd cdk && npm install

install.web:						## Install web SPA (npm) dependencies
	cd web && npm install

##@ Docker

.PHONY: docker.login
docker.login:						## Authenticate docker to AWS public ECR (pulls SAM/Lambda base images past anonymous rate limits)
	@if aws sts get-caller-identity --no-cli-pager >/dev/null 2>&1; then \
	    aws ecr-public get-login-password --region us-east-1 --no-cli-pager \
	        | docker login --username AWS --password-stdin public.ecr.aws; \
	else \
	    echo "Skipping docker login to public.ecr.aws: no AWS credentials found" >&2; \
	fi

##@ Build

.PHONY: build build.cdk build.runtime build.web web.env
build: build.cdk build.web				## Type-check the CDK app and build the web SPA

build.cdk:						## Type-check the CDK app (tsc --noEmit)
	cd cdk && npm run build

build.runtime:					## Build the AgentCore Runtime image for linux/arm64
	docker build --platform linux/arm64 --file runtime/diplomacy_turn_agent/Dockerfile --tag diplomacy-turn-runtime:local .

build.web: web.env					## Build the web SPA for production
	cd web && npm run build

web.env:						## (internal) regenerate web/.env.production.local from the deployed Api stack's outputs
	@outputs=$$(aws cloudformation describe-stacks --stack-name AiDiplomacy-Api-$(namespace) \
	    --query "Stacks[0].Outputs" --output json --no-cli-pager) || \
	    { echo "error: could not read AiDiplomacy-Api-$(namespace) outputs — is dev/Api deployed?" >&2; exit 1; }; \
	api_url=$$(echo "$$outputs" | python3 -c "import json,sys; o={x['OutputKey']:x['OutputValue'] for x in json.load(sys.stdin)}; print(o['ApiUrl'].rstrip('/'))"); \
	client_id=$$(echo "$$outputs" | python3 -c "import json,sys; o={x['OutputKey']:x['OutputValue'] for x in json.load(sys.stdin)}; print(o['UserPoolClientId'])"); \
	domain=$$(echo "$$outputs" | python3 -c "import json,sys; o={x['OutputKey']:x['OutputValue'] for x in json.load(sys.stdin)}; print(o['UserPoolDomainUrl'].removeprefix('https://'))"); \
	printf 'VITE_API_BASE_URL=%s\nVITE_COGNITO_DOMAIN=%s\nVITE_COGNITO_CLIENT_ID=%s\n' "$$api_url" "$$domain" "$$client_id" \
	    > web/.env.production.local; \
	echo "wrote web/.env.production.local from AiDiplomacy-Api-$(namespace) outputs"

##@ Test

.PHONY: test test.python test.scripts test.cdk
test: test.python test.scripts test.cdk		## Run all test suites (Python Levels 0-1 + scripts + CDK)

test.python: venv					## Run Level 0-1 Python tests (engine/agents/api/config/orchestration/runtime)
	$(VENV_PYTHON) -m pytest engine/ lib/agents/ lib/api/ lib/config/ lib/orchestration/ runtime/

test.scripts: venv					## Run scripts/ unit tests
	$(VENV_PYTHON) -m pytest scripts/

test.cdk:						## Run CDK jest tests
	cd cdk && npm test

##@ Coverage (reports only, no threshold; output goes to gitignored coverage/ and htmlcov/)

.PHONY: coverage coverage.python coverage.web coverage.cdk
coverage: coverage.python coverage.web coverage.cdk	## Measure coverage for Python, web and CDK

coverage.python: venv					## Python line + branch coverage with missing lines (htmlcov/, coverage.xml)
	$(VENV_PYTHON) -m pytest engine/ lib/agents/ lib/api/ lib/config/ lib/orchestration/ runtime/ scripts/ \
	    --cov --cov-report=term-missing --cov-report=html --cov-report=xml

coverage.web:						## Web (Vitest v8) coverage into web/coverage/
	cd web && npm run coverage

coverage.cdk:						## CDK (jest) coverage into cdk/coverage/
	cd cdk && npm run coverage

##@ AWS Emulator flow tests (see tests/emulator/README.md)

# Pinned so a new emulator release only changes results when bumped deliberately.
EMULATOR_VERSION ?= 1.0.827
EMULATOR_DIR := .emulator
EMULATOR_BIN := $(EMULATOR_DIR)/$(EMULATOR_VERSION)/opt/aws-emulator/bin/aws-emulator

.PHONY: emulator.install emulator.synth test.emulator
emulator.install: $(EMULATOR_BIN)			## Download, verify and unpack the pinned AWS Emulator into .emulator/

$(EMULATOR_BIN):
	scripts/install_aws_emulator.sh $(EMULATOR_VERSION) $(EMULATOR_DIR)

# No $(CDK_CONTEXT): the emulator app must not pick up build.config's domain or external providers.
# AWS credentials are hidden from the CDK CLI: with them it resolves a real account, which then
# appears as a literal in IAM trust policies and cannot be assumed in the emulator's account.
emulator.synth:						## Synth the app (namespace `emulator`, no Docker bundling) into .emulator/cdk.out
	cd cdk && env -u AWS_PROFILE -u AWS_ACCESS_KEY_ID -u AWS_SECRET_ACCESS_KEY -u AWS_SESSION_TOKEN \
	    -u AWS_WEB_IDENTITY_TOKEN_FILE -u AWS_CONTAINER_CREDENTIALS_RELATIVE_URI \
	    -u AWS_CONTAINER_CREDENTIALS_FULL_URI AWS_SHARED_CREDENTIALS_FILE=/dev/null \
	    AWS_CONFIG_FILE=/dev/null AWS_EC2_METADATA_DISABLED=true \
	    npx cdk synth -c namespace=emulator -c bundlePythonDependencies=false \
	    -o ../$(EMULATOR_DIR)/cdk.out --quiet
	-@python3 -m scripts.prune_cdk_out $(EMULATOR_DIR)/cdk.out

test.emulator: venv emulator.install emulator.synth	## Run the orchestration flow tests against AWS Emulator
	AWS_EMULATOR_BIN=$(CURDIR)/$(EMULATOR_BIN) AWS_EMULATOR_CDK_OUT=$(CURDIR)/$(EMULATOR_DIR)/cdk.out \
	    AWS_EMULATOR_REQUIRED=1 $(VENV_PYTHON) -m pytest tests/emulator

##@ Lint / format / type-check

.PHONY: lint lint.python lint.cdk lint.web
lint: lint.python lint.cdk lint.web			## Run all linters

lint.python: venv					## Lint Python with ruff
	$(VENV_PYTHON) -m ruff check .

lint.cdk:						## Lint the CDK app with eslint
	cd cdk && npm run lint

lint.web:						## Lint the web SPA with eslint
	cd web && npm run lint

.PHONY: format format.python format-check.python format.cdk format-check.cdk
format: format.python format.cdk			## Auto-format Python and CDK code

format.python: venv					## Format Python with ruff
	$(VENV_PYTHON) -m ruff format .

format-check.python: venv				## Check Python formatting with ruff
	$(VENV_PYTHON) -m ruff format --check .

format.cdk:						## Format the CDK app with prettier
	cd cdk && npm run format

format-check.cdk:					## Check CDK formatting with prettier
	cd cdk && npm run format:check

.PHONY: typecheck typecheck.python typecheck.cdk
typecheck: typecheck.python typecheck.cdk		## Run static type checkers

typecheck.python: venv					## Type-check Python with mypy
	$(VENV_PYTHON) -m mypy .

typecheck.cdk:						## Type-check the CDK app (tsc --noEmit)
	cd cdk && npm run build

##@ CDK (manual deploy — usage: make deploy namespace=alice retain=true webDomainName=example.com)

.PHONY: synth diff deploy deploy.cdk deploy.web destroy cdk.prune
synth:							## Synth the CDK app for `namespace` (default: dev)
	cd cdk && npx cdk synth $(CDK_CONTEXT)
	-@$(MAKE) --no-print-directory cdk.prune

diff:							## Diff the CDK app against the deployed `namespace`
	cd cdk && npx cdk diff $(CDK_CONTEXT)
	-@$(MAKE) --no-print-directory cdk.prune

# CDK never deletes old asset.<hash> dirs and hashes the whole cdk.out on every synth (cdk-nag
# validation plugin), so a stale cdk.out slows every run. Pruning keeps the current assets (and
# their bundling cache). Failure is non-fatal: it must not abort `make deploy`.
cdk.prune:						## Delete stale assets from cdk/cdk.out, keeping the ones the last synth uses
	python3 -m scripts.prune_cdk_out cdk/cdk.out

deploy: deploy.cdk deploy.web				## Deploy all stacks, then build+upload the web SPA, for `namespace` (default: dev)

deploy.cdk:						## Deploy all stacks for `namespace` (default: dev)
	# --all is broken for this CDK CLI version (nested-Stage stacks aren't matched); use a glob instead.
	cd cdk && npx cdk deploy '$(namespace)/*' $(CDK_CONTEXT)
	-@$(MAKE) --no-print-directory cdk.prune

deploy.web: build.web					## Build and upload the web SPA to the `AiDiplomacy-Web-<namespace>` stack's bucket/distribution
	@bucket=$$(aws cloudformation describe-stacks --stack-name AiDiplomacy-Web-$(namespace) \
	    --query "Stacks[0].Outputs[?OutputKey=='SiteBucketName'].OutputValue" --output text --no-cli-pager); \
	distribution_id=$$(aws cloudformation describe-stacks --stack-name AiDiplomacy-Web-$(namespace) \
	    --query "Stacks[0].Outputs[?OutputKey=='DistributionId'].OutputValue" --output text --no-cli-pager); \
	aws s3 sync web/dist/ s3://$$bucket --delete --no-cli-pager; \
	aws cloudfront create-invalidation --distribution-id $$distribution_id --paths '/*' --no-cli-pager

destroy:						## Destroy all stacks for `namespace` (default: dev)
	cd cdk && npx cdk destroy '$(namespace)/*' $(CDK_CONTEXT)

##@ Local development

.PHONY: local.api local.web local.web-local-api export.animation
local.api: venv						## Run the API Lambda handlers locally (needs Data/Orchestration deployed to `namespace`)
	$(VENV_PYTHON) -m scripts.local_api_server --stage $(namespace)

local.web:						## Run the web SPA locally against the deployed API Gateway
	cd web && npm run dev

local.web-local-api:					## Run the web SPA locally against `local.api` instead of API Gateway
	cd web && npm run dev:local

export.animation: venv					## Export a game's map as an animated WebP — usage: make export.animation gameId=<id> [output=game-animation.webp]
	@test -n "$(gameId)" || { echo "gameId is required: make export.animation gameId=<id>"; exit 1; }
	$(VENV_PYTHON) -m scripts.export_game_frames --stage $(namespace) --game-id $(gameId) --output $(CURDIR)/frames-$(gameId).json
	cd web && npm run export:animation -- --frames $(CURDIR)/frames-$(gameId).json --output $(CURDIR)/$(or $(output),game-animation.webp)

##@ Cleanup

.PHONY: clean
clean:							## Remove the Python venv and installed node_modules/build output
	rm -rf .venv
	rm -rf cdk/node_modules cdk/cdk.out
	rm -rf web/node_modules web/dist

.DEFAULT_GOAL := help
