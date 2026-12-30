"""Compare present bytes with Xiaomi Gallery's recorded original-file references."""

import hashlib
import json
import re
import stat
from collections import Counter, defaultdict
from datetime import date, datetime
from pathlib import Path

from check_originals import hashes, phone_path
from inventory import phone_index
from scan_headers import classify, inspect_headers

STATES = ("verified", "preview", "unverified", "mismatch", "review")
REF = re.compile(r"[a-f0-9]{40}")


def relative(row):
    return str(Path(row["folder"]) / row["name"])


def in_scope(row, since):
    if since == date.min:
        return True
    value = row.get("taken_ms")
    return (
        value not in (None, "NULL", "0")
        and datetime.fromtimestamp(int(value) / 1000).date() >= since
    )


def reference_index(rows):
    refs = defaultdict(set)
    for row in rows:
        ref = row.get("referenced_sha1")
        if ref and not row.get("read_error") and not row.get("unexpected_header"):
            if not REF.fullmatch(ref):
                raise ValueError("快照含无效的原件指纹")
            refs[ref].add(relative(row))
    return refs


def audit(rows, history, digests, unstable=()):
    """Reference availability and current-file status are different denominators."""
    refs = reference_index(history + rows)
    by_name = defaultdict(set)
    for ref, paths in refs.items():
        for p in paths:
            by_name[p].add(ref)
    matches = set()
    counts = Counter()
    for row in rows:
        path = relative(row)
        sha = digests.get(path)
        if (
            path in unstable
            or row.get("read_error")
            or row.get("unexpected_header")
            or not row.get("size")
            or row.get("volume") != "external_primary"
        ):
            state = "review"
        elif row.get("referenced_sha1"):
            state = "preview"
        elif sha and sha in refs:
            state = "verified"
            matches.add(sha)
            row["matched_sha1"] = sha
        elif sha and by_name.get(path):
            state = "mismatch"
        else:
            state = "unverified"
        row["original_status"] = state
        counts[state] += 1
    return {
        "files": len(rows),
        "counts": {state: counts[state] for state in STATES},
        "hashed": len(digests),
        "changed_during_scan": len(unstable),
        "references": {
            "unique": len(refs),
            "matched": len(matches),
            "unresolved": len(refs) - len(matches),
        },
    }


def signature(row):
    return row["id"], row["size"], row["modified_s"]


def phone_rows(since, history, all_files):
    rows = [x for x in phone_index() if in_scope(x, since)]
    inspect_headers(rows)
    refs = reference_index(history + rows)
    stems = {Path(p).stem.casefold() for paths in refs.values() for p in paths}
    candidates = [
        r
        for r in rows
        if r["volume"] == "external_primary"
        and not r.get("referenced_sha1")
        and (all_files or Path(r["name"]).stem.casefold() in stems)
    ]
    paths = {phone_path(x): relative(x) for x in candidates}
    digests = {paths[path]: sha for path, sha in hashes(list(paths))}
    if len(digests) != len(paths):
        raise ValueError("校验结果不完整")
    latest = {
        phone_path(x): signature(x)
        for x in phone_index()
        if x["volume"] == "external_primary"
    }
    changed = {
        relative(x)
        for x in rows
        if x["volume"] == "external_primary"
        and latest.get(phone_path(x)) != signature(x)
    }
    for x in rows:
        if relative(x) in changed:
            x["read_error"] = True
    return rows, digests, changed


def local_rows(folder):
    if not folder.is_dir() or folder.is_symlink():
        raise ValueError("请指定独立的本地原片目录")
    rows, digests, changed = [], {}, set()
    for file in sorted(folder.rglob("*")):
        if (
            file.is_symlink()
            or not file.is_file()
            or file.name.startswith(".")
            or file.suffix.lower()
            not in {
                ".jpg",
                ".jpeg",
                ".heic",
                ".heif",
                ".png",
                ".mp4",
                ".mov",
                ".avif",
                ".dng",
                ".webp",
            }
        ):
            continue
        path = file.relative_to(folder)
        before = file.stat()
        if not stat.S_ISREG(before.st_mode):
            continue
        row = {
            "source": "folder",
            "volume": "external_primary",
            "folder": str(path.parent),
            "name": file.name,
            "size": before.st_size,
        }
        rows.append(row)
        with file.open("rb") as src:
            head = src.read(262144)
            if head.startswith(b"\xff\xd8") or file.suffix.lower() in (".jpg", ".jpeg"):
                classify(row, head)
            src.seek(0)
            digests[str(path)] = hashlib.file_digest(src, "sha1").hexdigest()
        after = file.stat()
        if (before.st_ino, before.st_size, before.st_mtime_ns) != (
            after.st_ino,
            after.st_size,
            after.st_mtime_ns,
        ):
            changed.add(str(path))
    return rows, digests, changed


def next_actions(summary):
    counts = summary["counts"]
    actions = []
    if counts["preview"]:
        actions.append("download_originals_on_device")
    if counts["preview"] or summary["changed_during_scan"]:
        actions.append("rescan_after_download")
    elif summary["references"]["unresolved"]:
        actions.append(
            "retry_with_all_files"
            if summary["scope"] == "matching_stems"
            else "review_unresolved_references"
        )
    if counts["mismatch"] or counts["review"]:
        actions.append("review_exceptions")
    if counts["unverified"]:
        actions.append("check_prior_snapshots")
    if not actions and counts["verified"] and summary["source"] == "phone":
        actions.append("prepare_selected_verified_files")
    return actions


def run(args):
    history = []
    for snapshot in args.baseline:
        data = json.loads(snapshot.read_text())
        if not isinstance(data, list) or not all(
            isinstance(x, dict) and "name" in x and "folder" in x for x in data
        ):
            raise ValueError("需要 scan 快照或 plan.json")
        history.extend(x for x in data if in_scope(x, args.since))
    if args.folder:
        if args.since != date.min or args.all_files:
            raise ValueError("本地目录已全量比对，请勿附加日期或 --all-files")
        if args.directory.resolve().is_relative_to(args.folder.resolve()):
            raise ValueError("输出目录必须在原片目录外")
    if args.directory.exists():
        raise FileExistsError("输出目录已存在")
    if args.folder:
        rows, digests, changed = local_rows(args.folder)
    else:
        rows, digests, changed = phone_rows(args.since, history, args.all_files)
    summary = audit(rows, history, digests, changed)
    summary["source"] = "folder" if args.folder else "phone"
    summary["scope"] = (
        "all_files" if args.folder or args.all_files else "matching_stems"
    )
    summary["next_actions"] = next_actions(summary)
    args.directory.mkdir(mode=0o700, parents=True, exist_ok=False)
    for name, data in [("snapshot", rows), ("summary", summary)]:
        with (args.directory / (name + ".json")).open("x") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
    for state in STATES:
        paths = [relative(x) for x in rows if x["original_status"] == state]
        if any("\n" in path or "\r" in path for path in paths):
            raise ValueError("文件名含换行符，不能导出路径列表")
        (args.directory / (state + ".txt")).write_text("".join(x + "\n" for x in paths))
    return summary
