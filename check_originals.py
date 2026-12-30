"""Read-only ADB verification of selected Xiaomi cloud references against local phone files."""

import argparse
import json
import re
import shlex
import subprocess
from collections import defaultdict
from pathlib import Path

from inventory import phone_index


def phone_path(row):
    p = Path(row["folder"]) / row["name"]
    if (
        row["volume"] != "external_primary"
        or p.is_absolute()
        or ".." in p.parts
        or "\n" in str(p)
    ):
        raise ValueError("不支持的存储路径")
    return "/sdcard/" + str(p)


def hashes(paths):
    for i in range(0, len(paths), 48):
        batch = paths[i : i + 48]
        cmd = "sha1sum " + " ".join(map(shlex.quote, batch))
        r = subprocess.run(
            ["adb", "shell", "-T", cmd],
            check=False,
            capture_output=True,
            text=True,
            timeout=300,
        )
        if r.returncode:
            raise RuntimeError("读取失败，请检查手机连接或文件是否正在变化")
        for line in r.stdout.splitlines():
            hit = re.fullmatch(r"([0-9a-fA-F]{40})\s+(/sdcard/.*)", line)
            if not hit or hit[2] not in batch:
                raise ValueError("无法识别手机校验结果")
            yield hit[2], hit[1].lower()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("plan", type=Path, help="plan 命令生成的 plan.json")
    parser.add_argument(
        "--date", help="仅核对指定月份或日期，格式 YYYY-MM 或 YYYY-MM-DD"
    )
    parser.add_argument(
        "--all-files",
        action="store_true",
        help="核对全部本地索引文件，可识别改名的原件",
    )
    args = parser.parse_args()
    targets = [
        x
        for x in json.loads(args.plan.read_text())
        if x.get("referenced_sha1") and x.get("status") == "等待云原件"
    ]
    selected = [
        x for x in targets if not args.date or x["local_date"].startswith(args.date)
    ]
    if not selected:
        parser.error("该日期没有原件引用")
    stems = {Path(x["name"]).stem.casefold() for x in selected}
    paths = [
        phone_path(x)
        for x in phone_index()
        if x["volume"] == "external_primary"
        and (args.all_files or Path(x["name"]).stem.casefold() in stems)
    ]
    known = defaultdict(list)
    for path, digest in hashes(paths):
        known[digest].append(path)
    matches = [x for x in selected if x["referenced_sha1"] in known]
    print(
        f"清单 {len(selected)} 项，检验 {len(paths)} 个本地文件，原件引用匹配 {len(matches)} 项，待核对 {len(selected) - len(matches)} 项"
    )
    if len(selected) <= 10:
        for x in selected:
            print(x["name"], "已匹配" if x in matches else "未匹配")


if __name__ == "__main__":
    main()
