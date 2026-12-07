"""运行车间的本机网页。"""

import argparse
import json
import shutil
import sqlite3
from contextlib import closing
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import quote, unquote, urlsplit
from xml.etree import ElementTree
from zipfile import BadZipFile, ZipFile

from 网页 import 页面


ROOT = Path(__file__).resolve().parent
CONFIG = ROOT / "配置" / "车间.json"
SOP = ROOT / "SOP"
INLINE_TYPES = {".pdf": "application/pdf", ".png": "image/png", ".jpg": "image/jpeg",
                ".jpeg": "image/jpeg", ".webp": "image/webp"}


def read_axis(config, key):
    items = config[key]
    if not isinstance(items, list):
        raise ValueError(f"{key}应为列表")
    names = {}
    for item in items:
        folder, name = item["目录"], item["名称"]
        if not isinstance(name, str) or not name.strip():
            raise ValueError(f"{key}缺少名称")
        if not isinstance(folder, str) or not folder.strip() or folder.startswith("."):
            raise ValueError(f"{key}的目录名无效")
        if "/" in folder or "\\" in folder or not folder.isprintable() or folder in names:
            raise ValueError(f"{key}的目录名无效或重复")
        names[folder] = name
    return names


def read_layout():
    config = json.loads(CONFIG.read_text(encoding="utf-8-sig"))
    settings = config.get("工位设置", {})
    if not isinstance(settings, dict):
        raise ValueError("工位设置应为对象")
    return read_axis(config, "生意线"), read_axis(config, "工位"), settings


def station_contents(settings, line, stage):
    entry = settings.get(line, {}).get(stage, {})
    people, metric = entry.get("人", []), entry.get("一个数")
    if not isinstance(people, list) or not all(isinstance(name, str) and name.strip() for name in people):
        raise ValueError("人应为姓名列表")
    if metric is not None:
        if not isinstance(metric, dict) or not isinstance(metric.get("名称"), str) or not metric["名称"].strip():
            raise ValueError("一个数需要名称")
        if not isinstance(metric.get("单位", ""), str) or type(metric.get("值")) not in (int, float, type(None)):
            raise ValueError("一个数的值或单位无效")
    line_dir = SOP / line
    directory = line_dir / stage
    files = []
    if directory.is_dir() and not any(p.is_symlink() for p in (SOP, line_dir, directory)):
        files = sorted((p for p in directory.iterdir()
                        if not p.name.startswith((".", "~$")) and not p.is_symlink() and p.is_file()),
                       key=lambda p: p.name.casefold())
    return people, metric, files


def word_text(path):
    namespace = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    with ZipFile(path) as document:
        body = document.getinfo("word/document.xml")
        if body.file_size > 16 * 1024 * 1024:
            raise ValueError("Word 正文过大")
        root = ElementTree.fromstring(document.read(body))
    return "\n\n".join("".join(node.text or "" for node in paragraph.iter(namespace + "t"))
                       for paragraph in root.iter(namespace + "p"))


class WorkshopHandler(BaseHTTPRequestHandler):
    def headers_for(self, status, content_type, size, disposition=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(size))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'self'; img-src 'self'; base-uri 'none'; frame-ancestors 'none'")
        if disposition:
            self.send_header("Content-Disposition", disposition)
        self.end_headers()

    def html(self, body, status=200):
        data = body.encode("utf-8")
        self.headers_for(status, "text/html; charset=utf-8", len(data))
        if self.command == "GET":
            self.wfile.write(data)

    def file(self, path, content_type, disposition=None):
        with path.open("rb") as stream:
            size = path.stat().st_size
            self.headers_for(200, content_type, size, disposition)
            if self.command == "GET":
                shutil.copyfileobj(stream, self.wfile)

    def serve_sop(self, path, line, stage, line_name, stage_name):
        suffix = path.suffix.lower()
        content = None
        try:
            if suffix in {".md", ".markdown", ".txt"}:
                content = path.read_text(encoding="utf-8-sig")
            elif suffix == ".docx":
                content = word_text(path)
        except (UnicodeError, ValueError, BadZipFile, KeyError, ElementTree.ParseError):
            pass  # 无法预览的文件仍提供原件。
        if content is not None:
            return self.html(页面.reader(line, stage, line_name, stage_name, path.name, content))
        kind = "inline" if suffix in INLINE_TYPES else "attachment"
        disposition = f"{kind}; filename*=UTF-8''{quote(path.name, safe='')}"
        return self.file(path, INLINE_TYPES.get(suffix, "application/octet-stream"), disposition)

    def route(self):
        path = urlsplit(self.path).path
        if path == "/style.css":
            return self.file(ROOT / "网页" / "样式.css", "text/css; charset=utf-8")
        if path == "/favicon.ico":
            return self.headers_for(204, "image/x-icon", 0)
        lines, stages, settings = read_layout()
        if path == "/":
            stations = {(line, stage): station_contents(settings, line, stage)
                        for line in lines for stage in stages}
            return self.html(页面.home(lines, stages, stations))

        parts = [unquote(part) for part in path.strip("/").split("/")]
        if len(parts) in (3, 5) and parts[0] == "station":
            line, stage = parts[1:3]
            if line in lines and stage in stages:
                people, metric, files = station_contents(settings, line, stage)
                if len(parts) == 3:
                    return self.html(页面.detail(line, stage, lines[line], stages[stage], people, metric, files))
                if parts[3] == "sop":
                    for file in files:
                        if file.name == parts[4]:
                            return self.serve_sop(file, line, stage, lines[line], stages[stage])
        self.html(页面.notice("找不到这一页", "这个工位或文件可能已经移走了。"), 404)

    def do_GET(self):
        try:
            self.route()
        except (BrokenPipeError, ConnectionResetError):
            return
        except (OSError, ValueError, KeyError, AttributeError, TypeError) as error:
            self.log_error("读取车间失败：%s", error)
            self.html(页面.notice("暂时读不到车间", "请检查配置文件和 SOP 文件夹，保存后刷新。"), 503)

    do_HEAD = do_GET


def main():
    parser = argparse.ArgumentParser(description="启动车间本机网页")
    parser.add_argument("--port", type=int, default=8765, help="本机监听端口，默认 8765")
    args = parser.parse_args()
    read_layout()
    data_dir = ROOT / "运行数据"
    data_dir.mkdir(exist_ok=True)
    with closing(sqlite3.connect(data_dir / "车间.sqlite3")) as database:
        if database.execute("PRAGMA user_version").fetchone() == (0,):
            database.execute("PRAGMA user_version = 1")
    with ThreadingHTTPServer(("127.0.0.1", args.port), WorkshopHandler) as server:
        print(f"车间已启动  http://127.0.0.1:{server.server_port}/  （按 Ctrl+C 停止）", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
