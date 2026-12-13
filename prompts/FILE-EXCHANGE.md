# File exchange prompt

## Objective

Verify binary interchange against known MIME, SHA-256 and client-visible output.

## Required context

[Tool contracts](../TOOLS.md), [engineering guide](../docs/ENGINEERING.md), tests/fixtures/manifest.json and [release commands](../RELEASE.md).

## Scope

Use synthetic reference fixtures. The four-tool demo has no file routes.

## Constraints

Use generated documents and images, keep any host-generated download URL private and reuse the same account and IDs. Respect handle expiry and byte limits.

## Execution steps

1. Run the HTTP binary lab and sequential transfer exercise from RELEASE.md. Compare decoded bytes to fixture SHA-256, length, extension and MIME. Include a document and an image.
2. Confirm `EmbeddedResource` blobs for documents and `ImageContent` for the supported image types. Inspect the explicit legacy card only through the Node simulation unless an approved client workflow is available.
3. Use CLIENT-ACCEPTANCE for final recipient-visible retrieval. Compare bytes after materialization or cross-connector transfer. Record changed image bytes, truncation and withheld export separately.
4. For test-factory simulated writes, inspect recipient and operation binding and verify one dispatch for a repeated identical key.

For actual client acceptance use a small generated file in an authorized test context. The tunnel’s serialized-envelope limit can be lower than the binary path’s effective range.

## Acceptance criteria

Exact document bytes and expected MIME pass; image and legacy behavior are reported per tested path; client availability requires actual retrieval evidence.

## Failure handling

Stop on wrong MIME, length, hash or scope. Resolve metadata and binding using generated evidence. For an ambiguous simulated write use existing evidence and the original key.

## Expected final report

Fixture formats, transport versions, MIME and checksum results, byte availability, UI simulation and any client gate.
