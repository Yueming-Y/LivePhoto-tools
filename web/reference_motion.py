"""Apply a measured camera path uniformly to a static photograph."""
import json
from math import cos, sin
from pathlib import Path

import numpy as np

from local_motion import encode_frames, read_frame, sample_rgb


EFFECT = "food-reference"
PROFILE_PATH = Path(__file__).with_name("food_motion.json")
PROFILE = json.loads(PROFILE_PATH.read_text(encoding="utf-8"))
# Match the low-amplitude sample the user approved. Other levels stay within
# the scale and rotation measured in the reference path.
STRENGTHS = {"subtle": 0.60, "normal": 0.80, "strong": 1.00}


def render(ffmpeg, source, destination, level, generation_metadata):
    original = read_frame(ffmpeg, source)
    height, width = original.shape[:2]
    encode_frames(ffmpeg, destination, width, height, PROFILE["fps"],
                  camera_frames(original, STRENGTHS[level]), generation_metadata)


def camera_frames(original, strength):
    height, width = original.shape[:2]
    cx, cy = width / 2, height / 2
    short = min(width, height)
    columns = np.arange(width, dtype=np.float32)[None, :] - cx
    rows = np.arange(height, dtype=np.float32)[:, None] - cy
    frame = np.empty_like(original)

    for x, y, scale, roll in PROFILE["frames"]:
        # The framing bias keeps the lower-right edge visible in close-ups.
        dx = (x * strength - 8 / 1080) * short
        dy = (y * strength - 4 / 1080) * short
        zoom = (1 + (scale - 1) * strength) * 1.0005
        angle = roll * strength
        a = cos(angle) / zoom
        b = sin(angle) / zoom
        u = columns - dx
        for start in range(0, height, 96):
            end = min(height, start + 96)
            v = rows[start:end] - dy
            # Use one inverse similarity transform for the whole image.
            # Sampling beyond the source repeats the nearest edge pixel.
            pixels = sample_rgb(original, cx + a * u + b * v, cy - b * u + a * v)
            frame[start:end] = np.rint(pixels).clip(0, 255).astype(np.uint8)
        yield frame
