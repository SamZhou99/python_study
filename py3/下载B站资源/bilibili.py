# -*- coding: utf-8 -*-
"""
B 站资源解析与下载核心模块
- 通过官方 web API 获取视频信息、音视频流地址
- 后台线程调用，进度/日志通过回调回传 GUI
- 合并音视频、音频转码依赖本机 ffmpeg
"""

import os
import re
import subprocess
import shutil
import dataclasses
from typing import Callable, Optional

import requests

UA = ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36")

# 清晰度 id -> 显示名
QUALITY_MAP = {
    127: "杜比视界",
    120: "4K 超清",
    116: "1080P 60帧",
    112: "1080P 高码率",
    80: "1080P 高清",
    64: "720P 高清",
    32: "480P 标清",
    16: "360P 流畅",
}

# 已知 ffmpeg 备用路径（PATH 找不到时使用）
FFMPEG_FALLBACK = r"D:\Download\ffmpeg-2021-04-28-git-1ab74bc193-full_build\bin\ffmpeg.exe"


class BilibiliError(Exception):
    """业务异常，信息可直接展示给用户"""


@dataclasses.dataclass
class Part:
    """分 P 信息"""
    cid: int
    title: str
    duration: int


@dataclasses.dataclass
class Stream:
    """一条音/视频流"""
    stream_id: int
    bandwidth: int
    codecs: str
    width: int
    height: int
    base_url: str
    backup_urls: list


@dataclasses.dataclass
class VideoInfo:
    bvid: str
    aid: int
    title: str
    owner: str
    duration: int
    parts: list          # list[Part]
    videos: list         # list[Stream]
    audios: list         # list[Stream]


def extract_ids(url: str) -> dict:
    """从链接中提取 bvid / aid，兼容短链（短链需先请求跳转）"""
    url = url.strip()
    bv = re.search(r"[Bb][Vv]1[0-9A-Za-z]{9,10}", url)
    av = re.search(r"av(\d+)", url, re.IGNORECASE)
    aid = re.search(r"[?&]aid=(\d+)", url)

    bvid = bv.group(0) if bv else None
    aid_val = None
    if av:
        aid_val = int(av.group(1))
    elif aid:
        aid_val = int(aid.group(1))

    if not bvid and not aid_val:
        raise BilibiliError("无法从链接中识别 BV 号或 AV 号，请检查链接是否正确")
    return {"bvid": bvid, "aid": aid_val}


def _headers(cookie: str = "") -> dict:
    h = {"User-Agent": UA, "Referer": "https://www.bilibili.com/"}
    if cookie:
        h["Cookie"] = cookie.strip()
    return h


def _get_json(url: str, cookie: str, params: Optional[dict] = None) -> dict:
    try:
        resp = requests.get(url, params=params, headers=_headers(cookie),
                            timeout=20, allow_redirects=True)
        resp.raise_for_status()
        data = resp.json()
    except requests.RequestException as e:
        raise BilibiliError(f"网络请求失败: {e}")
    except ValueError:
        raise BilibiliError("接口返回格式异常（可能被风控或需要登录 Cookie）")
    if data.get("code") != 0:
        raise BilibiliError(f"接口报错: {data.get('code')} {data.get('message')}")
    return data["data"]


def fetch_video_info(url: str, cookie: str = "") -> VideoInfo:
    """解析视频：标题、UP主、分 P、可用音视频档"""
    ids = extract_ids(url)

    # 短链 b23.tv 需要跟随重定向拿到真实地址
    if "b23.tv" in url and not ids["bvid"] and not ids["aid"]:
        try:
            r = requests.get(url, headers={"User-Agent": UA},
                             timeout=20, allow_redirects=True)
            ids = extract_ids(r.url)
        except requests.RequestException as e:
            raise BilibiliError(f"短链跳转失败: {e}")

    params = {}
    if ids["bvid"]:
        params["bvid"] = ids["bvid"]
    else:
        params["aid"] = ids["aid"]

    data = _get_json("https://api.bilibili.com/x/web-interface/view", cookie, params)

    parts = [
        Part(cid=p["cid"], title=p["part"] or f"P{i + 1}", duration=p["duration"])
        for i, p in enumerate(data.get("pages", []))
    ]
    if not parts:
        raise BilibiliError("该视频没有可下载的分 P")

    bvid = data["bvid"]
    first_cid = parts[0].cid
    play = _get_json(
        "https://api.bilibili.com/x/player/playurl",
        cookie,
        {
            "bvid": bvid,
            "cid": first_cid,
            "qn": 127,
            "fnval": 16,
            "fnver": 0,
            "fourk": 1,
        },
    )

    dash = play.get("dash") or {}
    videos, audios = [], []
    for v in dash.get("video", []):
        videos.append(Stream(
            stream_id=v["id"], bandwidth=v.get("bandwidth", 0),
            codecs=v.get("codecs", ""), width=v.get("width", 0),
            height=v.get("height", 0), base_url=v["baseUrl"],
            backup_urls=v.get("backupUrl", []),
        ))
    for a in dash.get("audio", []):
        audios.append(Stream(
            stream_id=a["id"], bandwidth=a.get("bandwidth", 0),
            codecs=a.get("codecs", ""), width=0, height=0,
            base_url=a["baseUrl"], backup_urls=a.get("backupUrl", []),
        ))

    # 视频按清晰度从高到低排，音频按码率从高到低排
    videos.sort(key=lambda s: s.stream_id, reverse=True)
    audios.sort(key=lambda s: s.bandwidth, reverse=True)

    return VideoInfo(
        bvid=bvid, aid=data["aid"], title=data["title"],
        owner=data["owner"]["name"], duration=data["duration"],
        parts=parts, videos=videos, audios=audios,
    )


def refresh_playurl(info: VideoInfo, cid: int, cookie: str = "") -> VideoInfo:
    """切换分 P 后重新拉取该 P 的流地址"""
    play = _get_json(
        "https://api.bilibili.com/x/player/playurl",
        cookie,
        {"bvid": info.bvid, "cid": cid, "qn": 127, "fnval": 16, "fourk": 1},
    )
    dash = play.get("dash") or {}
    videos, audios = [], []
    for v in dash.get("video", []):
        videos.append(Stream(
            stream_id=v["id"], bandwidth=v.get("bandwidth", 0),
            codecs=v.get("codecs", ""), width=v.get("width", 0),
            height=v.get("height", 0), base_url=v["baseUrl"],
            backup_urls=v.get("backupUrl", []),
        ))
    for a in dash.get("audio", []):
        audios.append(Stream(
            stream_id=a["id"], bandwidth=a.get("bandwidth", 0),
            codecs=a.get("codecs", ""), width=0, height=0,
            base_url=a["baseUrl"], backup_urls=a.get("backupUrl", []),
        ))
    videos.sort(key=lambda s: s.stream_id, reverse=True)
    audios.sort(key=lambda s: s.bandwidth, reverse=True)
    info.videos, info.audios = videos, audios
    return info


def quality_label(stream: Stream) -> str:
    base = QUALITY_MAP.get(stream.stream_id, f"清晰度{stream.stream_id}")
    return f"{base}  {stream.width}x{stream.height}  {stream.bandwidth // 1024}kbps"


def audio_label(stream: Stream) -> str:
    return f"音频 {stream.stream_id}  {stream.bandwidth // 1024}kbps"


def safe_filename(name: str) -> str:
    name = re.sub(r'[\\/:*?"<>|\r\n\t]', "_", name)
    return name.strip(" .") or "B站下载"


def find_ffmpeg() -> str:
    """优先 PATH，其次备用路径"""
    found = shutil.which("ffmpeg")
    if found:
        return found
    if os.path.exists(FFMPEG_FALLBACK):
        return FFMPEG_FALLBACK
    raise BilibiliError("未找到 ffmpeg，请将 ffmpeg.exe 加入 PATH，或在配置中指定路径")


def _download_one(url: str, dest: str, cookie: str,
                  done_cb: Callable[[int, int], None],
                  cancel_check: Callable[[], bool]) -> int:
    """下载单个流文件，返回总字节数"""
    headers = _headers(cookie)
    try:
        with requests.get(url, headers=headers, stream=True, timeout=30) as r:
            r.raise_for_status()
            total = int(r.headers.get("Content-Length") or 0)
            done = 0
            with open(dest, "wb") as f:
                for chunk in r.iter_content(chunk_size=1024 * 256):
                    if cancel_check():
                        raise BilibiliError("已取消下载")
                    if not chunk:
                        continue
                    f.write(chunk)
                    done += len(chunk)
                    done_cb(done, total)
            return total
    except requests.RequestException as e:
        raise BilibiliError(f"下载失败: {e}")


def _download_with_backup(stream: Stream, dest: str, cookie: str,
                          done_cb: Callable[[int, int], None],
                          cancel_check: Callable[[], bool]) -> None:
    """主源失败自动切备用 CDN 源"""
    urls = [stream.base_url] + stream.backup_urls
    last_err: Optional[Exception] = None
    for i, u in enumerate(urls, 1):
        try:
            done_cb(0, 0)
            _download_one(u, dest, cookie, done_cb, cancel_check)
            if os.path.exists(dest) and os.path.getsize(dest) > 1024:
                return
            last_err = BilibiliError("下载文件过小")
        except BilibiliError as e:
            last_err = e
            if os.path.exists(dest):
                os.remove(dest)
    raise BilibiliError(f"所有 CDN 源均失败: {last_err}")


def _run_ffmpeg(args: list, log_cb: Callable[[str], None]) -> None:
    ffmpeg = find_ffmpeg()
    cmd = [ffmpeg, "-y"] + args
    proc = subprocess.run(cmd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace")
    if proc.returncode != 0:
        log_cb(proc.stderr[-1000:] if proc.stderr else "ffmpeg 未知错误")
        raise BilibiliError("ffmpeg 处理失败，详见日志")


_TIME_RE = re.compile(r"time=(\d+):(\d+):(\d+(?:\.\d+)?)")


def _run_ffmpeg_progress(args: list, total_sec: int,
                         log_cb: Callable[[str], None],
                         progress_cb: Callable[[float, int], None],
                         cancel_check: Callable[[], bool]) -> None:
    """流式运行 ffmpeg，解析 stderr 中的 time= 回传播放进度（秒）"""
    ffmpeg = find_ffmpeg()
    cmd = [ffmpeg, "-y"] + args
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE,
                           text=True, encoding="utf-8", errors="replace", bufsize=1)
    last_log = ""
    try:
        for line in proc.stderr:
            if cancel_check():
                proc.kill()
                raise BilibiliError("已取消下载")
            # ffmpeg 常用 \r 在同一行刷新进度，取最后一段
            seg = line.replace("\r", "\n").split("\n")[-2] if "\r" in line else line
            m = _TIME_RE.search(seg)
            if m:
                h, mn, sec = int(m.group(1)), int(m.group(2)), float(m.group(3))
                elapsed = h * 3600 + mn * 60 + sec
                progress_cb(elapsed, total_sec)
            last_log = seg.strip()
        proc.wait()
        if proc.returncode != 0:
            log_cb(last_log[-1000:] if last_log else "ffmpeg 未知错误")
            raise BilibiliError("ffmpeg 处理失败，详见日志")
    except BilibiliError:
        raise
    except Exception as e:
        raise BilibiliError(f"ffmpeg 执行异常: {e}")


def download_media(info: VideoInfo, part: Part, mode: str,
                   video: Optional[Stream], audio: Optional[Stream],
                   out_dir: str, audio_fmt: str, cookie: str,
                   done_cb: Callable[[int, int], None],
                   log_cb: Callable[[str], None],
                   cancel_check: Callable[[], bool],
                   transcode_cb: Optional[Callable[[float, int], None]] = None) -> str:
    """
    执行下载。
    mode: "audio" 仅音频 | "video" 音视频合并
    audio_fmt: "m4a" 或 "mp3"（仅音频模式）
    返回最终文件绝对路径。
    """
    os.makedirs(out_dir, exist_ok=True)
    base = safe_filename(info.title)
    if len(info.parts) > 1:
        base = f"{base}_{safe_filename(part.title)}"

    work = os.path.join(out_dir, ".bili_tmp")
    os.makedirs(work, exist_ok=True)
    if transcode_cb is None:
        transcode_cb = lambda _d, _t: None

    try:
        if mode == "audio":
            if not audio:
                raise BilibiliError("未获取到音频流")
            raw = os.path.join(work, "audio.m4s")
            log_cb(f"开始下载音频：{audio_label(audio)}")
            _download_with_backup(audio, raw, cookie, done_cb, cancel_check)

            if audio_fmt == "mp3":
                out_path = os.path.join(out_dir, base + ".mp3")
                log_cb("音频转码 MP3（libmp3lame）...")
                _run_ffmpeg_progress(
                    ["-i", raw, "-vn", "-acodec", "libmp3lame",
                     "-q:a", "2", "-map", "0:a", out_path],
                    part.duration, log_cb, transcode_cb, cancel_check)
            else:
                out_path = os.path.join(out_dir, base + ".m4a")
                log_cb("音频封装为 M4A（直接拷贝）...")
                _run_ffmpeg(["-i", raw, "-vn", "-acodec", "copy",
                             "-map", "0:a", out_path], log_cb)
        else:
            if not video or not audio:
                raise BilibiliError("未获取到完整的音视频流")
            v_raw = os.path.join(work, "video.m4s")
            a_raw = os.path.join(work, "audio.m4s")

            log_cb(f"开始下载视频：{quality_label(video)}")
            _download_with_backup(video, v_raw, cookie, done_cb, cancel_check)
            if cancel_check():
                raise BilibiliError("已取消下载")
            log_cb(f"开始下载音频：{audio_label(audio)}")
            _download_with_backup(audio, a_raw, cookie, done_cb, cancel_check)

            out_path = os.path.join(out_dir, base + ".mp4")
            log_cb("ffmpeg 合并音视频...")
            # 先尝试直接拷贝流；失败再回退转码
            try:
                _run_ffmpeg(["-i", v_raw, "-i", a_raw, "-c", "copy",
                             "-map", "0:v:0", "-map", "1:a:0", out_path], log_cb)
            except BilibiliError:
                log_cb("直接拷贝失败，回退到转码 MP4...")
                _run_ffmpeg_progress(
                    ["-i", v_raw, "-i", a_raw, "-c:v", "libx264",
                     "-c:a", "aac", "-map", "0:v:0", "-map", "1:a:0", out_path],
                    part.duration, log_cb, transcode_cb, cancel_check)

        if not os.path.exists(out_path) or os.path.getsize(out_path) < 1024:
            raise BilibiliError("输出文件校验失败")
        size_mb = os.path.getsize(out_path) / 1024 / 1024
        log_cb(f"下载完成：{out_path}（{size_mb:.2f} MB）")
        return out_path
    finally:
        # 清理临时目录
        if os.path.isdir(work):
            shutil.rmtree(work, ignore_errors=True)
