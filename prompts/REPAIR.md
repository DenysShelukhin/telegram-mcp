# Repair prompt

## Objective

Diagnose and repair a reported runtime, transport or regression failure.

## Required context

[Troubleshooting](../TROUBLESHOOTING.md), [tools](../TOOLS.md), [engineering guide](../docs/ENGINEERING.md) and a redacted symptom.

## Scope

Operate on isolated synthetic sources and state under the current project scope.

## Constraints

Do not reuse production logs, credentials or sessions. Keep security controls enabled and preserve uncertain durable operations.

## Execution steps

1. Record source, transport and exact failure. Distinguish fixture scope, client policy, image build, readiness, token rotation and application behavior.
2. Reproduce with the closest existing fixture or test. Check Compose project, service health and sanitized logs, then narrow with a focused pytest run.
3. Correct the underlying issue using existing code paths. Add a synthetic regression if existing coverage misses the defect.
4. Repeat the original reproduction and applicable full checks in VALIDATE. For ambiguous writes or voice reservations follow the recovery guidance in the engineering guide.

Diagnose authorization state, data ownership and proxy/connector discovery independently using [troubleshooting](../TROUBLESHOOTING.md).

## Acceptance criteria

The original symptom is resolved in a clean reproduction, with a passing focused and applicable broader check.

## Failure handling

If reproducibility depends on a platform permission or unavailable evidence, give the exact observation and a sample-safe way to verify it. Preserve unconfirmed outcomes.

## Expected final report

Root cause or narrowest confirmed boundary, changes, commands, tests and remaining blocker.
