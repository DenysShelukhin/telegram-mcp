# Build prompt

## Objective

Build the pinned test and runtime images from the supplied source.

## Required context

[Installation](../INSTALL.md), Dockerfile, pyproject.toml, uv.lock and build.lock.

## Scope

Use a fresh Linux amd64 checkout or verified archive and the local Docker daemon authorized for the evaluation.

## Constraints

Keep base digests, Debian package pins and hashed build wheels. Build-time package downloads are expected. Use offline test execution.

## Execution steps

1. Record `uname -sm`, `python3 --version`, `docker version`, `docker buildx version`, `docker compose version` and `node --version` if running the UI test. Check disk space and verify the expected manifest when supplied.
2. Run `uv lock --check` with the Dockerfile’s uv version. Build using `docker build --target test -t local-mcp:test .` and `docker build --target runtime -t local-mcp:runtime .`.
3. Confirm the offline pytest layer and capture whether layers were cached. Compare a generated inventory as described in [release verification](../RELEASE.md).

For the personal workflow, record whether the agent can actually reach the user’s Linux host and Docker daemon before requesting access.

## Acceptance criteria

Both targets build from pinned inputs, pytest succeeds and inventory matches or the change is reviewed.

## Failure handling

Capture the failing command and first useful error. Check daemon access, platform and registry availability. Report unavailable pins before changing any version.

## Expected final report

Source revision, tool versions, image IDs, cache status, dependency checks and unresolved build failures.
