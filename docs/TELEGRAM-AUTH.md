# Authorize your Telegram account

Do this on your authorized host after [private setup](LIVE-OPERATION.md). Live opt-in in the private `compose.env` must be `1` before invoking authorization. Run interactive steps yourself at a trusted terminal or native SSH TTY outside agent capture, shell tracing, terminal recording and shared screen sessions. This is required even when the agent has its own pseudo-terminal.

## Register and provision

Follow [Telegram’s API ID instructions](https://core.telegram.org/api/obtaining_api_id). Sign in to `my.telegram.org`, open API development tools, and use the API ID and API hash issued for your own application. Telegram web sign-in and TDLib account sign-in are separate. Check the [API terms and data permissions](../RESPONSIBLE_USE.md) for the intended deployment.

For alias `personal`, populate `telegram_personal_api_id`, `telegram_personal_api_hash` and `telegram_personal_phone` under `$LIVE_ROOT/secrets`. Use your local secret manager or trusted private editor, one value per file, mode `0600`, owned by the runtime UID. The phone is required by the configuration even in QR mode. Use international format. For `test`, substitute `test` consistently in file names and commands. The initializer creates the matching database-key file. Preserve that key across restarts and recoveries. Keep all credential values out of env files, command lines, conversation transcripts and logs.

From the live setup shell, run the non-connecting checks. Do not invoke Docker against another running instance of the same state root.

```sh
python3 scripts/init.py live-check "$LIVE_ROOT" personal
live run --rm -T --entrypoint telegram-core telegram-mcp-live doctor --account personal
```

Check `status=ok` and writable state. An offline doctor can pass on an unsigned session. It checks configuration and filesystem access.

## QR or phone

QR is convenient when the owner has a trusted interactive terminal and a signed-in official Telegram mobile app. Run this from the source root. Keep the TTY flags at their interactive defaults.

```sh
docker compose --env-file "$LIVE_ROOT/compose.env" -p tgmcp-live \
  -f deploy/compose.live.yaml run --rm --entrypoint telegram-core \
  telegram-mcp-live auth --account personal --qr
```

In the official mobile app open **Settings → Devices → Link Desktop Device** (wording varies). Scan the current QR. TDLib may rotate it; scan the most recent rendering. If Telegram requests 2FA, enter the password directly into the existing hidden terminal prompt. Cancel if hidden input cannot be guaranteed. Never share the QR image, embedded link, one-time code or password. See [Telegram’s QR protocol notes](https://core.telegram.org/api/qr-login).

For phone authorization, use the same Docker shell with `--qr` removed:

```sh
live run --rm --entrypoint telegram-core telegram-mcp-live auth --account personal
```

Use the verification method TDLib reports. Enter the code and any email or password challenges privately. Use `--resend-code` only in the phone flow and only if TDLib is already waiting for a code and permits resend. Repeated attempts can be rate limited. If the agent has no trusted TTY, it should provide the command and wait for the operator to report the outcome without any authorization material.

## Verify and resume

Confirm the interactive process exits successfully before running an online check. Use the following in the operator terminal. It makes a real self-identity request, and its normal output includes an account identifier. Report status and correct-account confirmation only.

```sh
live run --rm -T --entrypoint telegram-core telegram-mcp-live doctor --account personal --online
```

Resume the workflow after `status=ok` and `online=true` for the intended account. On restart use the same state directory and key; do not reauthorize a healthy session. If resuming on the same host, run only one TDLib owner for that account database.

| TDLib stage or symptom | Operator action |
| --- | --- |
| Parameters or database key | Verify application files, UID/GID and the original session key. Never overwrite a key to repair an existing database |
| Phone, code, email or password | Follow the indicated challenge in the private terminal. Use phone login if QR never enters confirmation |
| Other-device confirmation | Scan the latest QR and complete 2FA if requested |
| Ready, or existing session | Verify the alias and account using the online doctor with the service stopped |
| Busy database, closing or closed | Stop the second owner, allow clean shutdown, then retry once. Check persistence and permissions before recreating state |
| Revoked session, registration required or unknown challenge | Check active devices in the official app. For a revoked session, authorize again using the correct account and a fresh private state root if necessary. Stop on unsupported challenges |

If a session is exposed, close the service and terminate that device session in the official Telegram app. Quarantine exposed backups and provision a fresh private state directory/key before reconnecting. Revoking the session also invalidates copies of that session.
