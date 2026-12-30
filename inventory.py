#!/usr/bin/env python3
"""只读盘点 Android 媒体索引和已下载原片。无网络上传、导入或删除操作。"""

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

COLUMNS = "_id:_size:datetaken:date_modified:is_favorite:volume_name:relative_path:_display_name"
ROW = re.compile(
    r"Row: \d+ _id=(\d+), _size=(\d+|NULL), datetaken=(\d+|NULL), "
    r"date_modified=(\d+|NULL), is_favorite=(0|1|NULL), volume_name=([^,]+), "
    r"relative_path=(.*?), _display_name=(.+)"
)
MOTION = re.compile(
    rb"""(?:MotionPhoto|MicroVideo)\s*(?:=\s*["']1["']|>\s*1\s*<)|video/mp4""",
    re.IGNORECASE,
)


def parse_index(raw, kind):
    if raw.strip() == "No result found.":
        return
    if not raw.strip():
        raise ValueError("手机返回空响应，请检查连接和媒体权限")
    for line in raw.splitlines():
        match = ROW.fullmatch(line)
        if not match:
            raise ValueError(
                "无法解析手机媒体索引，未生成不完整清单。请检查系统版本和媒体权限"
            )
        mid, size, taken, changed, favorite, volume, folder, name = match.groups()
        yield {
            "source": "phone",
            "kind": kind,
            "id": mid,
            "volume": volume,
            "folder": folder,
            "name": name,
            "size": None if size == "NULL" else int(size),
            "taken_ms": taken,
            "modified_s": changed,
            "favorite": favorite,
        }


def phone_index():
    if not shutil.which("adb"):
        raise ValueError("未找到 adb")
    for kind, table in (("image", "images"), ("video", "video")):
        result = subprocess.run(
            [
                "adb",
                "shell",
                "-T",
                "content",
                "query",
                "--uri",
                f"content://media/external/{table}/media",
                "--projection",
                COLUMNS,
            ],
            check=False,
            capture_output=True,
            text=True,
            timeout=180,
        )
        if result.returncode or "Error while accessing provider" in result.stdout:
            raise ValueError(
                "读取手机失败。请检查 adb devices、设备授权和媒体访问权限。"
                + result.stderr[:180]
            )
        yield from parse_index(result.stdout, kind)


def local_index(root):
    if not root.is_dir() or root.is_symlink():
        raise ValueError(f"请选择解压后的普通原片目录：{root}")

    def fail(error):
        raise error

    for folder, _, names in os.walk(root, onerror=fail):
        for name in sorted(names):
            path = Path(folder) / name
            if (
                path.is_symlink()
                or not path.is_file()
                or name == ".DS_Store"
                or name.startswith("._")
            ):
                continue
            before = path.stat()
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                head = stream.read(1024 * 1024)
                digest.update(head)
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            after = path.stat()
            if (before.st_size, before.st_mtime_ns) != (
                after.st_size,
                after.st_mtime_ns,
            ):
                raise ValueError(f"读取期间文件有变化，请下载完成后再试：{path}")
            candidate = path.suffix.lower() in {
                ".jpg",
                ".jpeg",
                ".heif",
                ".heic",
                ".avif",
            } and bool(MOTION.search(head))
            yield {
                "source": str(root.resolve()),
                "folder": str(path.parent.relative_to(root)),
                "name": name,
                "size": before.st_size,
                "sha256": digest.hexdigest(),
                "motion_hint": candidate,
            }


def summarize(rows):
    sizes, hashes = defaultdict(set), Counter()
    for item in rows:
        size = item["size"]
        if size is not None:
            sizes[unicodedata.normalize("NFC", item["name"]).casefold()].add(size)
        if "sha256" in item:
            hashes[item["sha256"]] += 1
    for item in rows:
        item["check_size"] = (
            len(sizes[unicodedata.normalize("NFC", item["name"]).casefold()]) > 1
        )
        if "sha256" in item:
            item["same_bytes_count"] = hashes[item["sha256"]]
    return {
        "phone_images": sum(x.get("kind") == "image" for x in rows),
        "phone_videos": sum(x.get("kind") == "video" for x in rows),
        "phone_GiB": round(
            sum((x["size"] or 0) for x in rows if x["source"] == "phone") / 2**30, 3
        ),
        "unknown_or_zero_size": sum(not x["size"] for x in rows),
        "local_files": sum(hashes.values()),
        "local_distinct_hashes": len(hashes),
        "local_motion_candidates": sum(bool(x.get("motion_hint")) for x in rows),
        "names_with_size_variants": sum(len(s) > 1 for s in sizes.values()),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--phone", action="store_true", help="读取唯一已授权手机的本地媒体索引"
    )
    parser.add_argument(
        "--folder",
        type=Path,
        action="append",
        default=[],
        help="已下载并解压的原片目录，可多次指定",
    )
    parser.add_argument("--out", type=Path, help="新建 JSON 报告。省略时仅显示汇总")
    args = parser.parse_args()
    if not args.phone and not args.folder:
        parser.error("请提供 --phone 或 --folder")
    roots = [p.resolve() for p in args.folder]
    for i, p in enumerate(roots):
        if any(p == q or p in q.parents or q in p.parents for q in roots[:i]):
            parser.error("请勿重复指定或嵌套原片目录")
        if args.out and p in args.out.resolve().parents:
            parser.error("请把报告放在原片目录外")
    rows = list(phone_index()) if args.phone else []
    for path in args.folder:
        rows.extend(local_index(path))
    summary = summarize(rows)
    if args.out:
        with open(
            args.out, "x", encoding="utf-8", opener=lambda p, f: os.open(p, f, 0o600)
        ) as f:
            json.dump(
                {"summary": summary, "files": rows}, f, ensure_ascii=False, indent=2
            )
    print(json.dumps(summary, indent=2))
    print("手机仅统计本地媒体索引，云端、私密及未索引内容需另查。动态标记仅供筛查。")


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        sys.exit(str(exc))
