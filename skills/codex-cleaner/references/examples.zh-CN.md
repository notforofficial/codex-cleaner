# Codex Cleaner 使用示例

本文对应 Windows 0.2.1。请按操作系统选择技能目录。[Windows 技能（windows-v0.2.1）](https://github.com/notforofficial/codex-cleaner/tree/windows-v0.2.1/skills/codex-cleaner) · [macOS 技能（macos-v0.2.1）](https://github.com/notforofficial/codex-cleaner/tree/macos-v0.2.1/skills/codex-cleaner)

## 第一次只查看

运行 `orphans --json`，看每一项的 `path`、`status` 和 `reason`。仅有历史映射的目录显示为 `unknown`。要预览可处理的整目录，复制 `orphan` 行的完整路径，再运行 `clean --project PATH --files-only --json`。预览不会移动文件。

## 七种可以直接对 Codex 说的话

把「A」替换成归档对话的标题。编号指刚才显示的那份列表。

| 你想做什么 | 可以这样说 |
| --- | --- |
| 只查看归档 | 用 $codex-cleaner 列出已归档的对话、工作目录和可统计的文件大小。 |
| 找出残留目录 | 找出对话已经删了、文件夹还在的任务，按大小列出。把归属不明的单独列出来。 |
| 只清理文件夹 | 把已归档对话「A」独占的整个任务文件夹移到系统回收站，保留对话。 |
| 只删除对话 | 永久删除已归档对话「A」，保留它的任务文件夹。先列出会一起删除的子对话。 |
| 删除对话并回收文件 | 永久删除已归档对话「A」，把整个任务文件夹移到系统回收站，包括 work 和 outputs。 |
| 批量清理 | 把刚才列表里第 2、4、6 个已确认的残留任务文件夹整体移到系统回收站。先让我核对完整路径。 |
| 全部永久删除 | 永久删除已归档对话「A」和它独占的整个任务文件夹，文件也不进回收站。先给我看预览。 |

核对预览中的对话、子对话、目录和去向后，回复 **“确认，按刚才的预览执行。”** 如果只想找文件，说“只查看”即可。技能在对话中运行；使用 Codex 桌面端自带的归档或删除按钮不会触发这套清理流程。

## 能选择哪些清理方式

Windows 默认使用真正的**系统回收站**，将选中的整个任务目录一次回收，包括 `work`、`outputs`、隐藏文件和空目录。可通过 Windows Shell 的“还原”，把精确匹配的回收条目整体恢复到原位置。macOS 仍使用系统废纸篓，其他平台仍使用 `~/Documents/Codex_Trash`。显式指定 `--trash-dir` 时改用自定义回收目录；`--permanent` 仍表示明确选择永久删除。回收的文件仍占用磁盘空间，直至清空相应位置。文件夹和对话的处置方式可以分别指定。

Windows 项目无法回收、系统试图永久删除或用户取消时，会安全失败，绝不自动改为永久删除。结果未知或失败时，不宣称成功，也不自动重试；先核对源路径、回收站和日志中的回收目的地证据。

| 希望的结果 | `clean` 的选项 |
| --- | --- |
| 只将整个任务目录移入回收位置 | `--files-only` |
| 只将本地归档日志文件移入回收位置 | `--conversation-only` |
| 将本地归档日志和任务目录一起移入回收位置 | `--target both` |
| 通过 Codex 永久删除归档对话，保留任务目录 | `--conversation-only --delete-thread` |
| 通过 Codex 永久删除归档对话，同时回收任务目录 | `--target both --delete-thread` |
| 永久删除整个任务目录，保留对话 | `--files-only --permanent` |
| 通过 Codex 永久删除对话，并永久删除整个任务目录 | `--target both --permanent` |

回收本地归档日志仅移动对应文件。需要正式删除对话时，工具调用官方 Codex CLI，先列出会随之删除的子对话与附属对话，再交由 Codex 处理相关记录。永久删除的对话或文件无法通过本工具恢复。对已确认的残留目录，可以单独选择文件夹；它的原对话已不在本机记录中。

还原示例：“根据这次回收日志核对原路径和回收目的地，只还原精确匹配的那个任务目录到原位置。”使用 Shell“还原”前应核对具体条目，不能仅凭相似名称选择或一次还原整个回收站。回收日志只记录操作，不会自行还原目录，也不能恢复永久删除的对话。

## 独立任务根目录

例如：“任务目录在 `E:\Codex`，请以它为根目录运行 `scan` 和 `orphans`，只查看。选中目录后先给我看整个目录进入系统回收站的预览。”默认的 `~/Documents/Codex` 不会自动扫描这个独立根目录。命令行每一步都要把 `--codex-root 'E:\Codex'` 放在子命令之前；目录仍须通过日期结构和归属检查。

[Windows 中文说明](https://github.com/notforofficial/codex-cleaner/blob/windows-v0.2.1/README.zh-CN.md) 提供完整 PowerShell 示例：设置现有 Python 与技能路径，运行 `scan`/`orphans`，生成 `clean` 预览，核对 `expect`，再单独执行已确认的计划。
