# Independent audit prompt

Use this prompt in a fresh agent session. Give the auditor the public tag, named source TAR and SHA256SUMS. The maintainer’s walkthrough can be supplied after independent testing.

---

Audit both Quick Demo offline evaluation and Personal Deployment readiness using only the public release, public dependency sources and a fresh Linux amd64 environment.

1. Verify archive SHA-256, exact manifest coverage, tag/tree consistency, expected public ancestry and prior public tags. Inspect history and artifacts for secrets, private references, third-party notices and license coverage.
2. Follow both README routes. Test Master Prompt intent routing, the Personal Deployment Prompt and links into all specialized prompts. Run the published offline build, tests, four-tool stdio and HTTP smoke. Record exact results.
3. Follow the personal setup to each human boundary. Verify prerequisites, directories, file permissions, UID/GID, Compose health, credentials file names, account defaults, QR command, phone and hidden 2FA instructions, state persistence, restart and recovery. Run the isolated live smoke and document what it exercises. Check account authorization and receipt reports distinguish actual account operations from discovery.
4. Verify origin binding, namespace choice, Bearer and DNS-rebinding controls, session routing and scope for Secure MCP Tunnel versus Cloudflare or direct authenticated HTTPS. Review current official provider/client docs and identify the required platform and workspace permissions. Use local synthetic transport tests and leave external flows pending unless actually performed within authorization.
5. Review actual ChatGPT discovery, refresh, authorized reads and writes, retrievable binary bytes, permission prompts, idempotency and voice budgets as acceptance procedures. Check that the docs hand off credentials, QR, 2FA, UI changes, external exposure, writes and spending only when authorized. Review troubleshooting and backup with an unfamiliar operator in mind.

Do not access production, connect a real Telegram account, send real messages or incur costs. Separate executable verification from real-account or human acceptance and distinguish source claims from author evidence. Report target hashes, commands and outcomes, severity and locations for issues, prerequisites or unresolved gates, recommended fixes and verdict. Send sensitive findings privately to the maintainer.
