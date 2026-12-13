# Security and threat model

Only the latest source candidate is maintained. Report privately via GitHub Security Advisories when enabled. Otherwise request a private reporting channel without publishing details. Never submit private examples, live IDs, logs or secrets.

| Boundary | Controls and residual risk |
|---|---|
| MCP input | Four fixed synthetic handlers. No real account, channel, file, provider, or write routes. Clients can still expose their own prompts. Use synthetic data only |
| Container | Network disabled except loopback. No published ports. HTTP requires one local Bearer token. Launching stdio or controlling Docker implies local trust |
| Host and build | Package downloads and image construction still require trusted infrastructure. Verify digests, restrict Docker access and avoid untrusted archives |
| Reference code | Unit tests inject adapters and mock providers. Changing entry points or constructing adapters manually falls outside this assessment |
| Local storage | Protect .local and backups. Stop the stack and rotate compromised credentials before reuse |

The [operator profile](docs/LIVE-OPERATION.md) has broader exposure. Its account access is opt-in and writes require a separate flag. Token checks and DNS-rebinding protection apply to both HTTP launchers. Live network exposure, connected accounts, native attachment origins and paid provider processing need separate operator review. The release regression exercises the operator contract offline.

## Debian review

[Per-record assessment](debian-review.csv) covers the original 169 Bookworm matches against the Linux amd64 runtime. Source package status and Debian urgency are recorded separately from the application verdict. A library mapping is a snapshot after four in-process calls. It cannot rule out lazy loading, subprocesses, other transports, build scripts or host exposure.

- 9 cases concern absent tools or components. Two require PowerPC.
- 108 have no identified route from demo handlers. Review build tooling and host conditions separately.
- 29 require further native runtime review. 21 lack enough tracker description for a reliable determination.
- No fixed Bookworm version or newer candidate was listed for these matches at review. The tracker reported 120 unassigned, 48 unimportant and one low urgency entry. Unassigned is not evidence of low severity.

This review covers the research profile only. It does not clear external services or binary redistribution. Recheck the [Debian tracker](https://security-tracker.debian.org/tracker/) before each build, review upstream advisories, apply verified updates as available and repeat the isolated tests. See [verification](RELEASE.md).
