"""Post frames to a running server without any hardware.

Useful for testing the full loop before the ESP32-CAM is flashed, and for
replaying real photos through a real vision model.

    python -m laptop.fake_camera                       # one generated frame
    python -m laptop.fake_camera photo.jpg other.jpg   # real images
    python -m laptop.fake_camera --count 5 --interval 3
"""

import argparse
import io
import sys
import time
from pathlib import Path

import requests
from PIL import Image, ImageDraw


def placeholder(label):
    """A frame with a timestamp on it, so you can tell frames apart."""
    image = Image.new("RGB", (640, 480), (58, 64, 74))
    draw = ImageDraw.Draw(image)
    draw.rectangle((40, 40, 600, 440), outline=(150, 160, 175), width=3)
    draw.text((60, 70), "synthetic frame", fill=(230, 234, 240))
    draw.text((60, 100), label, fill=(230, 234, 240))
    buffer = io.BytesIO()
    image.save(buffer, format="JPEG", quality=85)
    return buffer.getvalue()


def post(url, camera, payload):
    response = requests.post(
        url, params={"camera": camera}, data=payload,
        headers={"Content-Type": "image/jpeg"}, timeout=180,
    )
    response.raise_for_status()
    return response.json()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("images", nargs="*", type=Path,
                        help="JPEG/PNG files to send. Omit to generate frames.")
    parser.add_argument("--server", default="http://127.0.0.1:8000")
    parser.add_argument("--camera", default="esp32cam-1")
    parser.add_argument("--count", type=int, default=1,
                        help="Frames to send when no images are given.")
    parser.add_argument("--interval", type=float, default=2.0,
                        help="Seconds between frames.")
    args = parser.parse_args(argv)

    url = args.server.rstrip("/") + "/camera/frame"

    if args.images:
        frames = []
        for path in args.images:
            if not path.exists():
                parser.error("No such file: {}".format(path))
            frames.append((path.name, path.read_bytes()))
    else:
        frames = [("generated #{}".format(i + 1), None)
                  for i in range(args.count)]

    for index, (label, payload) in enumerate(frames):
        if payload is None:
            payload = placeholder(time.strftime("%Y-%m-%d %H:%M:%S"))

        try:
            result = post(url, args.camera, payload)
        except requests.RequestException as exc:
            print("{}: failed - {}".format(label, exc))
            return 1

        print("{}: {} observation(s), evidence {}{}".format(
            label, result["observations"], result["evidence"],
            "" if result["ok"] else " [error: {}]".format(result["error"])))
        if result.get("summary"):
            print("    {}".format(result["summary"]))

        if index + 1 < len(frames):
            time.sleep(args.interval)

    return 0


if __name__ == "__main__":
    sys.exit(main())
