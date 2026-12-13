# MCP tool contracts

## Synthetic research demo

The only advertised tools are telegram_get_me, telegram_list_chats, telegram_get_chat and telegram_get_messages. All accept account personal or test. The last two require chat_id as the string 42. The responses contain only generated examples. No pagination, provider, writes, links or resources are exposed.

## Operator profile and reference suite

The following schemas describe the full factory used by the [operator-configured profile](docs/LIVE-OPERATION.md) and regression suite. File tools require the files opt-in. Use mock adapters and generated files for reference tests.

### Reference MCP catalog

The table lists suffixes under the telegram_ prefix. Every tool accepts account (personal by default or test). IDs are decimal strings. Obtain exact JSON schemas via tools/list. Use the same account throughout a workflow. Files add seven entries, two of which are app-only.

| Tool | Input and behavior |
|---|---|
| get_me | Return the selected account identity |
| list_chats | Return recent chats with limit and cursor, within the first 100 |
| get_chat | Fetch metadata by chat_id |
| get_messages | Exactly one of chat_id or chat_query. Newest first, before_message_id pagination. Optional date bounds. Set transcribe_voice=false to prevent new transcription jobs |
| search_messages | query of 1–256 characters, optional chat_id and cursor. file_name_only=true requires chat_id and scans up to five pages per call |
| recent_private_incoming | Metadata for up to 20 correspondents, default five. Excludes self, bots and system accounts. Check complete before claiming global coverage |
| find_voice_messages | Cloud voice metadata with optional chat_id, cursor, incoming_only and inclusive date_from / exclusive date_to in Unix seconds. Secret chats excluded |
| transcribe_voice | Submit or poll by chat_id and message_id. Can spend budget. Poll only pending results with identical identifiers |
| send_message | text of 1–4096 characters, one chat selector and idempotency_key |
| reply_message | Same inputs plus reply_to_message_id. Omission targets the latest incoming message only in an unambiguous private chat |
| upload_file | Stage a native file with optional file_name and expected_sha256 for ten minutes |
| download_attachment | Supply chat_id, message_id and attachment_id from one result. delivery=auto returns an image for JPEG, PNG, WebP or GIF and an embedded resource otherwise. file forces binary delivery. metadata returns a handle |
| send_document | One native file, one chat selector, idempotency_key and optional caption, file_name and expected_sha256. No preliminary upload required |
| file_card | Explicit manual fallback only, takes file_handle |
| get_exported_file | Retrieve verified native reference after card export using file_handle |
| file_bytes | App-only chunk read by file_handle and offset |
| publish_file | App-only check of native file against file_handle |

A native file object carries file_id and download_url with optional file_name and mime_type. Only pass host-generated objects. Never send a path, an embedded resource URI or a regular sharing link in their place. Verify destination bytes and SHA-256 after cross-connector transfers. Clients may truncate large base64 results. Handle storage is bounded to 32 MiB per account and 64 MiB overall with a minimum 4 KiB charge. The per-file range is 1 byte through 10 MiB. Process large batches sequentially.

Use chat_query for a title or username. Resolve ambiguity with the owner before sending. Reuse the same key (1–128 characters) and identical inputs on uncertain writes. Use a fresh key for each distinct action. Most page limits range from 1 to 100. Continue with unchanged filters and the returned cursor. Respect 429 retry_after_seconds when provided. No fixed Telegram requests-per-second guarantee. Two concurrent downloads per transfer path are allowed.

With the separate probe option in place of the files option, two additional diagnostic schemas, telegram_file_probe_receive and telegram_file_probe_result, are exercised separately with synthetic responses.
