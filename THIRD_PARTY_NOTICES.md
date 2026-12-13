# Third-party components and service conditions

This source archive distributes original implementation, documentation, generated fixtures and dependency recipes. It ships no Docker image, Python wheels, TDLib binary, vendor JavaScript, logos or runtime credentials. The [Apache License](LICENSE) covers project contributions. It grants no rights to Telegram data, accounts, trademarks or paid services.

| Component | Terms and provenance |
|---|---|
| [TDLib](https://github.com/tdlib/td/blob/master/LICENSE_1_0.txt) | Boost Software License 1.0. Linux libtdjson is supplied by the python-telegram wheel. See the measured digest in inventory.json |
| [python-telegram](https://pypi.org/project/python-telegram/) and telegram-text | MIT per package metadata |
| [MCP Python SDK](https://github.com/modelcontextprotocol/python-sdk) and mcp-types | MIT |
| qrcode | BSD per distribution metadata |
| Python, pip, uv | PSF terms, MIT, and Apache-2.0 or MIT respectively |
| Other Python packages | See inventory.json for versions and license declarations including MIT-0, MIT, BSD, Apache and PSF terms. Build tools include hatchling, pathspec, packaging, pluggy, tomlkit and trove-classifiers under their upstream licenses |
| Debian Bookworm | Mixed licenses including GPL and LGPL. The source-package mapping is in inventory.json. Inspect /usr/share/doc/PACKAGE/copyright in a local build and the corresponding Debian sources before redistribution |
| Cryptography and embedded libraries | See inventory.json for the wheel OpenSSL version. OpenSSL 3 and later use Apache-2.0. Wheel metadata alone does not inventory every statically linked library |
| Test assets | Generated documents, tone, geometric shapes and solid-color video. No personal recordings. The fallback UI uses host APIs without bundled remote assets |

For a binary release independently audit the layers, transitive native components, copyrights, notices and source provision obligations. No binary redistribution clearance is claimed.

## External services

See [Responsible use](RESPONSIBLE_USE.md) for Telegram terms, rights and consent. The operator profile includes an optional OpenAI integration. Enabling it requires authorization for provider input, processing, retention and billing under applicable [OpenAI service terms](https://openai.com/policies/services-agreement/). No provider authorization is bundled.
