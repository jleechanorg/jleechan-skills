# Retire global skill packages

**Outcome**. Remove 21 global packages, their obsolete commands and direct aliases from the shared export.

**User story**. When I install the default profile or full library after removing a skill, I want the retired packages to stay out of the installed global catalog. I still need the four-layer testing workflow.

**Scope**. The deleted package directories and command files in this change define the retirement set. Leave opt-in plugins, historical archives, external bot commands and user-owned installations alone. An upgrade must not purge existing local work.

**Acceptance**. The full installer omits the retired entries. The default profile still resolves four-layer testing and integration verification. The shared manifest validates with five packages. Surviving procedures do not require the removed files.

**Proof**. Compare the base export with fresh installs, validate file hashes and command targets, and exercise the installer and dependency tests.

**Mock exemption**. Verification covers the files installed by the CLI. The host application owns picker rendering. No visual change or live picker behavior is claimed.

**Risk**. Broken shortcuts and dependency links can leave a valid-looking installation unusable. Remove dispatchers whose only implementation is gone and check retained commands against the new tree.
