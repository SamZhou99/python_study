# B 站资源下载器（tkinter GUI）

基于 Python + tkinter 的桌面小工具，解析 B 站视频链接后可下载**仅音频**或**音视频合并 MP4**。

## 功能

- 一键「粘贴」剪贴板链接；解析 BV / AV / 短链（b23.tv），展示标题、UP主、时长、分 P
- 多 P 视频可选择分集下载
- MP3 转码 / MP4 回退转码阶段实时显示转码进度（已处理时长 / 总时长）
- 两种模式：
  - **仅音频**：输出 M4A（直接拷贝）或 MP3（libmp3lame 转码）
  - **视频**：自动下载最高可用视频档 + 音频档，ffmpeg 合并为 MP4（先尝试流拷贝，失败回退转码）
- 多 CDN 源自动兜底；下载进度条、大小与实时日志
- 可选填登录 Cookie（SESSDATA 等），未登录通常只能下较低清晰度

## 目录结构

```
下载B站资源/
├── main.py          # tkinter GUI 入口
├── bilibili.py      # 解析、下载、ffmpeg 合并核心逻辑
├── 运行.bat         # 双击启动 GUI
├── 编译成EXE.bat    # 双击打包为 exe
├── requirements.txt
├── B站资源下载器.spec  # PyInstaller 打包配置（打包后生成）
└── dist/           # 打包输出目录，内含 B站资源下载器.exe
```

## 运行环境

- Python 3.10+（开发环境 3.14）
- 依赖：`requests`（已随 requirements.txt 列出）
- 音视频合并 / 音频转码需要 **ffmpeg**：优先读取系统 PATH；找不到时使用
  `D:\Download\ffmpeg-2021-04-28-git-1ab74bc193-full_build\bin\ffmpeg.exe`。
  若路径不同，可把 `ffmpeg.exe` 加入系统 PATH，或修改 `bilibili.py` 中的 `FFMPEG_FALLBACK`。

## 启动方式

**方式一：双击批处理（推荐）**

- `运行.bat`：直接启动 GUI，无需手动敲命令
- `编译成EXE.bat`：自动安装 PyInstaller 并打包，生成单文件无控制台的 `dist\B站资源下载器.exe`

**方式二：命令行启动**

```bat
cd /d D:\www\python\py3\下载B站资源
D:\Users\123\AppData\Local\Programs\Python\Python314\python.exe main.py
```

或先安装依赖：

```bat
D:\Users\123\AppData\Local\Programs\Python\Python314\python.exe -m pip install -r requirements.txt -i https://mirrors.aliyun.com/pypi/simple/
```

## 使用步骤

1. 粘贴视频链接，点「解析视频」
2. 选择分 P、下载模式、清晰度、音频质量 / 音频格式
3. 选择保存目录，点「开始下载」
4. 下载完成后可点「打开保存目录」定位文件

## 注意事项

- 高清（1080P 及以上）、大会员专属内容通常需要登录 Cookie，且受账号权限限制；工具只做本地下载，不绕过版权限制。
- 长合集视频体积较大，下载前确认磁盘空间。
- 临时 m4s 文件在任务结束后自动清理；取消下载也会回滚临时目录。
- 若接口返回风控提示，可在 Cookie 框粘贴浏览器中登录后的 `SESSDATA` 等字段再试。
