# Unofficial Telegram MCP v1.0.0-rc.4

AI-Agent-Ready Open Source Project. Start with the [Master Prompt](MASTER_PROMPT.md) or [manual setup](INSTALL.md). This candidate adds complete personal deployment guidance and an isolated live deployment smoke test. See the [changelog](CHANGELOG.md).

Source-only prerelease with a default offline research profile and a separately configured TDLib runtime. Use the attached TAR with SHA256SUMS. GitHub-generated archives have different packaging. Verify the per-file MANIFEST.sha256 after extraction. It excludes itself. See [installation](INSTALL.md).

## Local verification

Run from a clean extraction. Node.js 24 is used for the host simulation. Python 3.12 and dpkg are used for inventory checks. Package lookups need network access.

```sh
docker build --target test -t local-mcp:test .
docker run --rm --network none --tmpfs /tmp:mode=1777 --entrypoint pytest -e PYTHONPATH=/app/tests local-mcp:test -q -p no:cacheprovider
docker run --rm --network none --entrypoint python local-mcp:test tests/blob_lab.py
docker run --rm --network none --entrypoint python local-mcp:test tests/soak.py
node tests/file_card_test.cjs
sh scripts/smoke.sh
sh scripts/live-smoke.sh
python3 scripts/inventory.py local-mcp:test > /tmp/mcp-inventory.json
diff inventory.json /tmp/mcp-inventory.json
python3 scripts/inventory.py inventory.json osv
python3 scripts/inventory.py inventory.json debian
```

Test image construction runs pytest offline. The HTTP binary lab exercises SDK legacy and auto negotiation (2025-11-25 and 2026-07-28). The load exercise performs 90 synthetic transfers. The Compose test checks the authenticated legacy handshake, generated data and recovery. The full TDLib profile uses the same factory as the regression suite. Offline discovery covers all 17 tools with the optional file surface enabled. The release inventory includes test packages. Each Python row contains name, version, declared license and classifiers. Debian rows contain package, version, source and source version.

The advisory commands return nonzero for matches or lookup errors. Review both before delivery. OSV covers Python package coordinates. The Debian tracker includes open issues regardless of reachability. Neither establishes the absence of issues in native wheels or the base image. Digest-pinned images, locked wheels and hashes constrain dependency selection. Repository availability, build timestamps and image layering can still vary.

## Release boundaries

Release verification uses generated data and test doubles. [Operator setup](docs/LIVE-OPERATION.md) describes the explicit TDLib profile and private deployment options. Hosting, live integration rights, application credentials and paid processing are the operator’s responsibility. ChatGPT client acceptance remains open. See [Responsible use](RESPONSIBLE_USE.md) and [security review](SECURITY.md) for service terms and unresolved native and package questions.

## Candidate handoff

Review the exact source TAR, SHA256SUMS, per-file manifest and tagged standalone Git tree. Read [release preparation](prompts/RELEASE.md) and give the [Independent Audit Prompt](INDEPENDENT_AUDIT_PROMPT.md) to a second agent along with the artifacts. The independent audit is a separate assessment. For RC.4 it follows the owner-authorized source release.
