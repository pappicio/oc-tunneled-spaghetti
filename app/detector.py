#!/usr/bin/env python3
"""The PrintGuard model, in a process of its own: started when a print is watched, ended when it is not. So its memory
(numpy, NCNN, the model) comes back whole, and the web page never waits for it.
SPDX-License-Identifier: AGPL-3.0-only

usage: detector.py MODELS_DIR standard|light      (with the Python that has ncnn, numpy and Pillow; the weights, downloaded
by scripts/models.py, are in the folder "models" of its environment)
stdin:  a JSON line {"quad": [8 numbers], "size": N}, then N bytes of JPEG.     stdout: a JSON line with the answer.

The picture is prepared as the metadata of PrintGuard say: the zone of the plate is straightened, cut in overlapping
squares if it is long, resized on the short side (Pillow bilinear), cropped in the centre, normalised as ImageNet. The
score is the one of the worst square."""
import io
import json
import math
import os
import sys
import time

import ncnn
import numpy as np
from PIL import Image

MEAN, STD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)
KINDS = {"standard": (224, 256), "light": (256, 293)}       # side of the model, side before the crop


class Quad:
    """Perspective: the unit square onto the corners tl, tr, br, bl (pixels)."""

    def __init__(self, q):
        x0, y0, x1, y1, x2, y2, x3, y3 = q
        sx, sy = x0 - x1 + x2 - x3, y0 - y1 + y2 - y3
        dx1, dx2, dy1, dy2 = x1 - x2, x3 - x2, y1 - y2, y3 - y2
        den = dx1 * dy2 - dx2 * dy1
        den = den if abs(den) > 1e-9 else 1e-9
        self.g, self.h = (sx * dy2 - dx2 * sy) / den, (dx1 * sy - sx * dy1) / den
        self.a, self.b, self.c = x1 - x0 + self.g * x1, x3 - x0 + self.h * x3, x0
        self.d, self.e, self.f = y1 - y0 + self.g * y1, y3 - y0 + self.h * y3, y0

    def at(self, u, v):
        w = self.g * u + self.h * v + 1.0
        return (self.a * u + self.b * v + self.c) / w, (self.d * u + self.e * v + self.f) / w

    def straighten(self, picture, w, h):
        return picture.transform((w, h), Image.PERSPECTIVE, (
            self.a / w, self.b / h, self.c, self.d / w, self.e / h, self.f, self.g / w, self.h / h), Image.BILINEAR)


def zone_size(q, width, height):
    """Width and height of the straightened zone. The plate is square: a zone that is almost square becomes so."""
    w = round(max(math.dist(q[0:2], q[2:4]), math.dist(q[6:8], q[4:6])))
    h = round(max(math.dist(q[0:2], q[6:8]), math.dist(q[2:4], q[4:6])))
    if max(w, h) <= 1.6 * min(w, h):
        w = h = max(w, h)
    w, h = min(w, width), min(h, height)
    if h < w <= 1.6 * h:
        w = h
    if w < h <= 1.6 * w:
        h = w
    return w, h


def tiles(w, h):
    """Left/top corners of the squares along the long side: 20 % of overlap, at most 4 sides of length."""
    side, longer = min(w, h), max(w, h)
    span = min(longer, side * 4)
    margin, count = (longer - span) // 2, 1
    if span > 1.2 * side:
        count = max(2, math.ceil((span / side - 0.2) / 0.8))
    for i in range(count):
        pos = margin + ((span - side) // 2 if count == 1 else math.floor(i * (span - side) / (count - 1) + 0.5))
        yield (pos, 0) if w >= h else (0, pos)


class Detector:
    def __init__(self, folder, kind):
        self.size, self.resized = KINDS[kind]
        self.net = ncnn.Net()
        self.net.opt.use_vulkan_compute = False
        self.net.opt.num_threads = 1            # one core at most: the others are for Klipper
        path = os.path.join(folder, kind)
        if self.net.load_param(path + ".param") or self.net.load_model(os.path.join(sys.prefix, "models", kind + ".bin")):
            raise OSError("cannot load the %s model" % kind)
        self.input, self.output = self.net.input_names()[0], self.net.output_names()[0]

    def tile(self, picture, x, y, side):
        r, s = self.resized, self.size
        small = picture.crop((x, y, x + side, y + side)).resize((r, r), Image.BILINEAR)
        off = (r - s) // 2
        data = np.asarray(small.crop((off, off, off + s, off + s)), np.float32) / 255.0
        data = np.ascontiguousarray(((data - MEAN) / STD).transpose(2, 0, 1))
        ex = self.net.create_extractor()
        ex.input(self.input, ncnn.Mat(data).clone())
        code, out = ex.extract(self.output)
        value = float(np.array(out).flat[0]) if code == 0 else -1.0
        if not 0.0 <= value <= 1.0:
            raise ValueError("the model gave no score")
        return value

    def score(self, jpeg, quad):
        t0 = time.monotonic()
        picture = Image.open(io.BytesIO(jpeg), formats=["JPEG"])
        if picture.width * picture.height > 20_000_000:
            raise ValueError("picture too large")
        picture = picture.convert("RGB")
        t1, (width, height) = time.monotonic(), picture.size
        q = [v * (height if k % 2 else width) / 100.0 for k, v in enumerate(quad)]
        w, h = zone_size(q, width, height)
        if min(w, h) < 16:
            raise ValueError("the zone is too small")
        zone, side = Quad(q), min(w, h)
        flat = zone.straighten(picture, w, h)
        found = [(self.tile(flat, x, y, side), x, y) for x, y in tiles(w, h)]
        best, x, y = max(found, key=lambda f: f[0])
        corners = [zone.at((x + u * side) / w, (y + v * side) / h) for u, v in ((0, 0), (1, 0), (1, 1), (0, 1))]
        return {"score": best, "tiles": len(found), "width": width, "height": height,
                "tile": [100.0 * v / s for c in corners for v, s in zip(c, (width, height))],
                "decode_ms": (t1 - t0) * 1000, "infer_ms": (time.monotonic() - t1) * 1000}


def main():
    out = os.fdopen(os.dup(1), "w")
    os.dup2(2, 1)                       # NCNN may write its own lines on stdout
    os.nice(19)
    detector = Detector(sys.argv[1], sys.argv[2])
    out.write('{"ready": true}\n')
    out.flush()
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return
        ask = json.loads(line)
        jpeg = sys.stdin.buffer.read(ask["size"])
        try:
            answer = detector.score(jpeg, ask["quad"])
        except (OSError, ValueError, SyntaxError) as e:
            answer = {"error": str(e) or type(e).__name__}
        out.write(json.dumps(answer) + "\n")
        out.flush()


if __name__ == "__main__":
    main()
