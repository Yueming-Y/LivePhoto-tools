import argparse
from collections import OrderedDict
from errno import EADDRINUSE
from hashlib import sha256
from http.client import HTTPConnection, HTTPException
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from importlib.machinery import SourceFileLoader
from importlib.util import module_from_spec, spec_from_loader
import io
import json
from pathlib import Path
import secrets
import shutil
import socket
from subprocess import TimeoutExpired
import sys
from dataclasses import dataclass, field
from tempfile import TemporaryDirectory, TemporaryFile
from threading import BoundedSemaphore, Lock, Timer
from time import monotonic
from urllib.parse import parse_qs, quote, urlsplit
import webbrowser
from zipfile import ZIP_STORED, ZipFile

import android_motion


ROOT = Path(__file__).resolve().parent
MOTION_SCRIPT = ROOT.parent / "静图转实况.pyw"
# Prefer the interpreter's packages so a Windows NumPy wheel built for a
# different Python version in .deps cannot shadow a compatible installation.
sys.path.append(str(ROOT / ".deps"))
try:
    import qrcode
    from qrcode.image.svg import SvgPathImage
    import local_motion
    import reference_motion
except ImportError as error:
    raise SystemExit(
        f"Python {sys.version_info.major}.{sys.version_info.minor} 无法加载网页依赖。\n"
        f"请用同一个 Python 安装依赖：\n"
        f'  "{sys.executable}" -m pip install --upgrade --target web/.deps -r web/requirements.txt\n'
        f"加载错误：{error}"
    ) from None

loader = SourceFileLoader("motion", str(MOTION_SCRIPT))
motion = module_from_spec(spec_from_loader(loader.name, loader))
loader.exec_module(motion)

MAX_UPLOAD = 10 * 1024 * 1024
MAX_BATCH_REQUEST = 512 * 1024
CACHE_LIFETIME = 60 * 60


def backend_revision():
    digest = sha256()
    for source in (Path(__file__), MOTION_SCRIPT, ROOT / "local_motion.py",
                   ROOT / "android_motion.py", ROOT / "requirements.txt",
                   ROOT / "reference_motion.py", reference_motion.PROFILE_PATH):
        digest.update(source.read_text(encoding="utf-8").encode("utf-8"))
        digest.update(b"\x00")
    return digest.hexdigest()


BACKEND_REVISION = backend_revision()


@dataclass
class SaveBatch:
    videos: tuple
    expires: float
    saved: set = field(default_factory=set)


def lan_address():
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            # Routing lookup only. No packets are sent.
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
    except OSError:
        return socket.gethostbyname(socket.gethostname())


class LivePhotoServer(ThreadingHTTPServer):
    allow_reuse_address = not hasattr(socket, "SO_EXCLUSIVEADDRUSE")

    def server_bind(self):
        if hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
            self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        super().server_bind()

    def __init__(self, port, address, cache_folder):
        super().__init__(("0.0.0.0", port), Handler)
        self.port = self.server_address[1]
        self.session_path = "/pair/" + secrets.token_urlsafe(12)
        self.address = address
        self.cache_folder = cache_folder
        self.cache = OrderedDict()
        self.batches = {}
        self.cache_lock = Lock()
        self.encoders = BoundedSemaphore(1)

    @property
    def phone_url(self):
        address = self.address or lan_address()
        return f"http://{address}:{self.port}{self.session_path}"

    def qr_svg(self):
        qr = qrcode.make(self.phone_url, image_factory=SvgPathImage)
        svg = io.BytesIO()
        qr.save(svg)
        return svg.getvalue()

    def trim_cache(self):
        now = monotonic()
        while self.cache:
            key, (expires, path) = next(iter(self.cache.items()))
            if expires > now:
                break
            path.unlink(missing_ok=True)
            self.cache.pop(key)

    def put_video(self, source):
        key = secrets.token_urlsafe(18)
        cached = self.cache_folder / f"{key}.mp4"
        with self.cache_lock:
            self.trim_cache()
            source.replace(cached)
            self.cache[key] = (monotonic() + CACHE_LIFETIME, cached)
        return key

    def get_video(self, key):
        with self.cache_lock:
            self.trim_cache()
            entry = self.cache.pop(key, None)
            if entry is None:
                return None
            path = entry[1]
            try:
                video = path.read_bytes()
            except FileNotFoundError:
                return None
            self.cache[key] = (monotonic() + CACHE_LIFETIME, path)
            return video

    def create_batch(self, videos):
        with self.cache_lock:
            self.trim_cache()
            now = monotonic()
            for key in [key for key, batch in self.batches.items() if batch.expires <= now]:
                del self.batches[key]
            ready = tuple(dict.fromkeys(key for key in videos if key in self.cache))
            if not ready:
                return None
            key = secrets.token_urlsafe(18)
            self.batches[key] = SaveBatch(ready, now + CACHE_LIFETIME)
            return key

    def batch_status(self, key, *, saved_video=None):
        with self.cache_lock:
            batch = self.batches.get(key)
            now = monotonic()
            if batch is None or batch.expires <= now:
                return None
            if saved_video is not None:
                if saved_video not in batch.videos:
                    return None
                batch.saved.add(saved_video)
            batch.expires = now + CACHE_LIFETIME
            self.trim_cache()
            pending = [video for video in batch.videos if video not in batch.saved]
            return {
                "saved": [video for video in batch.videos if video in batch.saved],
                "ready": [video for video in pending if video in self.cache],
                "missing": [video for video in pending if video not in self.cache],
            }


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
            self.send_json(200, phoneUrl=self.server.phone_url, backendRevision=BACKEND_REVISION)
        elif path == "/local-qr.svg" and local:
            self.send_bytes(200, "image/svg+xml", self.server.qr_svg())
        elif path == "/install.shortcut":
            self.send_shortcut("保存局域网实况", "LAN-Live-Photo")
        elif path == "/install-batch.shortcut":
            self.send_shortcut("批量保存局域网实况", "LAN-Live-Photo-Batch")
        elif path.startswith(f"{session}/batch/"):
            self.get_batch(path.removeprefix(f"{session}/batch/"))
        elif path.startswith(f"{session}/android/") and path.endswith("_MP.jpg"):
            key = path.removeprefix(f"{session}/android/").removesuffix("_MP.jpg")
            self.send_android_photo(key)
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

    def send_shortcut(self, name, fallback):
        shortcut = ROOT / f"{name}.shortcut"
        self.send_bytes(200, "application/octet-stream", shortcut.read_bytes(), headers={
            "Content-Disposition": f'attachment; filename="{fallback}.shortcut"; '
                                   f"filename*=UTF-8''{quote(shortcut.name)}",
        })

    def get_batch(self, route):
        key, _, part = route.partition("/")
        result = self.server.batch_status(key)
        if result is None:
            self.send_json(404, error="批量保存清单已失效，请回网页重试。")
        elif not part:
            self.send_json(200, **result)
        elif part == "manifest.txt":
            root = f"{self.server.phone_url}/batch/{key}"
            urls = "\n".join(f"{root}/{video}.mp4" for video in result["ready"])
            self.send_bytes(200, "text/plain; charset=utf-8", urls.encode())
        elif part == "motion-photos.zip":
            self.send_android_batch(result["ready"])
        elif part.endswith(".mp4") and part.removesuffix(".mp4") in result["ready"]:
            video = self.server.get_video(part.removesuffix(".mp4"))
            if video is None:
                self.send_json(404, error="短片已过期，请重新生成。")
            else:
                self.send_video(video)
        else:
            self.send_json(404, error="这段短片已保存或已过期。")

    def send_android_photo(self, key):
        video = self.server.get_video(key)
        if video is None:
            self.send_json(404, error="短片已过期，请重新生成。")
            return
        try:
            photo = android_motion.motion_photo(motion.find_ffmpeg(), video)
        except (OSError, RuntimeError, TimeoutExpired) as error:
            self.log_error("Android export failed: %s", error)
            self.send_json(422, error="无法生成安卓动态照片，请重新生成短片。")
            return
        self.send_bytes(200, "image/jpeg", photo, headers={
            "Content-Disposition": f'attachment; filename="{android_motion.filename(key)}"',
        })

    def send_android_batch(self, keys):
        if not keys:
            self.send_json(404, error="没有可以下载的动态照片，请重新生成。")
            return
        with TemporaryFile() as output:
            try:
                ffmpeg = motion.find_ffmpeg()
                with ZipFile(output, "w", ZIP_STORED) as archive:
                    for key in keys:
                        video = self.server.get_video(key)
                        if video is None:
                            self.send_json(404, error="有短片已过期，请重新生成后再下载。")
                            return
                        archive.writestr(android_motion.filename(key), android_motion.motion_photo(ffmpeg, video))
            except (OSError, RuntimeError, TimeoutExpired) as error:
                self.log_error("Android batch export failed: %s", error)
                self.send_json(422, error="无法打包安卓动态照片，请重试。")
                return
            size = output.tell()
            output.seek(0)
            self.send_response(200)
            self.send_header("Content-Type", "application/zip")
            self.send_header("Content-Length", str(size))
            self.send_header("Cache-Control", "no-store")
            self.send_header("Content-Disposition", 'attachment; filename="Live-Motion-Photos.zip"')
            self.end_headers()
            if self.command != "HEAD":
                shutil.copyfileobj(output, self.wfile)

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
        if request.path == f"{session}/batch":
            self.create_batch()
            return
        if request.path.startswith(f"{session}/batch/") and request.path.endswith(".mp4/saved"):
            key, _, entry = request.path.removeprefix(f"{session}/batch/").partition("/")
            video = entry.removesuffix(".mp4/saved")
            result = self.server.batch_status(key, saved_video=video)
            if result is None:
                self.send_json(404, error="找不到这条保存记录。")
            else:
                self.send_bytes(204, "text/plain", b"")
            return
        if request.path != f"{session}/convert":
            self.send_json(404, error="配对已失效，请重新扫码。")
            return
        settings = parse_qs(request.query)
        effect = settings.get("effect", ["push"])[0]
        level = settings.get("level", ["normal"])[0]
        if effect not in (*motion.MOTION_EFFECTS, *local_motion.EFFECTS, reference_motion.EFFECT) or level not in motion.MOTION_LEVELS:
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
                if effect == reference_motion.EFFECT:
                    reference_motion.render(motion.find_ffmpeg(), source_path, output_path, level,
                                            motion.generation_metadata())
                elif point is None:
                    motion.convert(source_path, output_path, effect, level)
                else:
                    local_motion.render(motion.find_ffmpeg(), source_path, output_path, effect,
                                        motion.MOTION_LEVELS[level], point, motion.FPS, motion.DURATION,
                                        motion.generation_metadata())
                key = self.server.put_video(output_path)
        except (OSError, RuntimeError, ValueError) as error:
            self.log_error("conversion failed: %s", error)
            self.send_json(422, error="这张图生成失败，请换一张或查看电脑窗口。")
            return
        finally:
            self.server.encoders.release()
        self.send_json(201, path=f"{session}/video/{key}.mp4")

    def create_batch(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= MAX_BATCH_REQUEST:
                raise ValueError
            data = json.loads(self.rfile.read(length))
            videos = data["videos"]
            if not isinstance(videos, list) or not all(isinstance(key, str) for key in videos):
                raise ValueError
        except (ValueError, KeyError, TypeError):
            self.send_json(400, error="批量保存清单无效。")
            return
        key = self.server.create_batch(videos)
        if key is None:
            self.send_json(404, error="没有可以保存的短片，请重新生成。")
            return
        result = self.server.batch_status(key)
        self.send_json(201, key=key, ready=result["ready"])

    def log_request(self, code="-", size="-"):
        # The pairing key stays out of request logs.
        pass


def main():
    parser = argparse.ArgumentParser(description="Serve Live Photo Studio over your local network.")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--address", help="IPv4 address to put in the QR code")
    parser.add_argument("--open", action="store_true", help="Open the desktop pairing page")
    parser.add_argument("--check-dependencies", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.check_dependencies:
        return
    if args.open and open_running_server(args.port):
        return
    motion.find_ffmpeg()
    try:
        with TemporaryDirectory(prefix="livephoto-cache-") as cache_folder, LivePhotoServer(
            args.port, args.address, Path(cache_folder)
        ) as server:
            local_url = f"http://127.0.0.1:{server.port}/"
            print(f"Desktop: {local_url}\nPhone:   {server.phone_url}\nCtrl+C to stop.", flush=True)
            if args.open:
                Timer(0.2, webbrowser.open, args=(local_url,)).start()
            server.serve_forever()
    except KeyboardInterrupt:
        pass
    except OSError as error:
        if error.errno != EADDRINUSE and getattr(error, "winerror", None) not in (10013, 10048):
            raise
        if not (args.open and open_running_server(args.port)):
            raise SystemExit(f"无法使用端口 {args.port}。请关闭占用端口的程序，或用 --port 指定其他端口。") from None


def open_running_server(port):
    if not port:
        return False
    connection = HTTPConnection("127.0.0.1", port, timeout=2)
    try:
        connection.request("GET", "/local-info")
        response = connection.getresponse()
        if response.status != 200:
            return False
        data = json.loads(response.read(4096))
        phone = urlsplit(data.get("phoneUrl", ""))
        if phone.scheme != "http" or phone.port != port or not phone.path.startswith("/pair/"):
            return False
        if data.get("backendRevision") != BACKEND_REVISION:
            raise SystemExit("检测到旧版服务仍在运行。请关闭原启动窗口，再双击 Start-LivePhoto.cmd。")
    except (OSError, HTTPException, ValueError, AttributeError, TypeError):
        return False
    finally:
        connection.close()
    local_url = f"http://127.0.0.1:{port}/"
    print(f"工具已在运行，正在打开 {local_url}", flush=True)
    webbrowser.open(local_url)
    return True


if __name__ == "__main__":
    main()
