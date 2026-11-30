"""Animate a region around a point chosen in the photo."""
import subprocess
from tempfile import TemporaryFile

import numpy as np


EFFECTS = ("steam", "water")
NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def read_frame(ffmpeg, source):
    process = subprocess.run(
        [ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin", "-i", str(source),
         "-vf", "scale=w='min(1440,iw)':h='min(1440,ih)':force_original_aspect_ratio=decrease:force_divisible_by=2",
         "-frames:v", "1", "-c:v", "ppm", "-threads", "1", "-f", "image2pipe", "-"],
        capture_output=True, check=False, creationflags=NO_WINDOW,
    )
    if process.returncode:
        raise RuntimeError(process.stderr.decode(errors="replace"))
    signature, size, maximum, pixels = process.stdout.split(b"\n", 3)
    width, height = map(int, size.split())
    if signature != b"P6" or maximum != b"255" or width < 4 or height < 4:
        raise ValueError("图片太小或无法解析。")
    return np.frombuffer(pixels, dtype=np.uint8).reshape(height, width, 3)


def steam(base, x, y, strength, time):
    height = np.clip(y, 0, 1)
    life = np.maximum(0, np.sin(np.pi * height)) ** 1.22
    density = np.zeros_like(x)
    for offset, phase, opacity in ((-0.18, 0.3, 0.20), (0.04, 2.4, 0.22), (0.22, 4.0, 0.13)):
        drift = height * (0.27 * np.sin(5 * height - 2.7 * time + phase)
                          + 0.11 * np.sin(12 * height - 4.1 * time + phase))
        center = offset * (0.60 + 0.75 * height) + drift
        width = 0.07 + 0.12 * height
        wisp = np.exp(-((x - center) / width) ** 2)
        texture = 0.69 + 0.20 * np.sin(14 * height - 5.2 * time + phase)
        texture += 0.11 * np.sin(23 * height - 7.1 * time - 8 * x + phase)
        density += opacity * wisp * texture
    alpha = (np.clip(density * life * strength, 0, 0.38) * np.clip(1 - x**8, 0, 1))[..., None]
    return base + (255 - base) * alpha


def water(base, x, y, strength, time, columns, rows, radius):
    edge = np.clip((1 - x * x - y * y) / 0.55, 0, 1)
    edge = edge * edge * (3 - 2 * edge)
    wave = 15 * y + 3 * x - 5.9 * time
    ripple = 9 * y - 5 * x - 3.4 * time
    amplitude = min(4.2, radius * 0.012) * strength
    shift_x = amplitude * edge * (0.67 * np.sin(wave) + 0.32 * np.sin(ripple))
    shift_y = amplitude * edge * (0.31 * np.sin(wave + 1) + 0.17 * np.sin(ripple + 1))
    highlight = (edge * strength * (2.3 * np.sin(wave) + 1.6 * np.sin(ripple)))[..., None]
    return sample_rgb(base, columns + shift_x, rows + shift_y) + highlight


def sample_rgb(base, sample_x, sample_y):
    sample_x = np.clip(sample_x, 0, base.shape[1] - 1)
    sample_y = np.clip(sample_y, 0, base.shape[0] - 1)
    left, top = sample_x.astype(np.intp), sample_y.astype(np.intp)
    right = np.minimum(left + 1, base.shape[1] - 1)
    bottom = np.minimum(top + 1, base.shape[0] - 1)
    mix_x, mix_y = (sample_x - left)[..., None], (sample_y - top)[..., None]
    upper = base[top, left] * (1 - mix_x) + base[top, right] * mix_x
    lower = base[bottom, left] * (1 - mix_x) + base[bottom, right] * mix_x
    return upper * (1 - mix_y) + lower * mix_y


def render(ffmpeg, source, destination, effect, strength, point, fps, duration, generation_metadata):
    original = read_frame(ffmpeg, source)
    frame = original.copy()
    height, width = original.shape[:2]
    cx, cy = point[0] * (width - 1), point[1] * (height - 1)
    short = min(width, height)
    if effect == "steam":
        radius_x, radius_y = short * 0.17, short * 0.40
        top, bottom = max(0, int(cy - radius_y)), min(height, int(cy) + 1)
    else:
        radius_x, radius_y = short * 0.23, short * 0.15
        top, bottom = max(0, int(cy - radius_y)), min(height, int(cy + radius_y) + 1)
    left, right = max(0, int(cx - radius_x)), min(width, int(cx + radius_x) + 1)
    patch = frame[top:bottom, left:right]
    base = original[top:bottom, left:right].astype(np.float32)
    rows, columns = np.indices(patch.shape[:2], dtype=np.float32)
    x = (columns + left - cx) / radius_x
    y = (cy - (rows + top)) / radius_y

    def frames():
        for index in range(fps * duration):
            time = index / fps
            if effect == "steam":
                pixels = steam(base, x, y, strength, time)
            else:
                pixels = water(base, x, y, strength, time, columns, rows, radius_x)
            patch[:] = np.rint(pixels).clip(0, 255).astype(np.uint8)
            yield frame

    encode_frames(ffmpeg, destination, width, height, fps, frames(), generation_metadata)


def encode_frames(ffmpeg, destination, width, height, fps, frames, generation_metadata):
    command = [
        ffmpeg, "-hide_banner", "-loglevel", "error", "-nostdin",
        "-f", "rawvideo", "-pixel_format", "rgb24", "-video_size", f"{width}x{height}",
        "-framerate", str(fps), "-i", "pipe:0", "-an", "-c:v", "libx264",
        "-crf", "17", "-pix_fmt", "yuv420p", "-movflags", "+faststart",
        "-metadata", generation_metadata, str(destination),
    ]
    with TemporaryFile() as errors:
        with subprocess.Popen(command, stdin=subprocess.PIPE, stderr=errors, creationflags=NO_WINDOW) as encoder:
            try:
                for frame in frames:
                    encoder.stdin.write(frame.tobytes())
            except BrokenPipeError:
                pass
            finally:
                try:
                    encoder.stdin.close()
                except BrokenPipeError:
                    pass
            if encoder.wait():
                errors.seek(0)
                raise RuntimeError(errors.read().decode(errors="replace") or "短片编码失败。")
