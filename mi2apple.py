#!/usr/bin/env python3
"""Mi2Apple: prepare selected Android media, then import an explicit batch through PhotoKit."""

import argparse
import fcntl
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from check_originals import hashes, phone_path
from inventory import MOTION
from library_app import launch
from motion import ROOT, convert, require
from scan_headers import REFERENCE

BASE = ROOT / "private"


def read(p):
    return json.loads(p.read_text())


def write(p, data):
    with p.open("x", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)


def digest(path, algo="sha256"):
    with path.open("rb") as f:
        return hashlib.file_digest(f, algo).hexdigest()


def classify(row, cut):
    if row["local_date"] < cut:
        return "早期暂跳过"
    if row.get("read_error") or row.get("unexpected_header") or not row["size"]:
        return "格式待核查"
    if row.get("referenced_sha1"):
        return "等待云原件"
    if row.get("motion_name") and not row.get("motion_hint"):
        return "动态待核查"
    return "本地候选"


def plan(snapshot, cut):
    rows = read(snapshot)
    for x in rows:
        x["local_date"] = (
            datetime.fromtimestamp(int(x["taken_ms"]) / 1000).date().isoformat()
            if x["taken_ms"] not in ("NULL", "0")
            else ""
        )
        x["status"] = classify(x, cut) if x["local_date"] else "日期待核查"
        x["motion_candidate"] = bool(x.get("motion_name") or x.get("motion_hint"))
    return rows


def mark_verified(rows, batch):
    verified = {
        x["key"]
        for x in (
            json.loads(line)
            for line in (BASE / "verified.jsonl").read_text().splitlines()
        )
    }
    originals = {
        x["album"] + Path(x["source"]).name: x["key"]
        for x in read(batch / "batch.json")
        if x["key"] in verified
    }
    candidates = [
        x
        for x in rows
        if x["status"] == "本地候选" and x["folder"] + x["name"] in originals
    ]
    for x in candidates:
        proc = subprocess.run(
            ["adb", "shell", "-T", "sha256sum " + shlex.quote(phone_path(x))],
            capture_output=True,
            text=True,
            check=True,
        )
        if proc.stdout.split()[0] == originals[x["folder"] + x["name"]]:
            x["status"] = "已校验导入"


def report(rows, out):
    out.mkdir(parents=True, exist_ok=False)
    write(out / "plan.json", rows)
    for label in sorted({x["status"] for x in rows}):
        names = [x["folder"] + x["name"] for x in rows if x["status"] == label]
        (out / (label + ".txt")).write_text("".join(n + "\n" for n in names))
    groups = defaultdict(list)
    for r in rows:
        groups[r["folder"].casefold()].append(r)

    def line(label, g):
        c = Counter(x["status"] for x in g)
        return (
            "| "
            + " | ".join(
                [
                    label,
                    str(len(g)),
                    str(c["早期暂跳过"]),
                    str(c["等待云原件"]),
                    str(c["本地候选"]),
                    str(c["已校验导入"]),
                    str(c["格式待核查"] + c["日期待核查"] + c["动态待核查"]),
                    str(
                        sum(
                            x["motion_candidate"] and x["status"] != "早期暂跳过"
                            for x in g
                        )
                    ),
                ]
            )
            + " |"
        )

    body = [
        "# 小米相册迁移清单",
        "",
        "按手机共享媒体索引统计，动态候选与其他列有重叠。相同文件出现在多个相册时保留各条记录。",
        "",
        "| 来源 | 合计 | 早期暂跳过 | 等待云原件 | 本地候选 | 已校验导入 | 异常 | 动态候选 |",
        "|---|---:|---:|---:|---:|---:|---:|---:|",
    ]
    for key, g in sorted(groups.items(), key=lambda it: -len(it[1])):
        body.append(line(g[0]["folder"].replace("|", "\\|"), g))
    body += [
        line("合计", rows),
        "",
        "本地候选表示没有发现云预览标记，准备时还要核查源文件和动态视频。仅云端、私密、隐藏及未被系统索引的内容未计入。下载期间请重新扫描后再安排全量导入。",
    ]
    (out / "summary.md").write_text("\n".join(body) + "\n")
    print(body[-3])


def prepare(rows, names, out):
    require(not out.exists(), "请使用新批次目录，避免覆盖已有原片")
    require(out.parent.is_dir(), "请先创建批次的上级目录")
    selected = []
    for name in names:
        matches = [x for x in rows if name in (x["name"], x["folder"] + x["name"])]
        require(len(matches) == 1, "找不到文件或同名，使用相对路径指定 " + name)
        x = matches[0]
        require(x["status"] == "本地候选", name + " " + x["status"])
        selected.append(x)
    require(
        len({x["name"].casefold() for x in selected}) == len(names),
        "同名文件请分批处理",
    )
    require(
        shutil.disk_usage(out.parent).free
        > 3 * sum(x["size"] for x in selected) + 2**30,
        "可用空间不足",
    )
    out.mkdir(parents=True, mode=0o700)
    originals = out / "originals"
    originals.mkdir()
    entries = []
    for x in selected:
        path = phone_path(x)
        require(str(x["id"]).isdecimal(), "无效媒体编号")
        require(Path(x["name"]).name == x["name"], "无效文件名")
        src = originals / x["name"]
        subprocess.run(["adb", "pull", "-a", path, src], check=True)
        require(
            src.stat().st_size == x["size"]
            and dict(hashes([path]))[path] == digest(src, "sha1"),
            "文件已变化，请重新扫描",
        )
        with src.open("rb") as f:
            head = f.read(262144)
        require(not REFERENCE.search(head), "检测到云端引用，需下载原文件")
        ext = src.suffix.lower()
        require(ext in [".jpg", ".jpeg", ".png", ".mp4"], "未验证的格式")
        is_movie = ext == ".mp4"
        require(
            (is_movie and head[4:8] == b"ftyp")
            or (ext in (".jpg", ".jpeg") and head.startswith(b"\xff\xd8"))
            or (ext == ".png" and head.startswith(b"\x89PNG")),
            "文件头与格式不符",
        )
        pic = src
        mov = None
        metadata = None
        if not is_movie and (x["motion_candidate"] or MOTION.search(head)):
            paired = out / "pairs" / x["id"]
            metadata = convert(src, paired)
            pic = paired / src.name
            mov = pic.with_suffix(".mov")
        entries.append(
            {
                "picture": str(pic),
                "movie": str(mov) if mov else None,
                "date": int(x["taken_ms"]) / 1000,
                "favorite": x["favorite"] == "1",
                "key": digest(src),
                "source": str(src),
                "album": x["folder"],
                "imageHash": digest(pic),
                "movieHash": digest(mov) if mov else None,
                "metadata": metadata,
            }
        )
    write(out / "batch.json", entries)


def submit(out, title, operation):
    path = out / "batch.json"
    entries = read(path)
    for entry in entries:
        for key in ["source", "picture", "movie"]:
            if entry.get(key):
                f = Path(entry[key])
                require(
                    f.is_absolute()
                    and f.resolve().is_relative_to(out.resolve())
                    and f.is_file(),
                    "批次记录包含无效的本地文件路径",
                )
    ledger = BASE / "verified.jsonl"
    previous = {}
    if ledger.exists():
        for line in ledger.read_text().splitlines():
            event = json.loads(line)
            previous[event["key"]] = event["album"]
    require(len({x["key"] for x in entries}) == len(entries), "批次中存在重复原件")
    for x in entries:
        require(
            previous.get(x["key"], title) == title,
            "该原件已在另一批次导入，请跳过或核查",
        )
        require(
            digest(Path(x["source"])) == x["key"]
            and digest(Path(x["picture"])) == x["imageHash"],
            "输入已变化",
        )
        if x["movie"]:
            require(digest(Path(x["movie"])) == x["movieHash"], "配对视频已变化")
    if operation == "add" and any(x["key"] in previous for x in entries):
        require(
            all(x["key"] in previous for x in entries), "包含已导入原件，先拆分新旧批次"
        )
        print("本批次已有导入记录，仅回读核验")
        operation = "verify"
    result = json.loads(launch(operation, str(path), title))
    require({x["key"] for x in entries} == {x["key"] for x in result}, "返回条目不齐")
    with ledger.open("a") as f:
        for row in result:
            if row["key"] not in previous:
                f.write(json.dumps(dict(row, album=title), ensure_ascii=False) + "\n")
    dest = out / ("verified-" + datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".json")
    write(dest, result)
    for row in result:
        print(
            row["name"],
            row["width"],
            row["height"],
            "live",
            row["live"],
            "GPS",
            row["gpsChecked"],
            "time delta",
            row["timeErrorSeconds"],
            "resourceMatch",
            row["resourceMatch"],
        )


def main():
    os.umask(0o077)
    BASE.mkdir(exist_ok=True)
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    actions.add_parser("doctor", help="检查依赖和编译环境，不访问照片图库")
    scan = actions.add_parser("scan", help="只读扫描手机共享媒体")
    scan.add_argument("snapshot", type=Path)
    for action in ["plan", "prepare", "add", "verify"]:
        sub = actions.add_parser(action)
        sub.add_argument("directory", type=Path)
        if action in ("plan", "prepare"):
            sub.add_argument("--snapshot", type=Path, required=True)
            sub.add_argument(
                "--since",
                default=date.min,
                type=date.fromisoformat,
                help="只选此日期及以后拍摄的照片，默认不限日期",
            )
        if action == "plan":
            sub.add_argument(
                "--exclude-verified", action="append", type=Path, default=[]
            )
        if action == "prepare":
            sub.add_argument("names", nargs="*")
            sub.add_argument("--list", type=Path, help="每行一个手机相对路径")
            sub.add_argument(
                "--limit", type=int, default=30, help="单批条目上限，超出时拒绝执行"
            )
        if action in ("add", "verify"):
            sub.add_argument("--album", required=True)
    args = parser.parse_args()
    if args.action == "doctor":
        require(
            sys.platform == "darwin" and sys.version_info >= (3, 11),
            "需要 macOS 和 Python 3.11 或更高版本",
        )
        missing = [
            cmd
            for cmd in ["adb", "swiftc", "ffmpeg", "ffprobe", "codesign", "open"]
            if not shutil.which(cmd)
        ]
        require(not missing, "缺少命令 " + ", ".join(missing))
        from library_app import build_app
        from motion import build

        build("Live")
        build_app()
        print("编译、图标和签名检查通过。使用 adb devices 检查手机。")
    elif args.action == "scan":
        subprocess.run(
            [sys.executable, ROOT / "scan_headers.py", args.snapshot], check=True
        )
    elif args.action == "plan":
        rows = plan(args.snapshot, str(args.since))
        for batch in args.exclude_verified:
            mark_verified(rows, batch)
        report(rows, args.directory.resolve())
    elif args.action == "prepare":
        names = list(args.names)
        if args.list:
            names.extend(x for x in args.list.read_text().splitlines() if x)
        require(
            0 < len(names) <= args.limit, "请明确指定一批原件，数量不得超过 --limit"
        )
        prepare(plan(args.snapshot, str(args.since)), names, args.directory.resolve())
    else:
        with (BASE / "library.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            submit(args.directory.resolve(), args.album, args.action)


if __name__ == "__main__":
    try:
        main()
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as e:
        sys.exit(str(e))
