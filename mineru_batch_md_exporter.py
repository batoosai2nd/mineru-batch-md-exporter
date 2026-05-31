from __future__ import annotations

import os
import queue
import re
import shutil
import subprocess
import sys
import threading
import time
import webbrowser
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable

import tkinter as tk
from tkinter import filedialog, messagebox, simpledialog, ttk

try:
    from tkinterdnd2 import DND_FILES, TkinterDnD
except ImportError:  # pragma: no cover - exercised manually at app startup
    DND_FILES = None
    TkinterDnD = None


CLI_NAME = "mineru-open-api"
TOKEN_FILENAME = "MinerU_APIKey.txt"
TOKEN_URL = "https://mineru.net/apiManage/token"
BUNDLED_CLI_RELATIVE = Path("vendor") / "mineru-open-api" / "win-x64" / "mineru-open-api.exe"
DEFAULT_TIMEOUT_SECONDS = 1800
MAX_RETRY_WAIT_SECONDS = 300
SUPPORTED_EXTENSIONS = {
    ".pdf",
    ".png",
    ".jpg",
    ".jpeg",
    ".jp2",
    ".webp",
    ".gif",
    ".bmp",
    ".doc",
    ".docx",
    ".ppt",
    ".pptx",
    ".xls",
    ".xlsx",
    ".html",
    ".htm",
}


@dataclass(frozen=True)
class AppPaths:
    script_dir: Path
    cwd: Path


@dataclass
class FileJob:
    source: Path
    ocr: bool = False
    output: Path | None = None
    status: str = "等待中"
    message: str = ""
    item_id: str | None = None


@dataclass(frozen=True)
class ConvertResult:
    ok: bool
    output_path: Path | None = None
    message: str = ""
    token_invalid: bool = False


def app_paths() -> AppPaths:
    if getattr(sys, "frozen", False):
        script_dir = Path(sys.executable).resolve().parent
    else:
        script_dir = Path(__file__).resolve().parent
    return AppPaths(script_dir=script_dir, cwd=Path.cwd().resolve())


def resource_dir() -> Path:
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS).resolve()
    return Path(__file__).resolve().parent


def is_supported_file(path: Path) -> bool:
    return path.is_file() and path.suffix.lower() in SUPPORTED_EXTENSIONS


def discover_files(paths: Iterable[Path]) -> tuple[list[Path], list[tuple[Path, str]]]:
    files: list[Path] = []
    skipped: list[tuple[Path, str]] = []
    seen: set[Path] = set()

    for raw_path in paths:
        path = raw_path.expanduser()
        if not path.exists():
            skipped.append((path, "路径不存在"))
            continue

        candidates = []
        if path.is_dir():
            candidates = [child for child in sorted(path.iterdir(), key=lambda p: p.name.lower()) if child.is_file()]
        elif path.is_file():
            candidates = [path]
        else:
            skipped.append((path, "不是文件或文件夹"))
            continue

        for candidate in candidates:
            resolved = candidate.resolve()
            if resolved in seen:
                skipped.append((candidate, "重复文件"))
                continue
            if is_supported_file(candidate):
                seen.add(resolved)
                files.append(candidate)
            else:
                skipped.append((candidate, "不支持的文件类型"))

    return files, skipped


def next_markdown_path(source: Path) -> Path:
    first = source.with_suffix(".md")
    if not first.exists():
        return first

    fallback = source.with_name(f"{source.stem}_mineru.md")
    if not fallback.exists():
        return fallback

    index = 2
    while True:
        candidate = source.with_name(f"{source.stem}_mineru_{index}.md")
        if not candidate.exists():
            return candidate
        index += 1


def read_api_token(paths: AppPaths | None = None) -> tuple[str | None, str | None]:
    env_token = os.environ.get("MINERU_TOKEN", "").strip()
    if env_token:
        return env_token, "MINERU_TOKEN"

    paths = paths or app_paths()
    candidates = [
        paths.script_dir / TOKEN_FILENAME,
        paths.script_dir.parent / TOKEN_FILENAME,
        paths.script_dir.parent.parent / TOKEN_FILENAME,
        paths.cwd / TOKEN_FILENAME,
    ]

    seen: set[Path] = set()
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if resolved in seen or not candidate.exists():
            continue
        seen.add(resolved)
        token = _first_non_empty_line(candidate)
        if token:
            return token, str(candidate)

    return None, None


def write_api_token(token: str, paths: AppPaths | None = None) -> Path:
    paths = paths or app_paths()
    target = paths.script_dir / TOKEN_FILENAME
    try:
        target.write_text(token.strip() + "\n", encoding="utf-8")
        return target
    except OSError:
        fallback = paths.cwd / TOKEN_FILENAME
        fallback.write_text(token.strip() + "\n", encoding="utf-8")
        return fallback


def _first_non_empty_line(path: Path) -> str | None:
    text = path.read_text(encoding="utf-8-sig", errors="replace")
    for line in text.splitlines():
        token = line.strip()
        if token:
            return token
    return None


def find_cli() -> str | None:
    candidates = [
        resource_dir() / BUNDLED_CLI_RELATIVE,
        app_paths().script_dir / BUNDLED_CLI_RELATIVE,
    ]
    for candidate in candidates:
        if candidate.exists():
            return str(candidate)
    return shutil.which(CLI_NAME)


def build_command(source: Path, *, ocr: bool, cli_path: str | None = None) -> list[str]:
    command = [
        cli_path or CLI_NAME,
        "extract",
        str(source),
        "-f",
        "md",
        "--timeout",
        str(DEFAULT_TIMEOUT_SECONDS),
    ]
    if ocr:
        command.append("--ocr")
    return command


def convert_file(source: Path, *, token: str, ocr: bool) -> ConvertResult:
    cli_path = find_cli()
    if not cli_path:
        return ConvertResult(False, message=f"未找到内置或系统 {CLI_NAME}。")

    output_path = next_markdown_path(source)
    command = build_command(source, ocr=ocr, cli_path=cli_path)
    first = _run_mineru(command, token)
    if first.returncode == 0 and first.stdout.strip():
        output_path.write_text(first.stdout, encoding="utf-8", newline="\n")
        return ConvertResult(True, output_path=output_path, message="完成")

    combined = f"{first.stdout}\n{first.stderr}"
    if _should_retry(combined):
        wait_seconds = min(_retry_after_seconds(combined) or 10, MAX_RETRY_WAIT_SECONDS)
        time.sleep(wait_seconds)
        second = _run_mineru(command, token)
        if second.returncode == 0 and second.stdout.strip():
            output_path.write_text(second.stdout, encoding="utf-8", newline="\n")
            return ConvertResult(True, output_path=output_path, message="完成")
        combined = f"{second.stdout}\n{second.stderr}"

    return ConvertResult(
        False,
        message=_summarize_error(combined, first.returncode),
        token_invalid=_looks_like_token_error(combined),
    )


def _run_mineru(command: list[str], token: str) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    env["MINERU_TOKEN"] = token
    creationflags = subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0
    return subprocess.run(
        command,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        env=env,
        timeout=DEFAULT_TIMEOUT_SECONDS + 180,
        creationflags=creationflags,
    )


def _should_retry(output: str) -> bool:
    lower = output.lower()
    return "429" in lower or "retry_after" in lower or "retry after" in lower


def _retry_after_seconds(output: str) -> int | None:
    patterns = [
        r"retry_after[\"']?\s*[:=]\s*(\d+)",
        r"retry after\s+(\d+)",
        r"retry-after[\"']?\s*[:=]\s*(\d+)",
    ]
    for pattern in patterns:
        match = re.search(pattern, output, flags=re.IGNORECASE)
        if match:
            return int(match.group(1))
    return None


def _summarize_error(output: str, returncode: int) -> str:
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if not lines:
        return f"MinerU 未返回 Markdown，退出码 {returncode}。"
    summary = " ".join(lines[-4:])
    return summary[:500]


def _looks_like_token_error(output: str) -> bool:
    lower = output.lower()
    token_markers = [
        "401",
        "403",
        "unauthorized",
        "forbidden",
        "invalid token",
        "token expired",
        "no api token",
        "auth",
        "authentication",
        "authorization",
    ]
    return any(marker in lower for marker in token_markers)


class MinerUDragApp:
    def __init__(self) -> None:
        if TkinterDnD is None or DND_FILES is None:
            raise RuntimeError("缺少 tkinterdnd2，无法启用拖拽。请先安装 tkinterdnd2。")

        self.root = TkinterDnD.Tk()
        self.root.title("MinerU 批量 Markdown 导出器")
        self.root.geometry("900x560")
        self.root.minsize(760, 460)

        self.jobs: queue.Queue[FileJob] = queue.Queue()
        self.ui_events: queue.Queue[tuple[str, FileJob, str]] = queue.Queue()
        self.worker: threading.Thread | None = None
        self.known_files: set[Path] = set()
        self.item_files: dict[str, Path] = {}

        self.ocr_var = tk.BooleanVar(value=False)
        self.status_var = tk.StringVar(value="拖入文件或文件夹开始转换。")

        self._build_ui()
        self._check_startup()
        self.root.after(100, self._process_ui_events)

    def run(self) -> None:
        self.root.mainloop()

    def _build_ui(self) -> None:
        outer = ttk.Frame(self.root, padding=16)
        outer.pack(fill=tk.BOTH, expand=True)

        title = ttk.Label(outer, text="MinerU 批量 Markdown 导出器", font=("Microsoft YaHei UI", 16, "bold"))
        title.pack(anchor=tk.W)

        controls = ttk.Frame(outer)
        controls.pack(fill=tk.X, pady=(10, 8))

        ttk.Button(controls, text="选择文件", command=self._choose_files).pack(side=tk.LEFT)
        ttk.Button(controls, text="选择文件夹", command=self._choose_folder).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Checkbutton(controls, text="OCR（扫描件时勾选）", variable=self.ocr_var).pack(side=tk.LEFT, padx=(16, 0))
        ttk.Button(controls, text="设置/更新 Token", command=self._set_token).pack(side=tk.LEFT, padx=(16, 0))
        ttk.Button(controls, text="打开 Token 页面", command=self._open_token_page).pack(side=tk.LEFT, padx=(8, 0))
        ttk.Button(controls, text="清空列表", command=self._clear_finished).pack(side=tk.RIGHT)

        drop = ttk.Label(
            outer,
            text="把 PDF、Office、图片或 HTML 文件拖到这里\n也可以拖入文件夹（只处理当前层）",
            anchor=tk.CENTER,
            relief=tk.RIDGE,
            padding=24,
            font=("Microsoft YaHei UI", 11),
        )
        drop.pack(fill=tk.X, pady=(4, 12))
        drop.drop_target_register(DND_FILES)
        drop.dnd_bind("<<Drop>>", self._on_drop)

        columns = ("status", "file", "output", "message")
        self.tree = ttk.Treeview(outer, columns=columns, show="headings", height=15)
        self.tree.heading("status", text="状态")
        self.tree.heading("file", text="原文件")
        self.tree.heading("output", text="输出 .md")
        self.tree.heading("message", text="说明")
        self.tree.column("status", width=88, minwidth=72, stretch=False)
        self.tree.column("file", width=300, minwidth=180)
        self.tree.column("output", width=260, minwidth=160)
        self.tree.column("message", width=210, minwidth=140)
        self.tree.pack(fill=tk.BOTH, expand=True)

        scrollbar = ttk.Scrollbar(self.tree, orient=tk.VERTICAL, command=self.tree.yview)
        self.tree.configure(yscrollcommand=scrollbar.set)
        scrollbar.pack(side=tk.RIGHT, fill=tk.Y)

        footer = ttk.Label(outer, textvariable=self.status_var, anchor=tk.W)
        footer.pack(fill=tk.X, pady=(10, 0))

    def _check_startup(self) -> None:
        messages = []
        if not find_cli():
            messages.append(f"未找到内置或系统 {CLI_NAME}。")
        token, source = read_api_token()
        if not token:
            messages.append(
                "未配置 MinerU token。请点击“设置/更新 Token”，或前往下面的网址申请：\n"
                f"{TOKEN_URL}"
            )
        elif source != "MINERU_TOKEN":
            self.status_var.set(f"已从 {TOKEN_FILENAME} 读取 MinerU token。")

        if messages:
            messagebox.showwarning("启动检查", "\n".join(messages))

    def _set_token(self) -> None:
        token = simpledialog.askstring(
            "设置 MinerU Token",
            f"请输入 MinerU token。\n申请地址：{TOKEN_URL}",
            parent=self.root,
            show="*",
        )
        if token is None:
            return
        token = token.strip()
        if not token:
            messagebox.showwarning("设置 MinerU Token", "Token 不能为空。")
            return
        try:
            target = write_api_token(token)
        except OSError as exc:
            messagebox.showerror("设置 MinerU Token", f"保存 token 失败：{exc}")
            return
        self.status_var.set(f"已保存 MinerU token 到 {target.name}。")
        messagebox.showinfo("设置 MinerU Token", f"已保存 token。\n如需重新申请：{TOKEN_URL}")

    def _open_token_page(self) -> None:
        webbrowser.open(TOKEN_URL)

    def _on_drop(self, event: object) -> None:
        data = getattr(event, "data", "")
        paths = [Path(item) for item in self.root.tk.splitlist(data)]
        self._add_paths(paths)

    def _choose_files(self) -> None:
        filenames = filedialog.askopenfilenames(title="选择要转换的文件")
        if filenames:
            self._add_paths(Path(name) for name in filenames)

    def _choose_folder(self) -> None:
        folder = filedialog.askdirectory(title="选择要转换的文件夹")
        if folder:
            self._add_paths([Path(folder)])

    def _add_paths(self, paths: Iterable[Path]) -> None:
        files, skipped = discover_files(paths)
        added = 0

        for path in files:
            resolved = path.resolve()
            if resolved in self.known_files:
                self._insert_row(FileJob(source=path, status="跳过", message="重复文件"))
                continue
            self.known_files.add(resolved)
            job = FileJob(source=path, ocr=self.ocr_var.get())
            self._insert_row(job)
            self.jobs.put(job)
            added += 1

        for path, reason in skipped:
            self._insert_row(FileJob(source=path, status="跳过", message=reason))

        if added:
            self.status_var.set(f"已加入 {added} 个文件，开始转换。")
            self._ensure_worker()
        elif skipped:
            self.status_var.set("没有可转换的新文件。")

    def _insert_row(self, job: FileJob) -> None:
        output = str(job.output) if job.output else ""
        item_id = self.tree.insert("", tk.END, values=(job.status, str(job.source), output, job.message))
        job.item_id = item_id
        if job.source.exists() and job.source.is_file():
            self.item_files[item_id] = job.source.resolve()

    def _ensure_worker(self) -> None:
        if self.worker and self.worker.is_alive():
            return
        self.worker = threading.Thread(target=self._worker_loop, daemon=True)
        self.worker.start()

    def _worker_loop(self) -> None:
        while True:
            try:
                job = self.jobs.get_nowait()
            except queue.Empty:
                self.ui_events.put(("idle", FileJob(source=Path(".")), "全部任务处理完成。"))
                return

            self.ui_events.put(("status", job, "转换中"))
            token, _ = read_api_token()
            if not token:
                job.status = "失败"
                job.message = "未配置 MinerU token。"
                self.ui_events.put(("token_missing", job, job.message))
                self.ui_events.put(("done", job, job.message))
                self.jobs.task_done()
                continue

            try:
                result = convert_file(job.source, token=token, ocr=job.ocr)
            except subprocess.TimeoutExpired:
                result = ConvertResult(False, message="转换超时。")
            except Exception as exc:  # pragma: no cover - final UI safety net
                result = ConvertResult(False, message=str(exc))

            if result.ok:
                job.status = "成功"
                job.output = result.output_path
                job.message = "完成"
            else:
                job.status = "失败"
                job.message = result.message
                if result.token_invalid:
                    self.ui_events.put(("token_invalid", job, job.message))
            self.ui_events.put(("done", job, job.message))
            self.jobs.task_done()

    def _process_ui_events(self) -> None:
        while True:
            try:
                kind, job, message = self.ui_events.get_nowait()
            except queue.Empty:
                break

            if kind == "idle":
                self.status_var.set(message)
                continue

            if kind == "token_invalid":
                self._show_token_invalid_warning(job.message)
                continue

            if kind == "token_missing":
                self._show_token_missing_warning()
                continue

            if kind == "status":
                job.status = message

            self._update_row(job)
            if kind == "done":
                self.status_var.set(f"{job.source.name}: {job.status}")

        self.root.after(100, self._process_ui_events)

    def _update_row(self, job: FileJob) -> None:
        if not job.item_id:
            return
        output = str(job.output) if job.output else ""
        self.tree.item(job.item_id, values=(job.status, str(job.source), output, job.message))

    def _clear_finished(self) -> None:
        for item_id in self.tree.get_children():
            status = self.tree.item(item_id, "values")[0]
            if status in {"成功", "失败", "跳过"}:
                resolved = self.item_files.pop(item_id, None)
                if resolved is not None:
                    self.known_files.discard(resolved)
                self.tree.delete(item_id)

    def _show_token_invalid_warning(self, detail: str) -> None:
        messagebox.showwarning(
            "MinerU Token 需要更新",
            "MinerU token 无法使用，可能已经到期。请点击“设置/更新 Token”输入新的 token。\n\n"
            f"申请地址：{TOKEN_URL}\n\n"
            f"错误摘要：{detail[:300]}",
        )

    def _show_token_missing_warning(self) -> None:
        messagebox.showwarning(
            "需要 MinerU Token",
            "未配置 MinerU token。请点击“设置/更新 Token”输入 token。\n\n"
            f"申请地址：{TOKEN_URL}",
        )


def main() -> int:
    if "--self-test" in sys.argv:
        if TkinterDnD is None or DND_FILES is None:
            return 1
        return 0

    try:
        app = MinerUDragApp()
    except Exception as exc:
        messagebox.showerror("MinerU 批量 Markdown 导出器", str(exc))
        return 1
    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
