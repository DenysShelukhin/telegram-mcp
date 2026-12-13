# Backup and restore prompt

## Objective

Exercise recovery of local synthetic state and its private HTTP token.

## Required context

[Configuration](../CONFIGURATION.md), [installation](../INSTALL.md) and scripts/state.sh.

## Scope

Use one source extraction and one fresh destination at the same candidate version, with a matching UID/GID.

## Constraints

Backups contain a local credential. Keep them private and restore a trusted local archive only. Stop the synthetic source stack as part of backup.

## Execution steps

1. Start a fresh synthetic stack and add a generated fixture marker under .local/state. Run `sh scripts/state.sh backup ../fixture-state.tar` per CONFIGURATION.md.
2. Confirm backup mode 600 and record `sha256sum ../fixture-state.tar` locally. In a separate clean extraction of the same build verify the digest and run `sh scripts/state.sh restore ../fixture-state.tar`.
3. Compare the marker and validate permissions and ownership without printing token values. Run the manual readiness and discovery checks.
4. Run the Compose smoke for the automated rotation/restore cycle and clean up disposable state as authorized.

For a live deployment stop every owner of the TDLib database before a protected state snapshot. The demo backup helper is fixture-specific. Follow [live recovery](../docs/ENGINEERING.md#live-operations-and-recovery).

## Acceptance criteria

Trusted backup restores the synthetic marker and authenticated readiness. Both directory isolation and secret permissions are verified.

## Failure handling

Keep the original backup intact on validation failure. Inspect checksum, candidate version, UID/GID and destination cleanliness. Regenerate demo state when recovery is unnecessary.

## Expected final report

Backup and restore versions, integrity and permission checks, discovery and cleanup.
