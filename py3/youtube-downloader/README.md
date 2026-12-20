# YouTube 视频下载工具

基于 Python + [yt-dlp](https://github.com/yt-dlp/yt-dlp) 的视频下载工具（支持 macOS / Windows），带**本地 Web 图形界面**、**Tkinter 桌面窗口**和命令行三种用法，用来下载 YouTube 视频、音频、字幕和播放列表。

- 项目位置：macOS `~/Desktop/www/youtube-downloader`；Windows `D:\www\python\py3\youtube-downloader`
- 默认保存目录：项目目录下的 `downloads/`
- **Windows 启动入口**：双击 `desktop.bat`（桌面窗口）/ `gui.bat`（Web 版）/ `download.bat`（交互式命令行）
- macOS 启动入口：双击 `desktop.command` / `gui.command` / `download.command`
- 虚拟环境：Windows 用 `.venv\Scripts\python.exe`，macOS 用 `.venv/bin/python`
- 首次在 Windows 上运行（当前目录已建好 `.venv`，换机器时执行）：
  ```powershell
  py -3 -m venv .venv
  .venv\Scripts\python -m pip install -r requirements.txt
  ```
- 依赖提示：YouTube 解析需要 **ffmpeg**（合成音视频/提取音频）和 **JS 运行时**（Deno 或 Node），程序会自动探测 `PATH` 与常见安装目录，也可用 `FFMPEG_PATH` / `YTDL_JS_RUNTIME` 环境变量指定

## 功能特性

- **画质选择**：`best / 2160p / 1440p / 1080p / 720p / 480p / 360p`，优先选 mp4 + m4a 组合（兼容性最好）
- **仅下载音频**：支持导出 `mp3 / m4a / wav / flac / opus`，可指定码率
- **字幕**：下载人工字幕 / 自动生成字幕（srt），支持指定语言、嵌入视频
- **附加信息**：把封面图、标题/作者/章节元数据嵌入文件
- **播放列表**：整列表下载或按范围选择（`--items 1-5`）
- **网络适配**：支持 HTTP/SOCKS5 代理、限速、分片并发数调节
- **登录态**：支持 `cookies.txt` 或直接从 Chrome/Safari/Firefox 等浏览器读取 cookies（用于人机验证、年龄限制、会员视频）
- **JS 运行时自动探测**：yt-dlp 解 YouTube 签名 / n 挑战需要 Deno 或 Node，程序会自动查找（`PATH`、`/opt/homebrew/bin`、`~/.deno/bin`、`~/.nvm` 等，也可用环境变量 `YTDL_JS_RUNTIME` 指定），不依赖启动时的 `PATH`
- **批量处理**：多个链接、`--batch-file` 链接清单、`--archive` 下载归档自动跳过已下载
- **中文提示**：常见错误（无法直连、机器人验证、地区限制、403/404 等）会转成中文处理建议
- **可作库调用**：`ytdl` 包提供 `YouTubeDownloader`、`DownloadOptions`，方便以后接 Web / GUI

## 目录结构

```
youtube-downloader/
├── main.py              # 命令行入口
├── gui.py               # Web 图形界面入口（启动本地 Web 服务 + 自动打开浏览器）
├── desktop.py           # Tkinter 原生桌面窗口入口
├── download.command     # macOS 双击运行的交互式命令行脚本
├── gui.command          # macOS 双击启动 Web 图形界面
├── desktop.command      # macOS 双击启动 Tkinter 桌面窗口
├── requirements.txt     # 依赖（yt-dlp[default]、fastapi、uvicorn）
├── ytdl/
│   ├── __init__.py      # 包导出
│   ├── config.py        # 画质预设、格式、ffmpeg 自动探测
│   ├── downloader.py    # 核心下载逻辑（封装 yt-dlp）
│   ├── cli.py           # 参数解析、--info、--check、中文报错提示
│   ├── service.py       # 共享服务层（任务队列、参数校验、网络检测、信息解析）
│   ├── web.py           # Web 图形界面后端（FastAPI 接口）
│   └── web_ui/          # Web 前端页面（原生 HTML / CSS / JS，无构建依赖）
│       ├── index.html
│       ├── style.css
│       └── app.js
├── docs/                # 界面预览截图（desktop-preview*.png）
├── downloads/           # 默认下载目录（运行时自动创建）
└── .venv/               # Python 3.13 虚拟环境（已装好依赖）
```

## 环境说明

| 组件 | 状态 |
| --- | --- |
| Python | 3.13（项目自带 `.venv`，无需额外安装） |
| yt-dlp | 2026.12.12（已装在 `.venv` 中） |
| ffmpeg | 自动探测，当前使用 `~/Desktop/www/ffmpeg/ffmpeg`；也可 `brew install ffmpeg` 或设置环境变量 `FFMPEG_PATH` |

脚本查找 ffmpeg 的优先级：`FFMPEG_PATH` 环境变量 → `PATH` → 本机兜底路径（见 `ytdl/config.py` 的 `EXTRA_FFMPEG_CANDIDATES`）。

## 快速开始

```bash
cd ~/Desktop/www/youtube-downloader

# 1. 先检查环境（Python / yt-dlp / ffmpeg / YouTube 连通性）
.venv/bin/python main.py --check

# 2. 下载视频（默认最高画质 mp4，保存到 downloads/）
.venv/bin/python main.py "https://www.youtube.com/watch?v=xxxxxxxxxxx"
```

也可以双击 `download.command`，按提示输入链接、画质、是否只要音频、代理地址。

## 图形界面（Web GUI）

不需要命令行，双击项目里的 **`gui.command`** 即可：它会启动本地服务并自动用默认浏览器打开页面（默认 `http://127.0.0.1:8765`，端口被占用时自动换下一个空闲端口）。关闭终端窗口（或按 `Ctrl + C`）即停止服务。

手动启动 / 指定参数：

```bash
cd ~/Desktop/www/youtube-downloader

.venv/bin/python gui.py                          # 默认 8765 端口，自动开浏览器
.venv/bin/python gui.py --port 8790              # 指定端口
.venv/bin/python gui.py --port 8790 --no-browser # 不自动开浏览器
.venv/bin/python gui.py --host 0.0.0.0           # 允许同一局域网其他设备访问（默认仅本机）
```

界面功能：

- **顶部状态徽章**：实时显示 yt-dlp 版本、ffmpeg 是否就绪、YouTube 网络连通性（点击可重新检测）
- **视频链接**：支持一次粘贴多个链接（每行一个）、单个视频或播放列表；`⌘/Ctrl + Enter` 快速开始
- **查询信息**：下载前先解析标题、时长、封面、可用清晰度、字幕语言和播放列表条目（不下载）
- **下载设置**：「视频 / 仅音频」切换；画质（最佳/2160p/1440p/1080p/720p/480p/360p）、容器（mp4/mkv/webm）、音频格式（mp3/m4a/wav/flac/opus）与音质、字幕语言、下载字幕 / 自动字幕 / 字幕嵌入视频 / 嵌入封面 / 写入元数据
- **高级设置**（折叠在“高级设置”里）：代理、浏览器 cookies 或 cookies.txt、保存目录、限速、分片并发、文件名模板、播放列表范围、下载整张播放列表、下载归档、强制覆盖、完成后打开下载文件夹
- **下载队列**：任务按顺序执行；卡片实时显示阶段（下载中 / 提取音频 / 合并音视频 / 嵌入字幕…）、进度条、已下载大小、速度、剩余时间；支持**取消、重试、移除、清除已完成**；失败时显示中文错误原因与原始日志；完成后可在卡片里点「在访达中显示」或「查看日志」
- **设置记忆**：所有选项自动保存在浏览器 `localStorage`，下次打开无需重填
- 所有设置项与命令行参数一一对应，使用同一套 `ytdl` 核心逻辑

常见问题：

- **页面打不开**：确认启动 `gui.command` 的终端窗口还开着；看终端打印的实际地址（如果 8765 被占用会自动换端口）
- **无法访问 YouTube**：展开「高级设置」填入代理（如 `http://127.0.0.1:7890` 或 `socks5://127.0.0.1:1080`）后重新检测；本机实测不能直连 YouTube，详见下方网络说明
- **只想用命令行**：完全不受影响，`main.py` 用法不变

## 原生桌面窗口（Tkinter）

不需要浏览器和网络服务，直接开一个 macOS 原生窗口。双击 **`desktop.command`**，或：

```bash
cd ~/Desktop/www/youtube-downloader
.venv/bin/python desktop.py
```

界面与 Web 版功能一致，使用同一套 `ytdl/service.py` 任务队列与下载核心（Python 自带的 tkinter，无需额外安装依赖）：

- **顶部状态**：yt-dlp 版本、ffmpeg 是否就绪、YouTube 连通性（启动自动检测，可点「重新检测」）
- **视频链接**：多行输入，支持一次粘贴/输入多个链接或播放列表；「粘贴」读取剪贴板，「清空」一键清除；`⌘ + Enter` 快速开始
- **查询信息**：弹出窗口显示标题、上传者、时长、上传日期、播放量、可用清晰度、字幕语言；播放列表显示条目列表
- **下载设置**：「视频 / 仅音频」单选切换；画质、容器格式、音频格式、音频质量、字幕语言、下载字幕 / 含自动字幕 / 字幕嵌入视频 / 嵌入封面 / 写入元数据
- **高级设置**：勾选「显示高级设置」后展开（窗口会自动加高，收起后恢复）：代理、Cookies 来源浏览器 / cookies.txt（「浏览…」选择）、保存目录（「选择…」/「打开」）、限速、分片并发、文件名模板、播放列表范围、下载整个播放列表、跳过已下载（归档）、覆盖已存在文件、完成后打开下载文件夹
- **下载队列**：每个任务一张卡片，实时显示状态图标、标题、阶段、进度条（等待数据时显示滚动动画）、已下载/总量、速度、剩余时间；支持**取消、重试、移除、清除已完成**；完成后可点「在访达中显示」；点「日志」打开日志窗口并实时追加；失败时在卡片内用红字显示中文原因
- **设置记忆**：所有选项保存在 `~/Library/Application Support/YouTube Downloader/settings.json`（可用环境变量 `YTDL_SETTINGS_FILE` 覆盖路径），下次打开自动恢复
- **深色/浅色外观**：跟随系统外观自动适配输入框与日志窗口配色
- **退出提示**：还有任务在下载或排队时关闭窗口会先确认

常见问题：

- **无法访问 YouTube**：展开高级设置填好代理后点右上角「重新检测」，变绿即可下载
- **想用 Web 版或命令行**：分别运行 `gui.command` / `download.command`，互不影响

### ⚠️ 关于网络（代理）

当前这台 Mac 实测**无法直连 YouTube**（连接被重置），需要走代理才能下载。两种方式任选其一：

```bash
# 方式一：命令行参数（端口按自己代理软件的实际情况改）
.venv/bin/python main.py --proxy http://127.0.0.1:7890 "https://www.youtube.com/watch?v=xxxxxxxxxxx"
.venv/bin/python main.py --proxy socks5://127.0.0.1:1080 "https://www.youtube.com/watch?v=xxxxxxxxxxx"

# 方式二：设置环境变量（yt-dlp 会自动读取，对当前终端窗口生效）
export HTTPS_PROXY=http://127.0.0.1:7890
.venv/bin/python main.py "https://www.youtube.com/watch?v=xxxxxxxxxxx"
```

常见代理软件的本地 HTTP 端口：Clash `7890`、Clash Verge `7897`、V2RayN `10809`、Shadowsocks `1080`（以软件设置为准）。

## 常用示例

```bash
PY=.venv/bin/python

# 最高画质（默认）
$PY main.py "URL"

# 指定画质与容器
$PY main.py -q 1080p "URL"
$PY main.py -q 720p --container mkv "URL"

# 只要音频
$PY main.py -x "URL"                              # 默认 mp3（最佳质量）
$PY main.py -x --audio-format m4a "URL"           # 无损提取 m4a，不转码
$PY main.py -x --audio-format mp3 --audio-quality 192 "URL"

# 字幕：下载人工字幕 + 自动字幕（默认语言 zh-Hans,zh-Hant,zh,en）
$PY main.py --subs --auto-subs "URL"
$PY main.py --subs --sub-langs "zh-Hans,en" "URL"
$PY main.py --embed-subs --embed-thumbnail --embed-metadata "URL"   # 字幕/封面/元数据全部嵌入视频

# 播放列表
$PY main.py --playlist "https://www.youtube.com/playlist?list=xxxx"
$PY main.py --items "1-5" "https://www.youtube.com/playlist?list=xxxx"
$PY main.py --items "1,3,7-10" "https://www.youtube.com/playlist?list=xxxx"

# 只查看视频信息和可用画质，不下载
$PY main.py --info "URL"

# 一次下载多个 / 从文件批量读取（每行一个链接，# 开头为注释）
$PY main.py "URL1" "URL2"
$PY main.py --batch-file urls.txt

# 自定义保存目录 / 文件名模板
$PY main.py -o ~/Downloads/YouTube "URL"
$PY main.py --filename "%(upload_date)s - %(title).80B [%(id)s].%(ext)s" "URL"

# 网络相关：代理、限速 2MB/s、分片并发 2
$PY main.py --proxy http://127.0.0.1:7890 --rate-limit 2M --concurrent-fragments 2 "URL"

# 人机验证 / 年龄限制 / 需要登录：读取浏览器 cookies（Chrome 需先退出或允许钥匙串访问）
$PY main.py --cookies-from-browser chrome "URL"
$PY main.py --cookies-from-browser safari "URL"
$PY main.py --cookies ~/cookies.txt "URL"

# 用归档文件记录已下载的视频，重复运行自动跳过
$PY main.py --archive "URL"           # 默认写 downloads/archive.txt
$PY main.py --archive my_archive.txt "URL"

# 强制重新下载覆盖已存在的文件
$PY main.py --force "URL"
```

## 参数一览

| 参数 | 说明 |
| --- | --- |
| `URL...` | YouTube 视频或播放列表链接，可多个 |
| `--check` | 检查运行环境与 YouTube 连通性 |
| `--info` | 只查询视频信息与可用画质 |
| `--version` | 显示版本号 |
| `-q, --quality` | 画质：`best`（默认）、`2160p`、`1440p`、`1080p`、`720p`、`480p`、`360p` |
| `--container` | 视频容器：`mp4`（默认）、`mkv`、`webm` |
| `-x, --audio-only` | 只下载音频 |
| `--audio-format` | 音频格式：`mp3`（默认）、`m4a`、`wav`、`flac`、`opus` |
| `--audio-quality` | 音频质量，默认 `0`（最佳）；可选 `320/256/192/128/96` |
| `--subs` | 下载人工字幕 |
| `--auto-subs` | 同时下载自动生成字幕 |
| `--sub-langs` | 字幕语言，逗号分隔，默认 `zh-Hans,zh-Hant,zh,en` |
| `--embed-subs` | 字幕嵌入视频（mp4/mkv/webm） |
| `--embed-thumbnail` | 封面嵌入文件 |
| `--embed-metadata` | 写入元数据与章节 |
| `--playlist` | 下载整个播放列表（默认只下单个视频） |
| `--items` | 播放列表范围，如 `1-5`、`1,3,7-10`（自动启用播放列表模式） |
| `--proxy` | 代理地址，如 `http://127.0.0.1:7890`、`socks5://127.0.0.1:1080` |
| `--cookies` | `cookies.txt` 文件路径 |
| `--cookies-from-browser` | 从浏览器读取 cookies：`chrome/safari/firefox/edge/brave/chromium/opera/vivaldi` |
| `--rate-limit` | 限速，如 `2M`、`500K` |
| `--concurrent-fragments` | 分片并发数，默认 `4` |
| `-o, --output-dir` | 保存目录，默认项目下 `downloads/` |
| `--filename` | 文件名模板（yt-dlp outtmpl 语法） |
| `--force` | 覆盖已存在的同名文件 |
| `--archive [FILE]` | 下载归档文件，重复运行跳过已下载（默认 `downloads/archive.txt`） |
| `--batch-file` | 从文本文件读取链接，每行一个 |
| `-v, --verbose` | 输出 yt-dlp 调试日志 |

## 作为 Python 库调用

```python
from pathlib import Path
from ytdl import DownloadOptions, YouTubeDownloader

downloader = YouTubeDownloader(DownloadOptions(
    output_dir=Path("~/Downloads/YouTube"),
    quality="1080p",
    proxy="http://127.0.0.1:7890",
    embed_metadata=True,
))
result = downloader.download_one("https://www.youtube.com/watch?v=xxxxxxxxxxx")
if result.ok:
    print(result.title, result.files)
else:
    print("失败:", result.error)
```

## 常见问题

**1. 报“网络连接失败 / 超时 / 连接被重置”**
当前网络无法直连 YouTube，请加 `--proxy` 或设置 `HTTPS_PROXY` 环境变量（见上文）。用 `--check` 可以先确认环境与连通性。

**2. 提示需要登录验证（Sign in to confirm you're not a bot）**
YouTube 风控时会要求登录 cookies：在桌面窗口「高级设置 → Cookies 来源」选 Chrome（或用 `--cookies-from-browser chrome` / `--cookies cookies.txt`）。注意两点：① 必须先安装 JS 运行时（本机已通过 `brew install deno` 安装 Deno，程序会自动探测并传给 yt-dlp），否则带 cookies 时 yt-dlp 解不出签名挑战，只会拿到故事板格式而报“所选画质不可用”；② 代理出口 IP 风控严格时，换一个 Fastfly 节点（优先住宅/原生 IP）也能直接解决。

**3. 年龄限制 / 私享视频 / 会员专属**
同样需要已登录且有权限账号的 cookies，配合 `--cookies-from-browser` 或 `--cookies`。

**4. 画质最高只有 720p 或 360p？**
YouTube 的 1080p 及以上是“视频流 + 音频流”分离的，需要 ffmpeg 合并。本机已自动探测到 `~/Desktop/www/ffmpeg/ffmpeg`，`--check` 能确认是否可用。某些视频本身最高就只有 720p，可用 `--info` 查看 `可用画质`。

**5. 报“所选画质不可用”（Requested format is not available）**
两个常见原因：① 该视频本身没有所选清晰度（改选“最佳”即可）；② 开了浏览器 Cookies 但缺少 JS 运行时——yt-dlp 带 cookies 时会走 web 客户端，需要 Deno/Node 解 YouTube 的签名/n 挑战，没有运行时就解不出带 URL 的格式，YouTube 只剩 4 个故事板（storyboard），于是报格式不可用。本机已安装 Deno，程序会自动探测并传入 `js_runtimes`；若确实找不到 JS 运行时，程序会自动去掉 cookies 再试一次（但可能因此触发机器人验证）。自查：`.venv/bin/python -c "from ytdl.config import find_js_runtime; print(find_js_runtime())"` 应输出 `('deno', '/opt/homebrew/bin/deno')`。

**6. yt-dlp 失效或报 403**
YouTube 改动频繁，先更新 yt-dlp：

```bash
.venv/bin/pip install -U "yt-dlp[default]"
```

**7. 提示找不到 ffmpeg**
`brew install ffmpeg`，或设置 `export FFMPEG_PATH=/path/to/ffmpeg`（也可以把 ffmpeg 放到 `PATH` 里）。

**8. 下载中断了怎么办？**
直接重新运行同一条命令即可，`.tmp/` 里的分片会自动续传；下载完成后文件会移到 `downloads/` 根目录，`.tmp/` 只存放临时文件。

**9. 合规提醒**
请仅下载你自己拥有、已获授权或允许下载的内容，并遵守 YouTube 服务条款及所在地法律法规。

## 说明

- 开发时这台 Mac 无法直连 YouTube，因此下载主流程用本机临时 HTTP 服务做了端到端验证（视频下载与落盘、mp3 音频提取、404 错误提示、环境检查），实际 YouTube 链接需要配置可用的代理后使用。
- 后续如果想做网页版 / 图形界面，`ytdl/downloader.py` 可以直接复用，只需在外面套一层 FastAPI/Flask 或前端页面。