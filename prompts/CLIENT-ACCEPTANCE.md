# Client acceptance prompt

## Objective

Verify what the intended MCP client can actually discover, call and retrieve.

## Required context

[Installation](../INSTALL.md), [tools](../TOOLS.md), [engineering guide](../docs/ENGINEERING.md) and the client name/version.

## Scope

Check public demo discovery in an everyday local MCP client. Validate binary retrieval only with approved synthetic reference fixtures or a harness that explicitly offers them.

## Constraints

Use a private local setup. A client that only accepts a remote connector URL is outside this release profile. Let the user handle platform permission prompts.

## Execution steps

1. Configure the client to run the stdio command in INSTALL.md with the extraction as its working directory. Verify the four advertised tools and retrieve the generated message from chat 42.
2. If a synthetic reference setup is available, request a known document and image and capture the client’s actual file behavior. Open or save the document from the client and compare SHA-256 and byte length. Record an image preview independently.
3. Treat ChatGPT **Allow file materialization** as user-controlled. Record whether permission appeared, was granted and produced a retrievable file. Reuse existing test evidence for the server path.
4. Record whether each observation came from an actual client, SDK, browser-card simulation or a server integration test.

## Acceptance criteria

The client calls the demo successfully. Claim file acceptance only for files actually retrieved and verified in that client.

## Failure handling

Record blocked discovery, missing local stdio support, unavailable reference tools or missing consent separately. End at the client’s permission boundary.

## Expected final report

Client and transport versions, observed calls and file outcomes, permissions and remaining user step.
