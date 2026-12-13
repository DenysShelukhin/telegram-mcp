# Live setup prompt

## Objective

Prepare and validate a personal operator-profile deployment on the user’s own host.

## Required context

[Live operation](../docs/LIVE-OPERATION.md), [authorization](TELEGRAM-AUTH.md), [release tests](../RELEASE.md).

## Scope

Use the authorized Linux amd64 Docker installation and an isolated private state root.

## Constraints

Default to disabled writes, files and provider spending. Keep private state outside Git and the Docker build context. One TDLib owner per session.

## Execution steps

1. Record architecture, OS, Docker/BuildKit/Compose, Python, disk, daemon access, dependency registry and Telegram egress prerequisites. Verify the release and run BUILD and VALIDATE.
2. Run the live initializer for the intended alias. Verify UID/GID, permissions, private binds and Compose configuration. Ask the user to provision only the required account credentials.
3. Continue with TELEGRAM-AUTH. After account verification, start the selected stdio owner or authenticated HTTP origin and check process readiness and discovery separately.
4. Follow SECURE-TUNNEL and CHATGPT-SETUP if selected, then CLIENT-ACCEPTANCE. Apply optional capability flags only for an authorized use. Document restarts and protected backup.

## Acceptance criteria

Verified build, private state, operator opt-in, account status, selected transport and acceptance recorded separately.

## Failure handling

Continue safe checks if infrastructure or authorization is missing. Return the exact operator action, success signal and resume point.

## Expected final report

Version, host, runtime and alias labels, validation layers, restricted capabilities, lifecycle and remaining operator actions.
