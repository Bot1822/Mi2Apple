"""Read only the first part of indexed JPEG files from an authorised Xiaomi device."""

import json
import os
import re
import shlex
import subprocess
import sys
from collections import Counter
from pathlib import Path

from inventory import MOTION, phone_index

REFERENCE = re.compile(
    rb'\{\s*"sha1"\s*:\s*"([a-fA-F0-9]{40})"(?:\s*,\s*"ext"\s*:\s*"([a-zA-Z0-9]{1,10})")?\s*\}'
)
LIMIT = 32768


def camera_model(header):
    i = header.find(b"Exif\0\0")
    if i < 0:
        return None
    t = header[i + 6 :]
    if t[:4] not in (b"II*\0", b"MM\0*"):
        return None

    def val(buf):
        return int.from_bytes(buf, "little" if t[:2] == b"II" else "big")

    start = val(t[4:8])
    for n in range(min(256, val(t[start : start + 2]))):
        pos = start + 2 + 12 * n
        e = t[pos : pos + 12]
        if val(e[:2]) == 272 and val(e[2:4]) == 2:
            length, offset = val(e[4:8]), val(e[8:12])
            if 0 < length <= 128:
                raw = e[8 : 8 + length] if length <= 4 else t[offset : offset + length]
                return raw.rstrip(b"\0 ").decode("ascii", "replace")
    return None


def classify(row, header):
    row["model"] = camera_model(header)
    ref = REFERENCE.search(header)
    if ref:
        row["referenced_sha1"] = ref[1].decode().lower()
        row["referenced_ext"] = ref[2].decode().lower() if ref[2] else None
    row["motion_name"] = row["name"].upper().startswith("MVIMG_")
    row["motion_hint"] = bool(MOTION.search(header))
    row["hdr_hint"] = b"hdrgm:" in header
    if not header.startswith(b"\xff\xd8"):
        row["unexpected_header"] = True


def read_group(group, limit=LIMIT):
    paths = []
    for row in group:
        relative = Path(row["folder"]) / row["name"]
        if (
            relative.is_absolute()
            or ".." in relative.parts
            or row["volume"] != "external_primary"
        ):
            raise ValueError("不支持的存储卷或相对路径")
        paths.append(shlex.quote("/sdcard/" + str(relative)))
    cmd = "head -q -c " + str(limit) + " " + " ".join(paths)
    r = subprocess.run(
        ["adb", "shell", "-T", cmd],
        check=False,
        capture_output=True,
        timeout=90,
    )
    lengths = [min(row["size"], limit) for row in group]
    if r.returncode or len(r.stdout) != sum(lengths):
        if len(group) == 1:
            if (
                subprocess.run(
                    ["adb", "get-state"], check=False, capture_output=True
                ).stdout.strip()
                != b"device"
            ):
                raise ValueError("手机连接中断")
            group[0]["read_error"] = True
            return
        mid = len(group) // 2
        read_group(group[:mid], limit)
        read_group(group[mid:], limit)
        return
    start = 0
    for row, length in zip(group, lengths):
        classify(row, r.stdout[start : start + length])
        start += length


def inspect_headers(rows):
    pics = [
        x
        for x in rows
        if x["volume"] == "external_primary"
        and x["kind"] == "image"
        and x["name"].lower().endswith((".jpg", ".jpeg"))
        and x["size"]
    ]
    for i in range(0, len(pics), 96):
        read_group(pics[i : i + 96])
        if i % 960 == 0:
            print(i, "/", len(pics), flush=True)
    deeper = [
        r
        for r in pics
        if r.get("motion_name")
        and not r.get("motion_hint")
        and not r.get("referenced_sha1")
        and not r.get("unexpected_header")
    ]
    for i in range(0, len(deeper), 32):
        read_group(deeper[i : i + 32], 262144)
    return pics


def main():
    target = Path(sys.argv[1])
    if target.exists():
        sys.exit("报告已存在，请指定新文件名")
    rows = list(phone_index())
    pics = inspect_headers(rows)
    with open(
        target, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)
    ) as out:
        json.dump(rows, out, ensure_ascii=False)
    print(
        "index",
        len(rows),
        "jpeg",
        len(pics),
        "errors",
        sum(1 for x in pics if x.get("read_error") or x.get("unexpected_header")),
    )
    print(
        "refs",
        Counter(
            x.get("referenced_ext") or "unknown"
            for x in pics
            if x.get("referenced_sha1")
        ),
    )
    print(
        "motion name, motion metadata, reference",
        Counter(
            (x.get("motion_name"), x.get("motion_hint"), bool(x.get("referenced_sha1")))
            for x in pics
        ),
    )


if __name__ == "__main__":
    main()
