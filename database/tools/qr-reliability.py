"""Benchmark local decoders on deterministic synthetic prescription QR images."""

import base64
import importlib.metadata
import json
import random
import statistics
import time

import cv2
import numpy as np
import zxingcpp

SEED = 731925
SAMPLES = 24


def render(token):
    matrix = cv2.QRCodeEncoder_create().encode(token)
    padded = cv2.copyMakeBorder(matrix, 4, 4, 4, 4, cv2.BORDER_CONSTANT, value=255)
    return cv2.resize(padded, None, fx=8, fy=8, interpolation=cv2.INTER_NEAREST)


def variants(image):
    size = image.shape[0]
    y, x = np.indices(image.shape)
    yield "reference", image
    for resolution in (80, 120, 200, 640):
        yield f"resolution_{resolution}", cv2.resize(image, (resolution, resolution), interpolation=cv2.INTER_AREA)
    # Place the image on a larger white canvas before rotation to preserve its quiet zone.
    canvas = cv2.copyMakeBorder(image, size // 3, size // 3, size // 3, size // 3, cv2.BORDER_CONSTANT, value=255)
    center = tuple(dim / 2 for dim in canvas.shape[::-1])
    for degrees in (15, 35, 90, 143):
        affine = cv2.getRotationMatrix2D(center, degrees, 1)
        yield f"rotation_{degrees}", cv2.warpAffine(canvas, affine, canvas.shape[::-1], borderValue=255)
    for quality in (10, 30, 65):
        ok, jpeg = cv2.imencode(".jpg", image, [cv2.IMWRITE_JPEG_QUALITY, quality])
        assert ok
        yield f"jpeg_{quality}", cv2.imdecode(jpeg, cv2.IMREAD_GRAYSCALE)
    yield "dim", (image * 0.25 + 15).astype(np.uint8)
    yield "uneven_light", np.clip(image * (0.22 + x / size * 0.65) + y / size * 36, 0, 255).astype(np.uint8)
    yield "glare", np.clip(image * 0.75 + 155 * np.exp(-((x - 0.7 * size) ** 2 + (y - 0.4 * size) ** 2)
                                                     / ((size * 0.13) ** 2)), 0, 255).astype(np.uint8)
    for sigma in (1.5, 3.0, 5.0):
        yield f"blur_{sigma:g}", cv2.GaussianBlur(image, (0, 0), sigma)
    corners = np.float32([(0, 0), (size - 1, 0), (size - 1, size - 1), (0, size - 1)])
    for strength in (0.1, 0.22):
        shift = strength * size
        target = corners + np.float32([(shift, shift), (-shift, 0), (0, -shift), (0, 0)])
        project = cv2.getPerspectiveTransform(corners, target)
        yield f"perspective_{strength:g}", cv2.warpPerspective(image, project, (size, size), borderValue=255)
    for fraction in (0.07, 0.13, 0.20):
        damaged = image.copy()
        start = size // 2
        damaged[start:start + int(size * fraction), start:start + int(size * fraction)] = 255
        yield f"damage_{fraction:g}", damaged
    yield "negative_blank", np.full_like(image, 255)


def benchmark():
    rng = random.Random(SEED)
    timings = {"opencv": [], "zxing": []}
    grouped = {}
    detector = cv2.QRCodeDetector()

    def opencv(image):
        return detector.detectAndDecode(image)[0]

    def zxing(image):
        barcode = zxingcpp.read_barcode(image, formats=zxingcpp.BarcodeFormat.QRCode)
        return barcode.text if barcode else ""

    for _ in range(SAMPLES):
        token = "vritan-rx-" + base64.urlsafe_b64encode(rng.randbytes(32)).decode().rstrip("=")
        for label, image in variants(render(token)):
            expected = "" if label == "negative_blank" else token
            scores = grouped.setdefault(label, {"samples": 0, "opencv": 0, "zxing": 0, "union": 0, "incorrect_nonempty": 0})
            scores["samples"] += 1
            outcomes = []
            for name, decoder in (("opencv", opencv), ("zxing", zxing)):
                start = time.perf_counter_ns()
                observed = decoder(image)
                timings[name].append((time.perf_counter_ns() - start) / 1_000_000)
                matches = observed == expected
                scores[name] += matches
                scores["incorrect_nonempty"] += bool(observed and not matches)
                outcomes.append(matches)
            scores["union"] += any(outcomes)
    return {
        "seed": SEED,
        "versions": {"opencv": cv2.__version__, "numpy": np.__version__, "zxing": importlib.metadata.version("zxing-cpp")},
        "variants": grouped,
        "milliseconds": {
            name: {"median": round(statistics.median(values), 3),
                   "p95": round(statistics.quantiles(values, n=20)[18], 3)}
            for name, values in timings.items()
        },
    }


if __name__ == "__main__":
    print(json.dumps(benchmark(), indent=2))
