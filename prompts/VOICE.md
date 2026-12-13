# Voice prompt

## Objective

Validate the voice workflow under a fake provider with zero external spend.

## Required context

[Engineering guide](../docs/ENGINEERING.md), tests/test_conversation_voice.py, tests/test_transcription.py and tests/test_voice_search.py.

## Scope

Use generated voice fixtures, injected adapters and providers in the reference suite.

## Constraints

Keep credentials unset and networking disabled. Never use a real recording or request a paid transcript. The synthetic profile has no voice tools. The operator profile requires explicit separate approval and configuration for provider use.

## Execution steps

1. Build the test image and run the focused voice modules using the pytest pattern in [troubleshooting](../TROUBLESHOOTING.md).
2. Verify metadata-only discovery, disabled implicit transcription, pending polling and completed-cache reuse. Check audio binding and provider call counts for a repeated request.
3. Exercise durable job restart and expiry, account separation, budget denial and ambiguous provider outcomes. Inspect reservations in temporary state using synthetic data.
4. Record hands-free reference behavior separately from any client confirmation or export permission.

For a live workflow without separate spending authorization leave the provider key absent and the approved budget at zero. The mock-provider workflow remains useful.

## Acceptance criteria

The applicable regression passes with no real provider calls, no duplicate simulated charges, and no cross-account reuse.

## Failure handling

On budget exhaustion or an uncertain prior reservation, preserve state and report the outcome. Avoid raising limits or clearing state to force a second request.

## Expected final report

Focused counts, job states, cache and budget evidence, client gates and external spend.
