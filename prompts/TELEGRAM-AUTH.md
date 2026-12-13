# Telegram authorization prompt

## Objective

Authorize an operator-owned account and check that its session can be reused.

## Required context

[Telegram authorization guide](../docs/TELEGRAM-AUTH.md), [Responsible use](../RESPONSIBLE_USE.md) and LIVE-SETUP.

## Scope

Use one opted-in alias and private directories on a trusted host.

## Constraints

Require the operator’s trusted terminal. Never capture QR, phone, one-time codes, passwords or full account identity output.

## Execution steps

1. Direct the operator to Telegram’s official application registration. Let them provision API ID, API hash and phone directly into the private files. Check modes and offline doctor.
2. Stop any current TDLib process for that session. Give the QR command if the operator has their official mobile app and a trusted TTY. Let them scan the current QR and complete hidden 2FA. Otherwise use the standard phone flow from a private terminal.
3. Resume on the operator’s confirmation. Have them run the online doctor with the serving process stopped and confirm the account privately.
4. Start the one selected runtime and preserve state and key across restarts. Document revocation in Telegram’s device list and reauthorization in fresh state if needed.

## Acceptance criteria

The operator reports account-ready status for the right alias. Offline file validation alone is recorded as configuration-ready.

## Failure handling

Use the authorization-state table. Pause at unavailable TTY, unverified permissions or unsupported challenge. Respect resend limits.

## Expected final report

Alias label, offline and online status, human steps and resume command with secret-free evidence.
