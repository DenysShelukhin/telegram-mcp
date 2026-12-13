# Update prompt

## Objective

Update the requested source or dependency with reproducible inputs and migration checks.

## Required context

[Contributing](../CONTRIBUTING.md), [engineering guide](../docs/ENGINEERING.md), changelog, pinned toolchain and dependency inventory.

## Scope

Use a feature branch or disposable checkout. Limit updates to the requested source, SDK, dependencies or state migrations.

## Constraints

Keep previous candidate artifacts and backups. Review pin and schema changes before generating release assets. Preserve the research boundary.

## Execution steps

1. Record the baseline version and test results. Verify upstream changes and, for MCP SDK updates, supported transport versions and response content types.
2. Apply the targeted change. Keep pyproject.toml and uv.lock consistent, update builder hashes or image pins when applicable and update the changelog.
3. Test schema compatibility using generated legacy and current state. For the demo, confirm rollback in a fresh extraction or restore a trusted same-version backup.
4. Rebuild, refresh inventory, triage advisories, and run VALIDATE and focused file or voice tests if their interfaces changed.

Before a personal runtime upgrade stop the owning stdio/HTTP processes and take a protected snapshot. Test recovery and preserve the previous image and config until client acceptance passes.

## Acceptance criteria

Expected pins resolve, affected compatibility tests pass, and rollback has test evidence.

## Failure handling

If upstream is unavailable, do not loosen integrity checks. On migration failure keep the older target and fixture backup available, and report the affected schema.

## Expected final report

Baseline and target versions, dependency or schema changes, regression and rollback results.
