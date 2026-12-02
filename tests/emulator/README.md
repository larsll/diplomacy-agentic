# Orchestration flow tests (AWS Emulator)

These tests run the game state machine end to end, offline and without spend, on
[AWS Emulator](https://docs.aws.amazon.com/emulator/latest/userguide/what-is-service.html), a
local emulator of the AWS APIs. Each test plays one short game and asserts the frames, the game's
META item and the execution path it took. See issue #172 for the background.

```bash
make test.emulator
```

That target downloads the pinned emulator release into `.emulator/` (signature-verified, no
`sudo`), synthesizes the CDK app as namespace `emulator` into `.emulator/cdk.out` (no Docker
needed), and runs `pytest tests/emulator`. The synth step hides your AWS credentials from the CDK
CLI, so the assembly is account-agnostic as in CI; a resolved real account would end up in IAM trust
policies and the emulator's account could not assume those roles. The suite takes about three
minutes. It needs Linux
(x86_64 or arm64) and several GiB of free memory. CI runs it in the `emulator` job of
`.github/workflows/ci.yml` on every push. It is not part of `make test.python` or the
default `pytest` run, and it skips when the emulator or the assembly is missing (under
`make test.emulator` it fails instead).

## What is real and what is scripted

The application is created from the synthesized cloud assembly rather than from fixtures
([app.py](app.py), [assembly.py](assembly.py)):

| Part | In the emulator |
|---|---|
| Game state machine | The synthesized definition, validated and executed as is. |
| IAM | One role per Lambda and for the state machine, with the template's own policies. The emulator enforces them on Step Functions tasks and on SDK calls made inside Lambdas, so a missing grant on those fails the suite. The agent turn Lambdas run a stub, so the grants of the real `agents.harness_bridge` handlers (for example AgentCore invocation) are not exercised. |
| DynamoDB tables, SSM default config | Created from the Data stack template. |
| `FrameWriter`, `BudgetStop`, `ImmobilizedCheck` | Real code: the asset CDK staged, with the template's handler, runtime, timeout and environment. |
| Engine | Real `pydip` engine. The container image is repackaged as the equivalent `python3.14` zip, because the emulator does not run container images. |
| API handlers (`create_game`, `get_game`) | Called in this process with the Api stack's environment. |
| Agent turn Lambdas | Scripted by [turn_stub.py](turn_stub.py), because the emulator does not implement `bedrock-agentcore:InvokeAgentRuntime`. They keep the template's handler names, roles and environment, and write the same response frames through the real frame writer. |

Template references the suite does not know how to resolve raise `UnresolvableError`. When a
template change breaks the suite this way, teach [app.py](app.py) to create (or deliberately
placeholder) the new resource rather than loosening the resolver.

## Writing a scenario

`deploy(scenario)` creates the application on the test's own emulator, and `app.play(config)`
creates a game through `POST /games` with a partial config override, then waits for the execution
to stop. The scenario scripts the agent turns:

```python
run = deploy({"fail": {"ORDERS": ["FRANCE"]}}).play({"timing": {"maxGameTurns": 1}})
assert run.status == "SUCCEEDED"
assert [f["payload"]["stage"] for f in run.frames_of("DEGRADED_EVENT")] == ["ORDERS", "ORDERS"]
```

Supported keys: `notReady`, `fail` (by DEGRADED_EVENT stage), `orders` (by phase and power),
`spendUsdPerOrdersTurn`, `spendUsdPerBuildsTurn` and `corruptMeta`; see the
[turn_stub.py](turn_stub.py) docstring. Keep games short (`maxGameTurns: 1`): the emulator keeps all execution history in memory.

One more key, `startingBoard`, is consumed by the Engine Lambda instead of the turn stub: its
`initialize` action returns that board (`initialize_standard_game()` shape) instead of the 1901
opening, and every other action stays the real engine. Tests use it to reach game-ending states
(a solo victory, an elimination, a last power standing) without playing years of Diplomacy.

## Out of scope

- **Stopping a live execution**: the emulator's `StartExecution` returns only once the execution
  has finished, and the execution is not visible to `DescribeExecution` until then. A manual abort
  therefore runs against a game seeded as `RUNNING` without an execution (the state just after
  `create_game` writes it); that `StopExecution` ends a running execution is not asserted.
- **Throttling retries and task timeouts**: the emulator cannot raise `BedrockThrottlingError`.
  The turn Lambdas retry throttling themselves, so the Retry/Timeout/Catch settings of every
  model-invoking Task are asserted in CDK jest (`cdk/test/application-stage.test.ts`).
- **Handler-written degrades**: the turn stub can only raise, so only the state machine's
  catch-form degrades are reachable. Running the real `agents.harness_bridge` handlers needs a fake
  AgentCore Runtime; that is not worth the effort, and the handlers are covered by the Python
  unit tests in `lib/agents/`.

## Safety and isolation

- Every test starts its own emulator on an OS-assigned port, so tests never share state.
- The `emulator` fixture removes every `AWS_*` variable (credentials, profiles, role ARNs) before
  pointing the SDK at the emulator through `AWS_ENDPOINT_URL`, and asserts that
  `sts:GetCallerIdentity` returns the emulator's account `000000000000` before any other call.
- Telemetry is turned off (`EMULATOR_TELEMETRY=off`).

## Upgrading the emulator

Bump `EMULATOR_VERSION` in the [Makefile](../../Makefile) (versions are listed at
`https://downloads.aws.com/aws-emulator/packages/aws-emulator/LTS/versions.json`) and run
`make test.emulator`. A changed result means either the emulator now matches AWS more closely, or
it regressed; check the
[release notes and fidelity scores](https://github.com/aws/aws-emulator/releases) before you
adjust a test.
