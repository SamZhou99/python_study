"""本地 Web GUI 后端：FastAPI + 后台下载线程。

- 任务队列、参数校验、环境探测、网络检测、信息解析都在 ytdl/service.py（与 Tkinter 桌面版共用）
- 任务状态保存在内存中，前端通过轮询 /api/tasks 获取进度
- 静态页面位于 ytdl/web_ui/（index.html / style.css / app.js）

启动入口见项目根目录的 gui.py。
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from . import __version__
from . import service
from .service import TaskManager, normalize_urls

WEB_DIR = Path(__file__).resolve().parent / "web_ui"

task_manager = TaskManager()
app = FastAPI(title="YouTube 下载器", version=__version__, docs_url=None, redoc_url=None)
app.mount("/static", StaticFiles(directory=str(WEB_DIR)), name="static")


class CreateTasksRequest(BaseModel):
    urls: list[str]
    options: dict[str, Any] = Field(default_factory=dict)


class CheckRequest(BaseModel):
    proxy: str | None = None


class InfoRequest(BaseModel):
    url: str
    proxy: str | None = None
    cookies_from_browser: str | None = None
    cookies_file: str | None = None


class PathRequest(BaseModel):
    path: str | None = None


@app.get("/")
def index() -> FileResponse:
    return FileResponse(WEB_DIR / "index.html", headers={"Cache-Control": "no-store"})


@app.get("/api/status")
def api_status() -> dict[str, Any]:
    return service.environment_status()


@app.post("/api/check")
def api_check(req: CheckRequest) -> dict[str, Any]:
    """测试能否访问 YouTube（可带代理）。"""
    return service.check_access(req.proxy)


@app.post("/api/info")
def api_info(req: InfoRequest) -> dict[str, Any]:
    """查询视频/播放列表信息（--info 的网页版）。"""
    try:
        return service.fetch_info(
            req.url,
            proxy=req.proxy,
            cookies_file=req.cookies_file,
            cookies_from_browser=req.cookies_from_browser,
        )
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


@app.post("/api/tasks")
def api_create_tasks(req: CreateTasksRequest) -> dict[str, Any]:
    urls = normalize_urls(req.urls)
    if not urls:
        raise HTTPException(status_code=400, detail="请至少提供一个 YouTube 链接")
    try:
        tasks = task_manager.create(urls, req.options)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    return {"tasks": [t.snapshot() for t in tasks]}


@app.get("/api/tasks")
def api_list_tasks() -> dict[str, Any]:
    return {"tasks": task_manager.list_tasks(), "counts": task_manager.counts()}


@app.post("/api/tasks/{task_id}/cancel")
def api_cancel_task(task_id: str) -> dict[str, Any]:
    try:
        return {"task": task_manager.cancel(task_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc


@app.post("/api/tasks/{task_id}/retry")
def api_retry_task(task_id: str) -> dict[str, Any]:
    try:
        return {"task": task_manager.retry(task_id)}
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@app.delete("/api/tasks/{task_id}")
def api_delete_task(task_id: str) -> dict[str, Any]:
    try:
        task_manager.remove(task_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="任务不存在") from exc
    return {"ok": True}


@app.post("/api/tasks/clear-finished")
def api_clear_finished() -> dict[str, Any]:
    return {"removed": task_manager.clear_finished()}


@app.post("/api/reveal")
def api_reveal(req: PathRequest) -> dict[str, Any]:
    """在访达中显示文件（或打开目录）。"""
    try:
        service.reveal_path(req.path or "")
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except FileNotFoundError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"ok": True}


@app.post("/api/open-folder")
def api_open_folder(req: PathRequest) -> dict[str, Any]:
    """打开下载目录（不存在时自动创建）。"""
    try:
        target = service.open_folder(req.path)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(status_code=500, detail=str(exc)) from exc
    return {"ok": True, "path": str(target)}