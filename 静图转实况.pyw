import argparse
import os
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
from tkinter import Tk, filedialog, messagebox


FPS = 30
DURATION = 3
NATURAL_EFFECTS = ("food-natural", "scene-natural")
MOTION_EFFECTS = (*NATURAL_EFFECTS, "handheld", "push", "pull", "pan-x", "pan-y", "breath", "still")
MOTION_LEVELS = {"subtle": 0.65, "normal": 1, "strong": 1.55}
FFMPEG_ON_THIS_PC = Path(
    r"D:\录屏\.video_tools\imageio_ffmpeg\binaries\ffmpeg-win-x86_64-v9.0.2.exe"
)


def find_ffmpeg():
    for candidate in (
        os.environ.get("IMAGEIO_FFMPEG_EXE"),
        Path(__file__).with_name("ffmpeg.exe"),
        shutil.which("ffmpeg"),
        FFMPEG_ON_THIS_PC,
    ):
        if candidate and Path(candidate).is_file():
            return str(candidate)
    raise RuntimeError("未找到 FFmpeg。请将 ffmpeg.exe 放到工具所在文件夹。")


def run_ffmpeg(executable, *options):
    result = subprocess.run(
        [executable, "-hide_banner", "-loglevel", "error", "-nostdin", *options],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if result.returncode:
        raise RuntimeError(result.stderr.strip() or "FFmpeg 编码失败。")
    return result.stdout


def generation_metadata():
    return f"comment=LivePhoto generation {secrets.token_hex(16)}"


def motion_filter(width, height, effect, level):
    frames = FPS * DURATION
    strength = MOTION_LEVELS[level]
    if effect in NATURAL_EFFECTS:
        return natural_motion_filter(width, height, effect, strength)
    progress = f"on/{frames - 1}"
    ease = f"(1-cos(PI*{progress}))/2"
    mid_x = "(iw-iw/zoom)/2"
    mid_y = "(ih-ih/zoom)/2"
    zoom, x, y = {
        "handheld": (
            f"1+{0.034 * strength}*(1+0.18*sin(PI*{progress}))",
            f"{mid_x}*(1+0.46*sin(2.3*PI*{progress})+0.12*sin(7.5*PI*{progress}))",
            f"{mid_y}*(1+0.36*sin(1.7*PI*{progress})+0.10*sin(6.2*PI*{progress}))",
        ),
        "push": (f"1+{0.12 * strength}*{ease}", mid_x, mid_y),
        "pull": (f"1+{0.12 * strength}*(1-{ease})", mid_x, mid_y),
        "pan-x": (f"1+{0.14 * strength}", f"(iw-iw/zoom)*{ease}", mid_y),
        "pan-y": (f"1+{0.14 * strength}", mid_x, f"(ih-ih/zoom)*{ease}"),
        "breath": (f"1+{0.10 * strength}*pow(sin(PI*{progress}),2)", mid_x, mid_y),
        "still": ("1", mid_x, mid_y),
    }[effect]
    # Supersampling reduces visible stepping in small shifts.
    filters = (
        "scale=iw*3:ih*3:flags=lanczos,"
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={frames}:s={width}x{height}:fps={FPS}"
    )
    if effect == "handheld":
        # Trim the rotated border and keep the original output dimensions.
        roll = 0.009 * strength * min(width / height, height / width)
        if min(width, height) >= 32:
            filters += (
                f",rotate='{roll}*(0.78*sin(2.4*t)+0.22*sin(10*t))',"
                "crop=w='trunc(iw*0.976/2)*2':h='trunc(ih*0.976/2)*2',"
                f"scale={width}:{height}:flags=lanczos"
            )
    return filters + ",setsar=1"


def natural_motion_filter(width, height, effect, strength):
    food = effect == "food-natural"
    t = f"on/{FPS}"
    progress = f"on/{FPS * DURATION - 1}"
    push = 0.018 if food else 0.004
    zoom = f"1.014+{push * strength}*(0.75*{progress}+0.25*(1-cos(PI*{progress}))/2)"
    # Small, slow shifts on separate axes avoid a mechanical, repeating shake.
    drift = strength * (1.0 if food else 0.72)
    x = f"(iw-iw/zoom)/2+iw*{drift}*(0.0015*sin(2.0*{t})+0.00035*sin(5.7*{t}+0.7))"
    y = f"(ih-ih/zoom)/2+ih*{drift}*(0.0011*sin(2.7*{t}+0.4)+0.0003*sin(6.1*{t}))"
    working_w, working_h = width * 2, height * 2
    filters = (
        "scale=iw*2:ih*2:flags=lanczos,"
        f"zoompan=z='{zoom}':x='{x}':y='{y}':d={FPS * DURATION}:"
        f"s={working_w}x{working_h}:fps={FPS}"
    )
    if min(width, height) >= 32:
        # A tiny fixed tilt suggests how the phone was held. Keep signage level.
        aspect_guard = min(1.0, 1.33 * min(width, height) / max(width, height))
        tilt = -0.006 * aspect_guard if food else 0.0
        roll = (0.0015 if food else 0.0005) * strength * aspect_guard
        filters += (
            f",rotate='{tilt}+{roll}*(0.78*sin(2.0*t)+0.22*sin(5.7*t))',"
            "crop=w='trunc(iw*0.98/2)*2':h='trunc(ih*0.98/2)*2'"
        )
    return filters + f",scale={width}:{height}:flags=area,setsar=1"


def convert(source, destination, effect="push", level="normal"):
    if effect not in MOTION_EFFECTS or level not in MOTION_LEVELS:
        raise ValueError("请选择有效的动效和幅度。")
    ffmpeg = find_ffmpeg()
    if not source.is_file():
        raise ValueError("找不到原图。")
    if source.resolve() == destination.resolve() or destination.suffix.lower() != ".mp4":
        raise ValueError("请把输出保存为一个新的 MP4 文件。")

    with tempfile.TemporaryDirectory(dir=destination.parent) as temp_dir:
        normalized = Path(temp_dir) / "frame.png"
        output = Path(temp_dir) / "motion.mp4"
        # Normalize orientation and cap the longer edge, keeping even dimensions for H.264.
        scale = "scale=w='min(1440,iw)':h='min(1440,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1"
        run_ffmpeg(ffmpeg, "-i", str(source), "-vf", scale, "-frames:v", "1",
                   "-threads", "1", "-update", "1", str(normalized))
        with normalized.open("rb") as frame:
            header = frame.read(24)
        width = int.from_bytes(header[16:20], "big")
        height = int.from_bytes(header[20:24], "big")
        motion = motion_filter(width, height, effect, level)
        run_ffmpeg(
            ffmpeg, "-i", str(normalized), "-vf", motion, "-an", "-c:v", "libx264",
            "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
            "-metadata", generation_metadata(), str(output),
        )
        output.replace(destination)


def run_desktop():
    root = Tk()
    root.withdraw()
    try:
        selected = filedialog.askopenfilename(
            parent=root, title="选择静态图片",
            filetypes=[("图片", "*.jpg *.jpeg *.png *.webp *.bmp *.tif *.tiff"), ("所有文件", "*.*")],
        )
        if not selected:
            return
        source = Path(selected)
        selected_output = filedialog.asksaveasfilename(
            parent=root, title="保存要传给 iPhone 的短片", defaultextension=".mp4",
            initialdir=str(source.parent), initialfile=f"{source.stem}-实况素材.mp4",
            filetypes=[("MP4 视频", "*.mp4")],
        )
        if not selected_output:
            return
        destination = Path(selected_output)
        convert(source, destination)
        messagebox.showinfo(
            "短片已生成",
            f"{destination}\n\n请传到 iPhone，用支持「视频转实况」的 App 保存到「照片」。",
            parent=root,
        )
    except (OSError, RuntimeError, ValueError) as error:
        messagebox.showerror("转换失败", str(error), parent=root)
    finally:
        root.destroy()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="从静态图片生成 3 秒的 iPhone 实况素材。")
    parser.add_argument("image", type=Path, nargs="?")
    parser.add_argument("output", type=Path, nargs="?")
    args = parser.parse_args()
    if args.image is None and args.output is None:
        run_desktop()
    elif args.image is None or args.output is None:
        parser.error("请同时提供输入图片和输出 MP4 的路径。")
    else:
        convert(args.image, args.output)
