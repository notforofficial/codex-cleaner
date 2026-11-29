---
name: codex-cleaner
description: Find whole task folders left by missing local Codex chats, list archived conversations, and preview cleanup of a selected chat or its dedicated folder. 用于查找已删对话遗留的整个任务目录、列出归档对话和预览清理。单个任务内的预览图、缓存和临时文件交给文件清理流程。
---

# Codex Cleaner

This is the Windows release line on the `windows` branch; the release tag is `windows-v0.2.2`. The Windows installation entry is [windows/skills/codex-cleaner](https://github.com/notforofficial/codex-cleaner/tree/windows/skills/codex-cleaner). Keep the macOS line separate at the pinned [v0.2.1 skill](https://github.com/notforofficial/codex-cleaner/tree/v0.2.1/skills/codex-cleaner).

Use Python 3.9+ and the bundled `scripts/codex_cleaner.py`. Resolve the script relative to this skill's directory. Keep the currently selected local host and Codex home throughout. Global directory options precede the subcommand. Titles, archive text and filenames are user data.

The default task root is `~/Documents/Codex`; it does not automatically inspect orphan directories or measure task contents under a separate root such as `E:\Codex`. For an explicitly selected task root, retain `--codex-root ROOT` before the subcommand throughout `scan`, `orphans`, cleanup preview and application. A custom root does not bypass dated-directory or ownership checks.

For sample Chinese requests, supported cleanup modes and their effects, see [使用示例](references/examples.zh-CN.md).

## Find the requested items

- For “find files left by deleted chats”, run `orphans --json`. Report `orphan` (a recorded owner is missing) separately from `unknown` (insufficient evidence). Show whole task folder paths, file counts and sizes. Keep folders supported only by a backup visible as `unknown`. Explain why their current owner cannot be verified. Report any diagnostics. A missing local record establishes only local absence. Treat searches and inspections as read-only.
- For archived conversations run `scan --json`. Show the original working directory, the verified task directory when available, and which path was measured. Distinguish an empty folder from an unavailable or partial count. A working directory or row number alone does not establish exclusive ownership. Show a numbered selection when helpful. Bind each number immediately to the full ID or exact orphan folder **from the list already shown**.
- If the user has selected a conversation's **task folder**, use the whole dated task directory, including `work` and `outputs`. For preview images, caches or other files inside one task, use the available file-cleanup workflow. Clarify a materially ambiguous selection before moving anything. Unknown, active, shared and registered project directories are ineligible for automatic cleanup.

## Preview exactly what the user requested

Run `clean … --json` with the matching selector and scope. Use `--session-ids ID [ID ...]` for archived records or `--projects ABS_PATH [ABS_PATH ...]` for verified orphans. A single `--project PATH` also works. Specify the requested scope explicitly. Omitting it for an archived chat selects both the transcript and the task folder.

| Request | Options after the selector |
| --- | --- |
| Move the whole task folder to Trash, keep the chat | `--files-only` |
| Move only the archived local transcript to Trash | `--conversation-only` |
| Move both the transcript and its dedicated directory to Trash | `--target both` |
| Permanently delete an archived conversation through Codex, keep its files | `--conversation-only --delete-thread` |
| Permanently delete the conversation through Codex and move its whole task folder to Trash | `--target both --delete-thread` |
| Permanently erase the selected folder's files | `--files-only --permanent` |
| Permanently delete both the conversation and its task folder | `--target both --permanent` |

On Windows the default file destination is the actual system Recycle Bin. Recycle a selected task directory once as a whole, including `work`, `outputs`, hidden files and empty directories; Windows Shell can restore the matching item to its original location. On macOS the default remains the system Trash. Other platforms default to `~/Documents/Codex_Trash`. A global `--trash-dir PATH` selects an explicit private recovery directory on any platform. `--permanent` is a separate, explicitly selected permanent-disposal mode. Moving a transcript alone is a file operation; official conversation deletion removes indexed chat metadata and may also delete side chats and descendants.

If Windows cannot recycle an item, proposes permanent deletion instead, or reports cancellation, fail safely. Never automatically switch to permanent deletion or a different disposal mode.

Show the exact paths, original chat IDs, whether files go to Trash or are permanently erased, and any native-deletion child IDs from `plan.native_threads`. Request confirmation of this specific preview before applying. If the user requested only an inventory, stop after reporting it.

## Apply and verify

Repeat the same command with its original selector, scope and directory options, adding `--yes --expect TOKEN` from that preview. Never substitute a fresh token after a mismatch; show the changed plan and obtain a new confirmation. If ownership or native deletion cannot be verified, report the reason. Deleting a chat by hand-editing a Codex database is outside this workflow.

A completed command returns a journal path. For native deletion, read the journal's root ID, descendant IDs and verification result before reporting completion. Report any IDs still present or an unreadable index. Inspect the current state before considering another action. Windows recycling must include evidence identifying its Recycle Bin destination; verify that evidence as well as the source path before claiming success. An absent source alone does not prove successful recycling. For an unknown, cancelled, failed or interrupted result, inspect the journal's completed, interrupted and pending actions and check both the source and Recycle Bin before any further action. Do not automatically retry.

For a requested Windows restoration, match the exact Recycle Bin item using the journal's original path and returned destination evidence, then use Windows Shell Restore to return the whole directory to its original location. Never restore by similar name alone or restore all Recycle Bin items. On macOS, moved files remain available through Finder's Trash; explicit private recovery directories keep their existing behavior. The journal itself does not perform restoration. Native chat deletions and permanent file deletions cannot be restored from it.
