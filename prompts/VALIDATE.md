# Validate prompt

## Objective

Complete functional and integration acceptance for the candidate release.

## Required context

[Release commands](../RELEASE.md), [installation](../INSTALL.md) and [tool contracts](../TOOLS.md).

## Scope

Check public transports plus the synthetic reference factory, with real client behavior recorded separately.

## Constraints

Use only fixture data. Run integration containers with networking disabled and Compose with the published isolation settings.

## Execution steps

1. Verify the manifest when available. Build the test image and run offline pytest.
2. Run the Node file card test, HTTP binary lab and 90-transfer exercise listed in RELEASE.md. Use [File exchange](FILE-EXCHANGE.md) and [Voice](VOICE.md) for focused follow-ups.
3. In a fresh directory run the Compose smoke for readiness, HTTP authentication, four-tool discovery, fixture call, rotation and recovery. Run the manual sequence separately when validating the installation docs.
4. Inspect fixture stdio discovery through its regression or a local SDK client, and run the offline live-launcher discovery and auth regressions. Check the exact names in TOOLS.md, fixture chat 42 and rejection of unknown chat IDs or aliases.

Run `sh scripts/live-smoke.sh` in the clean source tree and record live configuration, authorization flag availability, opt-in refusal and same-namespace HTTP discovery without live operations.

## Acceptance criteria

Applicable tests pass and each claim has separate evidence for demo, reference, or actual client.

## Failure handling

Keep a redacted first-failure record, narrow the regression with [Repair](REPAIR.md), and rerun the focused and full relevant suites.

## Expected final report

Exact commands, counts and outcomes by transport, skipped coverage, client limitations, and cleanup.
