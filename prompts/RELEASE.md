# Release prompt

## Objective

Prepare a verifiable standalone source candidate and independent audit handoff.

## Required context

[Release verification](../RELEASE.md), [security](../SECURITY.md), [security audit](SECURITY-AUDIT.md), [compliance](COMPLIANCE.md), and [Independent Audit Prompt](../INDEPENDENT_AUDIT_PROMPT.md).

## Scope

Use the candidate source tree and its maintainer packaging process if supplied. Validate a supplied bundle/TAR directly when working from the standalone distribution.

## Constraints

Preserve earlier checkpoints. Export allowlisted source and generated fixtures only. Keep internal refs, deploy state and remotes out of the distribution. Publication requires verified rights and owner authorization. The independent audit follows the release timing specified by the owner.

## Execution steps

1. Set the version and changelog, confirm locks and notices, and verify the internal links and documented commands.
2. Run VALIDATE, SECURITY-AUDIT and COMPLIANCE. Review residual dependency and platform findings.
3. Export twice from identical committed inputs and compare bytes. Verify SHA256SUMS and MANIFEST.sha256, review exact paths, and compare the tagged clean source tree to the TAR. Inspect reachable Git history and scan it alongside release assets. Use a parentless root for an unpublished first release.
4. Prepare versioned source TAR, SHA256SUMS, manifest, release notes and the independent audit handoff. Record exact artifact IDs and publication gates.

For a follow-up release parent the sanitized candidate to the verified public main. Run both clean-room walkthroughs and record external acceptance separately.

## Acceptance criteria

Verified artifacts agree, tests and limitations are recorded, and any publication follows the owner’s authorization and includes the independent audit handoff.

## Failure handling

Stop promotion on a diff, secret match, missing rights or unresolved required check. Rebuild from a corrected commit and preserve the prior candidate.

## Expected final report

Version, artifact hashes, Git commit/tag IDs, reproducibility and test evidence, residual risks and approval state.
