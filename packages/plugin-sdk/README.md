# `packages/plugin-sdk`

Published Python SDK for out-of-tree engines. **Empty until M11.**

Closes gap G10: third parties ship engines without forking VoxForge. Signed
manifests, capability declaration, sandboxed subprocess execution.

**Licensed Apache-2.0, not AGPL-3.0** like the rest of the repository. This is
the interface third parties compile against, and applying network copyleft to an
integration shim would defeat the point of the gap it closes. Decided in
[ADR-001](../../docs/decisions/ADR-001-license.md) so M11 does not relitigate it.
