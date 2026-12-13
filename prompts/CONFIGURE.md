# Configure prompt

## Objective

Create the minimum local research configuration and validate its authentication boundary.

## Required context

[Configuration](../CONFIGURATION.md), .env.example, compose.yaml and [tool contracts](../TOOLS.md).

## Scope

Create state for this synthetic project only. The personal and test labels map to generated records.

## Constraints

Keep .local and .env private. Keep tokens out of CLI output, client examples, Git and reports. For a permitted operator deployment, use [the live guide](../docs/LIVE-OPERATION.md) and let the operator create secret files and handle interactive login outside the evaluation.

## Execution steps

1. In a fresh extraction run `python3 scripts/init.py`. Verify the UID/GID, secret directory mode 700 and token mode 600 by checking metadata.
2. Run `docker compose config -q` and inspect the Compose settings for read-only runtime, dropped capabilities, no network and loopback readiness.
3. Validate both synthetic aliases and rejection of other aliases. Use [Validate](VALIDATE.md) for transport checks.
4. When rotating a project under your control, run `python3 scripts/init.py rotate`, restart its service and repeat authentication checks before accepting the rotation.

The live initializer keeps private Compose paths and sensitive material separate. Use [LIVE-SETUP](LIVE-SETUP.md) and never paste contents of credential files into a conversation.

## Acceptance criteria

Local configuration initializes privately, only the intended aliases work, and HTTP requires the local token.

## Failure handling

Use a fresh directory if unexpected state exists. If rotating after a compromise, stop the affected stack and verify recovery with newly generated credentials.

## Expected final report

Selected profile, checked settings and permissions, authentication outcome and credential handling.
