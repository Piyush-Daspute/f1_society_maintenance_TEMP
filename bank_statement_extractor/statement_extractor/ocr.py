"""OCR component: a thin, dependency-free wrapper around the Tesseract command line."""
from __future__ import annotations

import csv
import io
import os
import shutil
import statistics
import subprocess
from dataclasses import dataclass, field

from PIL import Image, ImageOps


class OcrError(RuntimeError):
    pass


def find_tesseract() -> str:
    configured = os.getenv("TESSERACT_CMD", "").strip()
    if configured:
        if not os.path.isfile(configured):
            raise OcrError("TESSERACT_CMD does not point to an existing file: " + configured)
        return configured
    found = shutil.which("tesseract")
    if found:
        return found
    for base in (os.getenv("ProgramFiles", r"C:\Program Files"),
                 os.getenv("ProgramFiles(x86)", r"C:\Program Files (x86)"),
                 os.path.join(os.getenv("LOCALAPPDATA", ""), "Programs")):
        candidate = os.path.join(base, "Tesseract-OCR", "tesseract.exe")
        if os.path.isfile(candidate):
            return candidate
    raise OcrError(
        "Tesseract OCR was not found. This statement is an image-only PDF and needs it. "
        "Windows: install from https://github.com/UB-Mannheim/tesseract/wiki (or run "
        "'winget install UB-Mannheim.TesseractOCR'), then re-run. Linux: apt install tesseract-ocr.")


@dataclass
class OcrWord:
    text: str
    left: int
    top: int
    width: int
    height: int
    conf: float


@dataclass
class OcrResult:
    text: str = ""
    confidence: float | None = None
    words: list = field(default_factory=list)


def prepare(image: Image.Image, scale: int = 4, pad: int = 14, binarize: int | None = None) -> Image.Image:
    gray = image.convert("L")
    if scale != 1:
        gray = gray.resize((gray.width * scale, gray.height * scale), Image.LANCZOS)
    gray = ImageOps.autocontrast(gray, cutoff=1)
    if binarize:
        gray = gray.point(lambda v: 255 if v > binarize else 0)
    return ImageOps.expand(gray, border=pad, fill=255)


def has_ink(image: Image.Image, threshold: int = 150, min_pixels: int = 14) -> bool:
    """True when a cell contains anything darker than the grid lines (text, not blank)."""
    gray = image.convert("L")
    hist = gray.histogram()
    return sum(hist[:threshold]) >= min_pixels


def dark_fraction(image: Image.Image, threshold: int = 60) -> float:
    gray = image.convert("L")
    hist = gray.histogram()
    return sum(hist[:threshold]) / max(1, gray.width * gray.height)


def run(image: Image.Image, psm: int = 6, whitelist: str | None = None, scale: int = 4,
        executable: str | None = None, timeout: int = 60, binarize: int | None = None) -> OcrResult:
    exe = executable or find_tesseract()
    buf = io.BytesIO()
    prepare(image, scale, binarize=binarize).save(buf, format="PNG")
    cmd = [exe, "stdin", "stdout", "--psm", str(psm), "--oem", "1", "-l", "eng",
           "-c", "preserve_interword_spaces=1", "-c", "user_defined_dpi=300"]
    if whitelist:
        cmd += ["-c", f"tessedit_char_whitelist={whitelist}"]
    cmd.append("tsv")
    env = dict(os.environ, OMP_THREAD_LIMIT="1")
    try:
        proc = subprocess.run(cmd, input=buf.getvalue(), stdout=subprocess.PIPE,
                              stderr=subprocess.PIPE, timeout=timeout, env=env)
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise OcrError(f"Tesseract could not be run: {exc}") from exc
    if proc.returncode:
        raise OcrError("Tesseract failed: " + proc.stderr.decode("utf-8", "replace")[:200])
    return _parse_tsv(proc.stdout.decode("utf-8", "replace"), scale)


def _parse_tsv(tsv: str, scale: int) -> OcrResult:
    lines: dict = {}
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        if row.get("level") != "5":
            continue
        text = (row.get("text") or "").strip()
        if not text:
            continue
        try:
            word = OcrWord(text, int(row["left"]), int(row["top"]), int(row["width"]),
                           int(row["height"]), float(row["conf"]))
        except (KeyError, TypeError, ValueError):
            continue
        key = (int(row["block_num"]), int(row["par_num"]), int(row["line_num"]))
        lines.setdefault(key, []).append(word)
    out_lines, words = [], []
    for key in sorted(lines):
        ws = sorted(lines[key], key=lambda w: w.left)
        char_w = statistics.median([w.width / max(1, len(w.text)) for w in ws])
        parts = [ws[0].text]
        for prev, cur in zip(ws, ws[1:]):
            gap = cur.left - (prev.left + prev.width)
            # a wide gap is a column-like separator in the bank's narration ("UBI   MANGALAM")
            parts.append("   " if gap > 2.4 * char_w else " ")
            parts.append(cur.text)
        out_lines.append("".join(parts))
        words.extend(ws)
    confs = [w.conf for w in words if w.conf >= 0]
    return OcrResult("\n".join(out_lines), statistics.mean(confs) if confs else None, words)
