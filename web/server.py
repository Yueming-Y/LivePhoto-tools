import argparse
from collections import OrderedDict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import io
import json
from pathlib import Path
import secrets
import socket
import sys
from tempfile import TemporaryDirectory
from threading import BoundedSemaphore, Lock, Timer
from time import monotonic
from urllib.parse import parse_qs, urlsplit
import webbrowser


ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / ".deps"))
try:
    import qrcode
    from qrcode.image.svg import SvgPathImage
    import local_motion
except ModuleNotFoundError:
    raise SystemExit("Install dependencies: py -m pip install --target web/.deps -r web/requirements.txt")

loader = SourceFileLoader("motion", str(ROOT.parent / "静图转实况.pyw"))
motion = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(motion)

MAX_UPLOAD = 10 * 1024 * 1024
MAX_CACHED_BYTES = 48 * 1024 * 1024
CACHE_LIFETIME = 20 * 60


def lan_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # Routing lookup only. No packets are sent.
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
    except OSError:
        return socket.gethostbyname(socket.gethostname())


class LivePhotoServer(ThreadingHTTPServer):
    def __init__(self, port, address):
        super().__init__(("0.0.0.0", port), Handler)
        self.port = self.server_address[1]
        self.session_path = "/pair/" + secrets.token_urlsafe(12)
        self.phone_url = f"http://{address}:{self.port}{self.session_path}"
        self.cache = OrderedDict()
        self.cache_size = 0
        self.cache_lock = Lock()
        self.encoders = BoundedSemaphore(1)
        qr = qrcode.make(self.phone_url, image_factory=SvgPathImage)
        svg = io.BytesIO()
        qr.save(svg)
        self.qr_svg = svg.getvalue()

    def trim_cache(self):
        now = monotonic()
        while self.cache:
            key, (expires, video) = next(iter(self.cache.items()))
            if expires > now and self.cache_size <= MAX_CACHED_BYTES:
                break
            self.cache.pop(key)
            self.cache_size -= len(video)

    def put_video(self, video):
        key = secrets.token_urlsafe(18)
        with self.cache_lock:
            self.cache[key] = (monotonic() + CACHE_LIFETIME, video)
            self.cache_size += len(video)
            self.trim_cache()
        return key

    def get_video(self, key):
        with self.cache_lock:
            self.trim_cache()
            entry = self.cache.get(key)
        return entry[1] if entry else None


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def send_bytes(self, status, content_type, body, *, headers=None):
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for name, value in (headers or {}).items():
            self.send_header(name, value)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def send_json(self, status, **data):
        self.send_bytes(status, "application/json", json.dumps(data).encode())

    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        path = urlsplit(self.path).path
        session = self.server.session_path
        local = self.client_address[0] == "127.0.0.1"
        if path == session or (path == "/" and local):
            self.send_bytes(200, "text/html; charset=utf-8", (ROOT / "index.html").read_bytes())
        elif path == "/studio.css":
            self.send_bytes(200, "text/css; charset=utf-8", (ROOT / "studio.css").read_bytes())
        elif path == "/studio.js":
            self.send_bytes(200, "text/javascript; charset=utf-8", (ROOT / "studio.js").read_bytes())
        elif path == "/local-info" and local:
            self.send_json(200, phoneUrl=self.server.phone_url)
        elif path == "/local-qr.svg" and local:
            self.send_bytes(200, "image/svg+xml", self.server.qr_svg)
        elif path == "/install.shortcut":
            shortcut = ROOT / "保存局域网实况.shortcut"
            self.send_bytes(200, "application/octet-stream", shortcut.read_bytes(), headers={
                "Content-Disposition": "attachment; filename=\"LAN-Live-Photo.shortcut\"; "
                "filename*=UTF-8''%E4%BF%9D%E5%AD%98%E5%B1%80%E5%9F%9F%E7%BD%91%E5%AE%9E%E5%86%B5.shortcut",
            })
        elif path == f"{session}/sample.jpg":
            self.send_bytes(200, "image/jpeg", (ROOT / "sample.jpg").read_bytes())
        elif path == f"{session}/sample.mp4":
            self.send_video((ROOT.parent / "推镜测试样片.mp4").read_bytes())
        elif path.startswith(f"{session}/video/") and path.endswith(".mp4"):
            key = path.removeprefix(f"{session}/video/").removesuffix(".mp4")
            video = self.server.get_video(key)
            if video is None:
                self.send_json(404, error="短片已过期，请回网页重新选择图片。")
            else:
                self.send_video(video)
        else:
            self.send_json(404, error="请使用电脑页面显示的二维码进入。")

    def send_video(self, video):
        headers = {
            "Accept-Ranges": "bytes",
            "Content-Disposition": 'inline; filename="live-motion.mp4"',
        }
        requested = self.headers.get("Range")
        if not requested:
            self.send_bytes(200, "video/mp4", video, headers=headers)
            return
        try:
            if not requested.startswith("bytes="):
                raise ValueError
            first, last = requested.removeprefix("bytes=").split("-", 1)
            if first:
                start = int(first)
                end = min(int(last), len(video) - 1) if last else len(video) - 1
            else:
                start = max(0, len(video) - int(last))
                end = len(video) - 1
            if not 0 <= start <= end < len(video):
                raise ValueError
        except ValueError:
            headers["Content-Range"] = f"bytes */{len(video)}"
            self.send_bytes(416, "video/mp4", b"", headers=headers)
            return
        headers["Content-Range"] = f"bytes {start}-{end}/{len(video)}"
        self.send_bytes(206, "video/mp4", video[start:end + 1], headers=headers)

    def do_POST(self):
        session = self.server.session_path
        request = urlsplit(self.path)
        if request.path != f"{session}/convert":
            self.send_json(404, error="配对已失效，请重新扫码。")
            return
        settings = parse_qs(request.query)
        effect = settings.get("effect", ["push"])[0]
        level = settings.get("level", ["normal"])[0]
        if effect not in (*motion.MOTION_EFFECTS, *local_motion.EFFECTS) or level not in motion.MOTION_LEVELS:
            self.send_json(400, error="请选择有效的动效和幅度。")
            return
        point = None
        if effect in local_motion.EFFECTS:
            try:
                point = (float(settings["x"][0]), float(settings["y"][0]))
                if not all(0 <= value <= 1 for value in point):
                    raise ValueError
            except (KeyError, ValueError):
                self.send_json(400, error="请先在图上点选动效位置。")
                return
        if self.headers.get_content_type() != "image/jpeg":
            self.send_json(415, error="请选择可以在浏览器打开的图片。")
            return
        try:
            size = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            size = 0
        if not 0 < size <= MAX_UPLOAD:
            self.send_json(413, error="图片整理后不能超过 10 MB。")
            return
        if not self.server.encoders.acquire(blocking=False):
            self.send_json(503, error="电脑正在处理另一张图，请稍后重试。")
            return
        try:
            source = self.rfile.read(size)
            if len(source) != size or not source.startswith(b"\xff\xd8\xff"):
                self.send_json(400, error="收到的图片不完整或无法识别。")
                return
            with TemporaryDirectory(prefix="livephoto-") as temp_dir:
                source_path = Path(temp_dir) / "photo.jpg"
                output_path = Path(temp_dir) / "motion.mp4"
                source_path.write_bytes(source)
                if point is None:
                    motion.convert(source_path, output_path, effect, level)
                else:
                    local_motion.render(motion.find_ffmpeg(), source_path, output_path, effect,
                                        motion.MOTION_LEVELS[level], point, motion.FPS, motion.DURATION)
                key = self.server.put_video(output_path.read_bytes())
        except (OSError, RuntimeError, ValueError) as error:
            self.log_error("conversion failed: %s", error)
            self.send_json(422, error="这张图生成失败，请换一张或查看电脑窗口。")
            return
        finally:
            self.server.encoders.release()
        self.send_json(201, path=f"{session}/video/{key}.mp4")

    def log_request(self, code="-", size="-"):
        # The pairing key stays out of request logs.
        pass


def main():
    parser = argparse.ArgumentParser(description="Serve Live Photo Studio over your local network.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--address", help="IPv4 address to put in the QR code")
    parser.add_argument("--open", action="store_true", help="Open the desktop pairing page")
    args = parser.parse_args()
    motion.find_ffmpeg()
    with LivePhotoServer(args.port, args.address or lan_address()) as server:
        local_url = f"http://127.0.0.1:{server.port}/"
        print(f"Desktop: {local_url}\nPhone:   {server.phone_url}\nCtrl+C to stop.", flush=True)
        if args.open:
            Timer(0.2, webbrowser.open, args=(local_url,)).start()
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass


if __name__ == "__main__":
    main()
