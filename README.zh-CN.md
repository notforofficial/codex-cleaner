# Codex Cleaner

在 Codex 里用中文查找已经没有本地对话记录的任务文件夹，查看占用空间，然后决定怎样清理。对于仍在归档区的对话，可以单独处理对话、单独处理文件，或一次处理两者。每次清理都先显示完整路径和处置方式，等你确认后才执行。[English README](README.md)

## 按操作系统安装

两个版本在 Codex 里都叫 `$codex-cleaner`。在要清理的电脑上，复制对应系统的那一句到 Codex。

**macOS · v0.2.1**　默认将整个任务文件夹移到访达废纸篓。[Mac 技能目录](https://github.com/notforofficial/codex-cleaner/tree/macos/skills/codex-cleaner) · [Mac 使用示例](skills/codex-cleaner/references/examples.zh-CN.md)

```text
用 $skill-installer 安装 https://github.com/notforofficial/codex-cleaner/tree/macos/skills/codex-cleaner
```

**Windows**　整个任务文件夹默认作为一个条目移到 Windows 系统回收站。在回收站右键该条目，选择“还原”即可放回原路径。Windows v0.2.1 的发行记录包含 C 盘和 E 盘的原位还原测试。[Windows 中文说明](https://github.com/notforofficial/codex-cleaner/blob/windows/README.zh-CN.md) · [Windows 使用示例](https://github.com/notforofficial/codex-cleaner/blob/windows/skills/codex-cleaner/references/examples.zh-CN.md)

```text
用 $skill-installer 安装 https://github.com/notforofficial/codex-cleaner/tree/windows/skills/codex-cleaner
```

安装后，在下一轮对话里试一句：

> 用 $codex-cleaner 找出原对话已不存在的任务文件夹，按占用空间从大到小列出来，只查看。

也可以从对应平台的分支把整个 `skills/codex-cleaner` 目录复制到本机的 `$CODEX_HOME/skills/` 下。默认个人技能库为 Mac 的 `~/.codex/skills/` 或 Windows 的 `%USERPROFILE%\.codex\skills\`。

运行随技能提供的脚本需要 Python 3.9 或更高版本。永久删除对话还需要本机可用的官方 `codex` 命令，且该版本须支持按 UUID 执行 `codex delete`。解读压缩日志时，工具会依次尝试 Python 的 Zstandard 解码库、`zstd` 命令或具备 Zstandard 支持的 Node.js。遇到影响目录归属判断的读取问题，扫描结果会说明原因。

在合成资料上运行只读清单，得到下面两行（路径只显示目录名）。

| 任务目录 | 状态 | 文件数 | 字节 |
| --- | --- | ---: | ---: |
| `draft-a` | `orphan` | 1 | 12 |
| `draft-b` | `unknown` | 1 | 7 |

`draft-a` 仍有当前目录映射，原对话已不在本机记录中，可以选择整个目录进入预览。`draft-b` 只在旧备份里出现，仍可查看大小，归属待核实。只想处理某个任务里的预览图或缓存时，请使用任务内文件清理流程。

## Mac 上可以直接对 Codex 说的话

把「A」替换成归档对话的标题。编号指刚才显示的那份列表。

| 你想做什么 | 可以这样说 |
| --- | --- |
| 只查看归档 | 用 $codex-cleaner 列出已归档的对话、工作目录和可统计的文件大小。 |
| 找出残留目录 | 找出对话已经删了、文件夹还在的任务，按大小列出。把归属不明的单独列出来。 |
| 只清理文件夹 | 把已归档对话「A」独占的整个任务文件夹移到废纸篓，保留对话。 |
| 只删除对话 | 永久删除已归档对话「A」，保留它的任务文件夹。先列出会一起删除的子对话。 |
| 删除对话并回收文件 | 永久删除已归档对话「A」，把整个任务文件夹移到废纸篓，包括 work 和 outputs。 |
| 批量清理 | 把刚才列表里第 2、4、6 个已确认的残留任务文件夹整体移到废纸篓。先让我核对完整路径。 |
| 全部永久删除 | 永久删除已归档对话「A」和它独占的整个任务文件夹，文件也不进废纸篓。先给我看预览。 |

核对预览中的对话、子对话、目录和去向后，回复 **“确认，按刚才的预览执行。”** 如果只想找文件，说“只查看”即可。技能在对话中运行；使用 Codex 桌面端自带的归档或删除按钮不会触发这套清理流程。

## 怎样判断目录是否可以清理

`scan` 从本地归档日志中读取标题、对话 ID 和当时的工作目录，支持普通 `.jsonl` 和压缩的 `.jsonl.zst`。中英文标题均可搜索。扫描表的 `Shared cwd` 是归档记录共用同一工作目录的数量；执行清理时还会核对活跃对话和正式登记的项目。工作目录位于任务根目录以外时，扫描不会递归统计该目录的大小。

查看 `scan --json` 的 `cwd`（原工作目录）、`verified_task_dir`（已核实的任务目录）和 `statistics.path`（实际统计路径）。有专属任务目录时优先显示其占用。`statistics.status` 为 `measured` 时，零字节表示已测得为空或文件长度为零。`partial` 表示已计入的下限，`not_measured` 的数量为 `null`。旧字段 `project_size_bytes` 仍对应原工作目录，请结合 `cwd_stats_status` 使用。

`orphans` 从磁盘上的 `~/Documents/Codex/YYYY-MM-DD/任务目录` 出发，核对 Codex 保存的专用输出目录映射、活跃和归档记录、桌面索引与项目根目录。结果按证据分两类：

| 状态 | 意义与可用操作 |
| --- | --- |
| `orphan` | 当前映射仍指向这个目录，本机记录中已找不到原对话，且目录通过独占性检查。可以选择整个文件夹进入清理预览。 |
| `unknown` | 记录缺失、目录存在冲突或证据不完整。可查看路径、原因和可统计的占用空间；工具会拒绝自动清理。 |

目录的日期和名称本身不足以证明原对话已删除。活跃对话仍使用的目录、共享目录、已注册项目、Git 项目、符号链接、任务总目录和日期父目录都受保护。选中某个任务文件夹后，会处理它的整个目录树，包括隐藏文件、空目录、`outputs` 和 `work`。本机扫描不能验证云端或其他电脑的记录。

## 能选择哪些清理方式

Mac 版默认把文件夹整体移入系统废纸篓，可在访达中查看。若指定全局选项 `--trash-dir`，则移入你选的普通目录。回收的文件仍占用磁盘空间。文件夹与对话的处置方式可以分别指定。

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

## 用命令行预览与执行

以下示例适用于 Mac，可在 `macos` 分支的仓库根目录或已安装的技能目录运行。Windows 的 PowerShell 命令及自定义盘符示例见 [Windows 中文说明](https://github.com/notforofficial/codex-cleaner/blob/windows/README.zh-CN.md)。

```sh
python3 scripts/codex_cleaner.py scan --json
python3 scripts/codex_cleaner.py orphans --json
python3 scripts/codex_cleaner.py clean --help
```

例如，先从 `scan --json` 复制完整的 `session_id`。把下面的 `FULL_SESSION_ID` 换成该 ID，预览“永久删除对话，但只把文件夹移到回收位置”：

```sh
python3 scripts/codex_cleaner.py clean --session-ids FULL_SESSION_ID --target both --delete-thread --json
```

预览会显示文件路径、处置方式和关联的子对话 ID。核对后，把结果中的 `expect` 值替换到下一条命令的 `PREVIEW_TOKEN` 位置，保持原选择和选项一致：

```sh
python3 scripts/codex_cleaner.py clean --session-ids FULL_SESSION_ID --target both --delete-thread --json --yes --expect PREVIEW_TOKEN
```

如果对话已不存在，从 `orphans --json` 输出中选取状态为 `orphan` 的绝对目录路径，用 `clean --project "绝对目录路径" --files-only --json` 生成预览。多个目录使用 `--projects`，逐个用引号包住路径。没有 `--yes` 的 `clean` 只生成预览；正式执行还须提供匹配的 `--expect`。若相同编号已指向另一条对话，或路径、归属、关联子对话、处置范围等发生变化，请核对新的预览再确认。

### 选择与路径选项

| 选项 | 用途 |
| --- | --- |
| `--session-ids ID [ID ...]`、`--session-id PREFIX` | 按一个或多个完整对话 ID 选择，或按唯一 ID 前缀选择。 |
| `--index N`、`--indexes 2,4,6` | 按当前扫描结果中的序号选取一条或多条归档记录。保留旧列表时，使用其中的完整 ID 可避免序号变化。 |
| `--title TEXT`、`--archive-file NAME` | 用唯一匹配的标题关键词或归档文件名（也支持唯一文件名前缀）选择记录。 |
| `--project PATH`、`--projects PATH [PATH ...]` | 按绝对路径选择一个或多个通过独占性检查的残留任务目录。 |
| `--target archive`、`--target project`、`--target both` | 限定操作对象。`--conversation-only` 和 `--files-only` 分别等同前两种。按归档记录选择时默认处理两者；按残留目录选择时默认只处理目录。 |
| `--json` | 以 JSON 输出扫描结果、预览或执行结果。 |

下列全局选项放在 `scan`、`orphans` 或 `clean` **之前**：

| 选项 | 默认值与用途 |
| --- | --- |
| `--codex-home PATH` | Codex 数据目录。默认读 `CODEX_HOME`，未设置时使用 `~/.codex`。若配置了 `CODEX_SQLITE_HOME`，工具在该位置查找版本化状态数据库。 |
| `--archive-dir PATH` | 默认为所选 Codex 数据目录下的 `archived_sessions`。 |
| `--codex-root PATH` | 默认为 `~/Documents/Codex`。自定义根目录后仍会检查日期目录结构、项目占用和任务归属。 |
| `--trash-dir PATH` | 指定自定义回收目录，覆盖平台默认回收位置。永久删除操作仍按预览直接执行。 |

## 执行记录与中断恢复

正式删除后，日志记录根对话、预览中列出的子对话和本机索引复核结果。如果索引里还有相应记录，或复核无法完成，查看日志里的详情后再决定下一步。

在 macOS 上，回收的目标路径来自系统回执。若系统没有返回可核实的去向，先检查本次日志与废纸篓，再判断该项是否已经移动。

每次执行都会在所选 Codex 数据目录的 `codex-cleaner/journals/` 下记录 JSON 日志。清理分多步时，先处理文件，再执行所选的原生对话删除。日志会逐项记录原路径、可取得的回收目的地、对话 ID 和执行状态。

如果操作中断，先打开命令输出的日志。已完成的移动可在记录的目的地核对；标记为已开始或失败的项目需要同时检查原路径和回收位置。确认剩余项目后，为这些项目重新生成预览。这样可以保留先前步骤的结果，也能避免重复执行已经完成的删除。

## 开发与许可

在仓库根目录运行 `python3 -B -m unittest discover -s tests -q` 进行回归测试。本项目基于 manganeseboy 的 Codex Cleaner 修订，采用 MIT 许可证。[上游项目](https://github.com/manganeseboy/codex-cleaner) · [许可证](LICENSE)
