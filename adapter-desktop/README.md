# Native desktop local bundle

This bundle targets the DeepSeek Harness `0.2.1-rc.5` desktop profile. It uses
the shared capture adapter and re-exports the recall adapter, with a desktop
status probe. No origin, token, or personal configuration belongs in this package.

## Installation entry point

In the memory Electron application, use the top-right **挂载 dsh** shortcut,
then **一键挂载并打开桌面 dsh** in the native desktop card. On first use,
connect the intended database and prepare capture storage. The native
confirmation displays the database path: verify it before approving.

The local installer previews its exact changes, checks the accepted digest,
backs up the original files, and updates only this bundle's link, dependency,
lockfile importer, and configuration marker. It invokes no pnpm resolver,
install script, global package-manager configuration, or dependency reinstall.
Relocated C/D profile paths and missing link-parent directories are supported.
Capture/status are configured; recall stays disabled and session grants remain
separate. Existing user hosts are never automatically restarted or closed.

For manual installation, use the native desktop Plugins page ("插件"), then
Add plugin ("添加插件"). The specification must be an absolute `link:` path:

`link:/path/to/SynapseVault/adapter-desktop`

`pluginManager.inspect` should return `status=accepted`, `kind=path`, and a true
bundle flag. `pluginManager.installBundle` performs `pnpm add <spec>` in that
profile. A copied `file:` package cannot resolve the neighboring `adapter/`.
The web launcher's `--profile web --patch` is a separate host path.

## Capture listener ordering

The desktop entry registers `agent/created` with `prepend: true` and returns
`undefined`. This lets capture discover the session before a native controller
can bail out of Cordis serial dispatch. The shared adapter retains ownership
of the one-second metadata heartbeat, provenance checks, sequence floor,
per-session permission checks, event identity, deduplication, and disposal.

On activation, the entry also calls the public `agents.roots()` registry to
attach existing in-memory top-level Agents. It does not enumerate persisted
session history or visit owned child Agents. The shared adapter still checks
provenance and reads only the live log length for its metadata handshake.

After granting capture, wait for the selected test session to become online
and armed before submitting the next live message. A message appended before
the new sequence floor is established remains ineligible; do not replay it.

The 2026-11-03 acceptance passed native capture and recall, followed by a real
native existing-Agent hot-attachment check through the new button. The latter
stored exactly one new synthetic message, did not replay initialization, and
ended with the exact session revoked. Targeted checks passed: 11 installer,
8 IPC boundary, 7 attachment proposal, and 6 real Python/SQLite/timer checks.
See `../docs/native-desktop-followup-20261103.md` for evidence and the window
attribution incident discovered during acceptance. These results do not claim
an intake-to-approved-memory extraction round trip.

## Configuration and host lifecycle

The package itself does not write the user's desktop profile. Place ephemeral
credentials only in the approved profile marker region, and refresh that
region when the memory service restarts. Never log tokens or add them to a URL.

`installBundle` can require a restart (`no-hmr`, `package-moved`, `host-module`,
`unmanaged-plugin`, or `module-comparison`). Do not automatically restart an
existing user host. A successful status probe only means that the memory
process responded; it does not prove capture or recall.

## Scope of removal

Any separately authorized removal must be limited to this bundle's three IDs
and its configuration region, preserving unrelated changes. Apply current
anti-delete policy to any filesystem removal. The host's "disable all
third-party plugins" action is not a removal mechanism for this one bundle.
