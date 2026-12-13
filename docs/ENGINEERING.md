# Engineering guide

Use [architecture](../ARCHITECTURE.md) and [tool contracts](../TOOLS.md) to select the correct entry point. Start with [troubleshooting](../TROUBLESHOOTING.md) when a supported public command fails.

## Accounts and contracts

`research.py` owns the public contract. HTTP and stdio surface generated values for two aliases and private fixture chat `"42"`. The fixture launchers never construct an account adapter. The separate operator account factory requires explicit live opt-in. The reference `create_server` factory in `server.py` serves the operator profile and accepts an injected service for tests. Use discovery to validate the active profile before attempting a call. Test HTTP initialization, protocol negotiation, notification and session teardown as a single lifecycle.

`telegram_core/adapter.py` defines the adapter boundary. `tdlib_adapter.py` bridges TDLib responses, normalizes chat and file state, and retains evidence for requests that may finish after a local timeout. The test suite controls TDLib responses without authorization. Reference `policy.py` and the service apply capability checks per account. Carry the alias through discovery, ID resolution, attachment leases, jobs and idempotency. Cover denial and cross-alias checks when changing a tool. If a future approved design supports selective chat kinds, distinguish broadcast channels before normalizing types and apply policy at both fetch and disclosure, including cached data.

## Recipients, writes and recovery

`service.py` requires one chat selector. Resolve title/username matching before dispatch and preserve errors for ambiguous matches. Implicit reply selection is limited to an unambiguous latest incoming message in a private chat. The regression suite exercises exact/ambiguous selection and explicit IDs.

`idempotency.py` uses SQLite to bind account, operation and key to a payload digest. An identical successful replay returns stored metadata. A different payload conflicts. Pending or ambiguous records require reconciliation. Simulate late acknowledgement with the same key and use recorded document/message evidence to verify delivery when available. A timeout by itself provides no dispatch verdict. Keep the pending/ambiguous record and stop automatic dispatch if evidence is insufficient. Retry-after metadata, when supplied, belongs to the original context. See `test_idempotency.py`, `test_tdlib_adapter.py` and `test_direct_files.py`.

## File lifecycle

`file_tools.py` exposes reference MCP contracts. `file_service.py` checks transfer provenance and delivery. `file_store.py` manages bounded, short-lived leases scoped to the alias. Start with IDs from one discovered attachment and keep its account, chat, message and attachment binding. Check size, MIME and SHA-256 against generated fixture metadata before claiming correctness. Supported image types can return MCP `ImageContent`. Other automatic deliveries and forced binary delivery use an `EmbeddedResource` containing a blob. A resource URI identifies a protocol result. Host-generated native file inputs use the distinct `file_id` and `download_url` schema.

The file card is an explicit compatibility path with app-only operations. Its Node simulation exercises card behavior. The HTTP binary lab verifies byte output on both SDK negotiation paths, and the sequential transfer exercise checks capacity and cleanup. Verify final recipient bytes through an actual client before claiming client delivery. ChatGPT may request **Allow file materialization** even when binary output is correct. Respect the user prompt and record client acceptance separately. See [file exchange](../prompts/FILE-EXCHANGE.md) and [client acceptance](../prompts/CLIENT-ACCEPTANCE.md).

## Voice and accounting

`voice_search.py` returns metadata. `transcription.py` handles provider integration and a SQLite-backed reservation and cache. Reference `conversation_voice.py` manages durable polling jobs. Use fake provider responses. Bind jobs and cache entries to the selected account, chat, message and audio identity. Check audio changes, idempotent polling, expiry, restart recovery and budget denial using temporary fixture state. A budget reservation precedes the provider call. Preserve unresolved reservations and stop when repeated requests might duplicate processing. Check the existing recovery behavior before altering a state transition. See [voice validation](../prompts/VOICE.md).

## Deployment and regression

Readiness and authenticated discovery are distinct checks. The Compose healthcheck calls `/ready`. The in-container checker validates HTTP 401 without a token, then initializes MCP and reads a fixture. The stdio subprocess test checks the corresponding discovery and fixture boundary. The smoke test also exercises rotation and backup/restore. Preserve the isolated project directory and record any failures with redacted logs. Restore a trusted demo backup into a fresh same-version extraction with matching UID/GID, or regenerate fixture state. See [configuration](../CONFIGURATION.md) and [release verification](../RELEASE.md) for commands.

## Live operations and recovery

Use the [authorization state table](TELEGRAM-AUTH.md) to distinguish configuration readiness, successful QR or phone challenge (with possible hidden 2FA), and an actual authorized account check. The online doctor opens the session and should run while the serving session owner is stopped. Alias storage and database encryption keys must travel together across restarts. A database-lock error usually warrants checking competing owners and waiting for clean shutdown before investigating corruption. Never remove lock or SQLite journal files to force startup.

Compare the authenticated origin, MCP initialize/tools/list, remote edge and client tool scan in that order. [Secure transport](SECURE-TRANSPORT.md) documents why container loopback is namespace-local. [ChatGPT setup](CHATGPT.md) covers refresh and materialization permissions. Keep a bounded redacted log and a stop/restart procedure for both service and connector. A healthy tunnel does not prove the server or app accepts calls.

For live backup, stop new requests at ingress and close every process using the session. Back up the private state tree to encrypted, access-controlled storage and keep protected key recovery separate. Record the release revision, ownership, alias and required secret references. Restore into a separate private root with the same UID/GID and key. With the original session stopped, confirm local status, then account and client acceptance within authorization before replacing the running service. Test file permissions and replay recovery. Restore the previous trusted executable/config if the update fails, and use a compatible state snapshot if needed. Treat backups as live credentials and avoid retaining needless message or attachment data. The [backup prompt](../prompts/BACKUP-RESTORE.md) provides the repeatable fixture exercise.

The author-side deployment exercised host loopback, a separately supervised HTTP-to-OpenAI tunnel, tool negotiation and recovery. That evidence applies to its host. The public suite checks isolated transport and fixture behavior, and the personal workflow documents the separate user account, remote exposure, workspace and functional acceptance gates.
