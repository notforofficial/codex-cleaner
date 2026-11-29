# Changelog

## 0.2.1 · macOS

- Keep backup-only task mappings in the inventory as unverified and reject file cleanup through either selector.
- Separate the original working directory from the verified task folder and identify partial or unavailable counts.
- Record the selected chat and its descendants before native deletion and check their presence in the local index afterward.
- Capture the exact Finder Trash destination on macOS and report an unverified move separately when a receipt is unavailable.

## Platform releases

- **Windows 0.2.1** sends task folders to the Windows Recycle Bin by default. Shell Restore was verified on two local drives on one Windows PC. [Windows changes](https://github.com/notforofficial/codex-cleaner/blob/windows/CHANGELOG.md)
- **macOS 0.2.0** retains the released Mac implementation. The installation instructions and Chinese examples now point to platform-specific branches. [Mac installation](https://github.com/notforofficial/codex-cleaner/blob/macos/README.zh-CN.md)

## 0.2.0

- Add read-only discovery for local task folders whose recorded conversation is missing. Shared workspaces, active tasks, registered projects and unverifiable directories are protected from whole-folder cleanup.
- Bind cleanup to the exact preview token, conversation IDs, file identities and scope. Apply with `--yes --expect TOKEN`.
- Support explicit native chat deletion and preview its known descendants independently of folder disposal. Local transcript moves remain available.
- Use system Trash on macOS and record per-item results and recovery destinations in a journal.
- Read plain and compressed archive logs. Report incomplete metadata and protect directories referenced by active logs even when the thread database has not indexed them.
- Add English and Chinese natural-language examples, a full CLI reference and regression tests using synthetic profiles.

## Upstream development before 0.2.0

- Added automatic repair for common GBK/UTF-8 and Latin-1/UTF-8 mojibake in scanned conversation titles.
- Stopped treating `AGENTS.md` instruction blocks as conversation titles.
- Improved English and Chinese README first screens for GitHub discovery and non-technical users.
- Added promotion materials for Xiaohongshu, community posts, and friend sharing.
- Added project documentation maps: `PROJECT_BRIEF.md`, `PAGE_MAP.md`, and `DATA_MAP.md`.
- Added package keywords, classifiers, and project URLs to `pyproject.toml`.
- Limited setuptools package discovery to the actual Python package so local builds do not treat docs and skill assets as packages.

## v0.1.3

- Updated the demo GIF to show the current numbered cleanup workflow.

## v0.1.2

- Refreshed documentation around the safer cleanup menu and installed-user update flow.

## v0.1.1

- Improved cleanup choices for conversation-only, files-only, trash-based cleanup, and permanent deletion.

## v0.1.0

- Published the first usable Codex Cleaner release.
