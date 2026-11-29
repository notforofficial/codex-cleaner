# Codex Cleaner

Find the local task folders left behind after a Codex conversation disappears. Preview the exact conversations and folders involved, then decide which to keep, move to Trash, or permanently delete. [中文使用说明](README.zh-CN.md)

## Install the version for this computer

Both versions appear as `$codex-cleaner`. Paste the command for your operating system into Codex.

**macOS · v0.2.1** sends entire task folders to Finder Trash by default. [Mac skill](https://github.com/notforofficial/codex-cleaner/tree/macos/skills/codex-cleaner) · [Mac examples in Chinese](skills/codex-cleaner/references/examples.zh-CN.md)

```text
$skill-installer install https://github.com/notforofficial/codex-cleaner/tree/macos/skills/codex-cleaner
```

**Windows** sends an entire task folder to the Windows Recycle Bin as a single entry. Right-click the entry and select **Restore** to return it to its original location. The v0.2.1 release notes record the original C: and E: restore checks. [Windows README](https://github.com/notforofficial/codex-cleaner/blob/windows/README.md) · [Windows 中文说明](https://github.com/notforofficial/codex-cleaner/blob/windows/README.zh-CN.md) · [Windows 使用示例](https://github.com/notforofficial/codex-cleaner/blob/windows/skills/codex-cleaner/references/examples.zh-CN.md)

```text
$skill-installer install https://github.com/notforofficial/codex-cleaner/tree/windows/skills/codex-cleaner
```

For a manual installation, copy the complete `skills/codex-cleaner` directory from the matching branch into your personal `$CODEX_HOME/skills/` directory. On the next turn, invoke `$codex-cleaner`. Use a different chat to clean an archived chat. The skill runs when you invoke it in a chat.

A read-only run on a synthetic profile returned the following rows (folder names abbreviated).

| Folder | Status | Files | Bytes |
| --- | --- | ---: | ---: |
| `draft-a` | `orphan` | 1 | 12 |
| `draft-b` | `unknown` | 1 | 7 |

The current profile still maps `draft-a` to a missing chat, so its whole folder can be previewed. Only a backup mentions `draft-b`. It stays visible for review. For previews or caches inside a single task, use your file-cleanup workflow.

## What to say to Codex

| Intent | Example request |
| --- | --- |
| Inspect archives | “Use $codex-cleaner to list my archived chats, their working folders, and their sizes.” |
| Find leftovers | “Find folders left by missing chats. Show their file counts and sizes, largest first. Put uncertain matches in a separate list.” |
| Keep the conversation | “Move archived chat A’s **entire task folder**, including work and outputs, to Trash. Keep the chat.” |
| Keep the task files | “Permanently delete archived chat A through Codex. Keep its task folder.” |
| Delete the conversation and recover its files if needed | “Permanently delete archived chat A and move its entire task folder to Trash. Show the paths and any child chats before I confirm.” |
| Clean several folders | “Move folders 2, 4 and 6 from the leftover-folder list to Trash. Show the full paths first.” |
| Permanently delete both | “Permanently delete archived chat A and its whole task folder. Show me what will be erased before applying.” |

An inspection is read-only. For cleanup, Codex shows the selected paths, conversation IDs, disposal method and any affected descendant or side chats. Confirm the displayed preview to proceed. If its target or ownership changes, the skill asks you to review a fresh preview.

## What a cleanup can affect

The two decisions are **which objects to select** and **what happens to them**.

| Action for an archived chat | CLI flags following the selector |
| --- | --- |
| Move the dedicated folder to Trash and keep the chat | `--files-only` |
| Move just the local archived transcript to Trash | `--conversation-only` |
| Move both the local transcript and dedicated folder to Trash | `--target both` |
| Permanently delete the chat through Codex and keep the folder | `--conversation-only --delete-thread` |
| Permanently delete the chat through Codex and move the folder to Trash | `--target both --delete-thread` |
| Permanently erase the folder and keep the chat | `--files-only --permanent` |
| Permanently delete both the chat and dedicated folder | `--target both --permanent` |

Moving a transcript is a local file operation. Official conversation deletion uses the installed `codex delete` command, covers Codex’s associated chat metadata and can include side chats and descendants. The preview lists their IDs. A verified orphan has a directory available for cleanup and no local conversation to delete.

The Mac version sends files to the **system Trash** by default. Pass the global option `--trash-dir` to select an ordinary recovery directory. Permanently erased files and natively deleted conversations cannot be recovered from the cleanup journal.

## How folders are identified

`scan` reads local archived logs and reports the recorded working directory, a readable title and available size information. English and Chinese title searches are supported. `orphans` examines dated task directories directly under the configured workspace root. It compares recorded output ownership with local user conversations, archive and active rollouts, project registrations and available desktop records. It classifies unmatched directories as:

- **Orphan.** The current mapping records one dedicated owner, the ownership checks pass, and the conversation is absent from the local records checked.
- **Unknown.** The available records do not establish exclusive ownership or are incomplete. The skill can report the directory and its size. Automatic folder cleanup is blocked.

In `scan --json`, `cwd` is the original working directory. `verified_task_dir` is the dedicated directory that passed the ownership checks. The `statistics` object names the measured path and reports `measured`, `partial` (a lower bound), or `not_measured` (null counts). Legacy `project_size_bytes` still covers the original working directory. Use `cwd_stats_status` to interpret that field.

Folder cleanup covers the **whole task directory**, including hidden files, empty directories, `work` and `outputs`. Current/shared workspaces, registered projects, linked task directories, the workspace root and date-level parent folders are protected. A chat’s original working directory alone does not authorize removing it.

The scanner supports plain `.jsonl` and Zstandard-compressed `.jsonl.zst`. For compressed logs it uses an available Python Zstandard decoder, the `zstd` executable, or a Node runtime with Zstandard support. Incomplete ownership evidence is reported. Results describe the local machine and selected Codex profile.

## Command-line use

These macOS examples require Python 3.9 or newer. Run them from the repository root of the `macos` branch or from the installed skill directory. For Windows PowerShell, see the [Windows README](https://github.com/notforofficial/codex-cleaner/blob/windows/README.md).

```sh
python3 scripts/codex_cleaner.py scan --json
python3 scripts/codex_cleaner.py orphans --json
python3 scripts/codex_cleaner.py clean --session-ids FULL_CHAT_UUID --target both --delete-thread --json
```

The third command previews native conversation deletion and a move of its dedicated folder to Trash. Replace the illustrative ID with a full ID from your scan. Read the plan, including its paths and descendants. To apply the same approved plan, repeat the command with the token from its `expect` field:

```sh
python3 scripts/codex_cleaner.py clean --session-ids FULL_CHAT_UUID --target both --delete-thread --json --yes --expect TOKEN_FROM_PREVIEW
```

To preview a verified orphan folder instead, use its exact absolute path from `orphans`:

```sh
python3 scripts/codex_cleaner.py clean --project "/absolute/path/from/orphans" --files-only --json
```

| Option | Use |
| --- | --- |
| `--session-ids ID [ID ...]`, `--session-id PREFIX` | Select exact archive IDs, or one unambiguous prefix. |
| `--title TEXT`, `--archive-file NAME` | Select one unambiguous title or archive filename match. |
| `--index N`, `--indexes N,M` | Select rows in the current archive scan. For a list already shown to a user, retain the full IDs. |
| `--project PATH`, `--projects PATH [PATH ...]` | Select one or more verified orphan directories. |
| `--target archive\|project\|both` | Choose transcript, dedicated directory, or both. `--conversation-only` and `--files-only` are the single-target shortcuts. |
| `--codex-home DIR`, `--archive-dir DIR`, `--codex-root DIR`, `--trash-dir DIR` | Global options, placed **before** the subcommand. Defaults come from `CODEX_HOME` (or `~/.codex`), its `archived_sessions` subdirectory, `~/Documents/Codex` and the platform Trash behavior above. A separate `CODEX_SQLITE_HOME` is respected for the thread database. |
| `--json`, `--help` | Print structured output or see the subcommand’s options. |

### Journals and interrupted operations

On macOS the journal records the Trash destination returned by the system. If the destination cannot be verified, inspect that entry and Finder Trash before retrying.

A native deletion journal records the root ID, the confirmed descendant IDs, and the result of checking the local thread index. Review any remaining IDs or an unreadable index before considering another action.

An applied cleanup returns a journal path under `$CODEX_HOME/codex-cleaner/journals/`. Each entry identifies the file or thread, its disposition, progress and, where available, its recovery destination. If an action fails, inspect the journal and both locations before retrying. Earlier steps may already have completed. Finder Trash and private recovery directories retain moved files until you remove them.

### Compatibility and validation

Native chat deletion requires a compatible local Codex CLI with UUID-based deletion and a readable matching thread store. Local inventory and file disposal use Python and OS facilities. Ownership checks depend on the local Codex storage layout; an unrecognized layout can prevent directory cleanup. The skill reads local metadata and archive logs. Treat exported scans and journals as personal data because they can reveal paths, titles or chat IDs.

The regression suite uses temporary profiles and synthetic conversations. Native chat deletion and the macOS Trash bridge are exercised using test doubles.

```sh
python3 -m unittest discover -s tests -q
```

## Credits and license

This revision builds on the original MIT-licensed Codex Cleaner by manganeseboy and contributors. [Upstream repository](https://github.com/manganeseboy/codex-cleaner) · [MIT license](LICENSE)
