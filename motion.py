"""Split a Xiaomi JPEG Motion Photo without encoding its picture or audio/video tracks."""

import hashlib
import json
import re
import struct
import subprocess
import uuid
from pathlib import Path

from scan_headers import REFERENCE

ROOT = Path(__file__).resolve().parent
LIVE = ROOT / ".build/live"


def require(condition, why):
    if not condition:
        raise ValueError(why)


def build(name):
    out = ROOT / ".build" / name.lower()
    src = ROOT / (name + ".swift")
    out.parent.mkdir(exist_ok=True)
    cmd = ["swiftc", "-suppress-warnings", str(src), "-o", str(out)]
    deps = [src]
    if name == "Library":
        info = ROOT / "Info.plist"
        deps.append(info)
        for flag in ["-sectcreate", "__TEXT", "__info_plist", str(info)]:
            cmd.extend(["-Xlinker", flag])
    if not out.exists() or max(d.stat().st_mtime for d in deps) > out.stat().st_mtime:
        subprocess.run(cmd, check=True)
    return out


def split(b):
    require(b.startswith(b"\xff\xd8"), "当前只支持 JPEG 动态照片")
    head = b[:262144]
    require(not REFERENCE.search(head), "疑似预览图，等待原件")
    stamp = re.search(
        rb'(?:MotionPhoto|MicroVideo)PresentationTimestampUs="([0-9]+)"', head
    )
    require(stamp, "找不到封面时间，需单独核查")
    sizes = re.findall(rb'(?:Item:Length|MicroVideoOffset)="([0-9]+)"', head)
    starts = [
        len(b) - int(s)
        for s in sizes
        if 0 < int(s) < len(b)
        and b[len(b) - int(s) + 4 : len(b) - int(s) + 8] == b"ftyp"
    ]
    require(len(set(starts)) == 1, "找不到与 XMP 长度一致的 MP4")
    i = starts[0]
    require(b[i - 2 : i] == b"\xff\xd9", "视频前未发现 JPEG 结束标记")
    return b[:i], b[i:], int(stamp[1]) / 1e6


def pair_jpeg(jpeg, uid):
    # Keep segment lengths and all image/MPF offsets unchanged. The full original is archived separately.
    data = bytearray(jpeg)
    base = jpeg.index(b"Exif\0\0") + 6
    require(jpeg[base - 10 : base - 8] == b"\xff\xe1", "未识别的 EXIF 段")
    end = base - 8 + int.from_bytes(jpeg[base - 8 : base - 6], "big")
    order = {b"II": "little", b"MM": "big"}[jpeg[base : base + 2]]

    def number(pos, n=4):
        require(base <= pos <= end - n, "EXIF 越界")
        return int.from_bytes(jpeg[pos : pos + n], order)

    def entry(start, tag):
        for pos in range(start + 2, start + 2 + number(start, 2) * 12, 12):
            if number(pos, 2) == tag:
                return pos
        raise ValueError("缺少可安全复用的 MakerNote 区域")

    exif = entry(base + number(base + 4), 0x8769)
    maker = entry(base + number(exif + 8), 0x927C)
    offset = base + number(maker + 8)
    size = number(maker + 4)
    note = (
        b"Apple iOS\0\0\1MM"
        + struct.pack(">HHHIII", 1, 17, 2, 37, 32, 0)
        + uid.encode("ascii")
        + b"\0"
    )
    require(
        number(maker + 2, 2) == 7 and len(note) <= size and base < offset <= end - size,
        "MakerNote 空间不足",
    )
    data[offset : offset + size] = note.ljust(size, b"\0")

    # Remove Android playback instructions from the Apple still, preserving the gain map.
    def blank(match):
        return b" " * len(match[0])

    marker = jpeg.index(b"http://ns.adobe.com/xap/1.0/\0")
    require(jpeg[marker - 4 : marker - 2] == b"\xff\xe1", "XMP 位置不明确")
    limit = marker - 2 + int.from_bytes(jpeg[marker - 2 : marker], "big")
    require(limit <= len(data), "XMP 长度异常")
    head = bytes(data[marker:limit])
    head = re.sub(
        rb'(?:GCamera|Camera):(?:MotionPhoto|MicroVideo)\w*="[^"]*"', blank, head
    )
    head = re.sub(
        rb'<rdf:li[^>]*>\s*<Container:Item[^>]*Item:Mime="video/mp4"[^>]*/>\s*</rdf:li>',
        blank,
        head,
    )
    data[marker:limit] = head
    return bytes(data)


def streams(path, ignore_edits=False):
    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-show_entries",
        "stream=index,codec_type,codec_name,width,height,nb_frames",
        "-of",
        "json",
        path,
    ]
    result = []
    for track in json.loads(subprocess.check_output(cmd))["streams"]:
        if track["codec_type"] not in ("video", "audio"):
            continue
        idx = track.pop("index")
        digest = (
            subprocess.check_output(
                [
                    "ffmpeg",
                    "-v",
                    "error",
                    *(["-ignore_editlist", "1"] if ignore_edits else []),
                    "-i",
                    path,
                    "-map",
                    f"0:{idx}",
                    "-c",
                    "copy",
                    "-f",
                    "hash",
                    "-hash",
                    "sha256",
                    "-",
                ]
            )
            .strip()
            .decode()
        )
        result.append(dict(track, payload=digest))
    return result


def convert(source, directory):
    live = build("Live")
    directory.mkdir(parents=True, exist_ok=True)
    original = source.read_bytes()
    jpg, mp4, ts = split(original)
    uid = str(
        uuid.uuid5(uuid.NAMESPACE_URL, hashlib.sha256(original).hexdigest())
    ).upper()
    picture = directory / source.name
    movie = picture.with_suffix(".mov")
    raw = picture.with_suffix(".mp4")
    require(source.resolve() != picture.resolve(), "不能覆盖原件")
    require(not picture.exists() and not raw.exists(), "已有输出文件")
    picture.write_bytes(pair_jpeg(jpg, uid))
    raw.write_bytes(mp4)
    require(not movie.exists(), "已有输出文件")
    subprocess.run([live, "remux", raw, movie, uid, str(ts)], check=True)
    fix_audio_timeline(raw, movie)
    tracks = streams(raw)
    require(tracks and tracks == streams(movie), "音视频流校验不一致")
    subprocess.run([live, "validate", source, picture, movie, uid], check=True)
    raw.unlink()
    return {"id": uid, "cover_seconds": ts, "tracks": tracks}


def boxes(data, start, end):
    while start + 8 <= end:
        n, kind = struct.unpack_from(">I4s", data, start)
        require(n >= 8 and start + n <= end, "不支持的 MOV 数据布局")
        yield kind, start, start + n
        start += n


def fix_audio_timeline(raw, movie):
    """Restore a shortened single AAC edit only when every stored packet matches the source."""
    original = streams(raw)
    if original == streams(movie):
        return
    require(original == streams(movie, ignore_edits=True), "视频或音频数据与原件不符")
    buf = bytearray(movie.read_bytes())
    u32 = lambda at: struct.unpack_from(">I", buf, at)[0]

    def child(box, key):
        return next(b for b in boxes(buf, box[1] + 8, box[2]) if b[0] == key)

    moov = next(b for b in boxes(buf, 0, len(buf)) if b[0] == b"moov")
    mv = child(moov, b"mvhd")[1]
    require(buf[mv + 8] == 0, "暂不支持长时 MOV")
    for track in boxes(buf, moov[1] + 8, moov[2]):
        if track[0] != b"trak":
            continue
        media = child(track, b"mdia")
        handler = child(media, b"hdlr")[1]
        if buf[handler + 16 : handler + 20] != b"soun":
            continue
        header = child(track, b"tkhd")[1]
        md = child(media, b"mdhd")[1]
        edit = child(child(track, b"edts"), b"elst")[1]
        require(
            buf[md + 8] == buf[header + 8] == buf[edit + 8] == 0
            and u32(edit + 12) == 1
            and u32(edit + 20) == 0
            and u32(edit + 24) == 65536,
            "音频编辑时间线需人工核查",
        )
        scale = u32(mv + 20)
        ticks = round(u32(md + 24) * scale / u32(md + 20))
        require(
            0 < ticks - u32(edit + 16) < scale * 0.060 and ticks <= u32(mv + 24) + 1,
            "时间差不符合 AAC 尾帧修正条件",
        )
        for pos in [header + 28, edit + 16]:
            struct.pack_into(">I", buf, pos, ticks)
    movie.write_bytes(buf)
