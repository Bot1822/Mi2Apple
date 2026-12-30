import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from datetime import date
from pathlib import Path
from unittest.mock import patch

from mi2apple import prepare
from originals import audit, local_rows, next_actions, phone_rows

ROOT = Path(__file__).resolve().parent
DATA = b"\xff\xd8sample\xff\xd9"
REF = hashlib.sha1(DATA).hexdigest()


def row(name="demo.jpg", **extra):
    return {
        "folder": "Demo/",
        "name": name,
        "size": len(DATA),
        "volume": "external_primary",
        "source": "phone",
        "kind": "image",
        "id": "1",
        "modified_s": "0",
        "taken_ms": "1000",
        **extra,
    }


class EvidenceTests(unittest.TestCase):
    def test_wait_for_downloads(self):
        history = [row(referenced_sha1=REF)]
        sample = [row("moved.jpg")]
        for extra, expected in [
            (history, ["download_originals_on_device", "rescan_after_download"]),
            ([], ["prepare_selected_verified_files"]),
        ]:
            summary = audit(sample + extra, history, {"Demo/moved.jpg": REF})
            summary.update(source="phone", scope="matching_stems")
            self.assertEqual(next_actions(summary), expected)

    def test_missing_original_in_old_snapshot(self):
        result = audit([], [row(referenced_sha1=REF)], {})
        result.update(source="phone", scope="matching_stems")
        self.assertEqual(next_actions(result), ["retry_with_all_files"])
        result.update(scope="all_files")
        self.assertEqual(next_actions(result), ["review_unresolved_references"])

    def test_duplicate_and_rename(self):
        history = [row(referenced_sha1=REF), row("other.jpg", referenced_sha1=REF)]
        rows = [row("moved.jpg"), row("other.jpg", referenced_sha1=REF), row("x.jpg")]
        result = audit(rows, history, {"Demo/moved.jpg": REF})
        self.assertEqual(
            result["references"], {"unique": 1, "matched": 1, "unresolved": 0}
        )
        self.assertEqual(
            [x["original_status"] for x in rows], ["verified", "preview", "unverified"]
        )

    def test_mismatch_and_unstable(self):
        rows = [row(), row("a.jpg"), row("b.jpg", read_error=True)]
        result = audit(
            rows,
            [row(referenced_sha1=REF)],
            {"Demo/demo.jpg": "a" * 40, "Demo/a.jpg": REF},
            {"Demo/a.jpg"},
        )
        self.assertEqual(result["counts"]["mismatch"], 1)
        self.assertEqual(result["counts"]["review"], 2)
        self.assertEqual(result["references"]["matched"], 0)

    def test_same_stem_mp4(self):
        with (
            patch(
                "originals.phone_index", return_value=[row("demo.mp4", kind="video")]
            ),
            patch("originals.hashes", return_value=[("/sdcard/Demo/demo.mp4", REF)]),
        ):
            refs = [row(referenced_sha1=REF, referenced_ext="mp4")]
            current, digests, changed = phone_rows(date.min, refs, False)
            self.assertEqual(
                audit(current, refs, digests, changed)["counts"]["verified"], 1
            )

    def test_no_baseline(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)
            (p / "example.jpg").write_bytes(DATA)
            (p / "preview.jpg").write_bytes(b'\xff\xd8{"sha1":"' + b"aa" * 20 + b'"}')
            (p / "link.jpg").symlink_to(p / "example.jpg")
            rows, hashes, errors = local_rows(p)
            counts = audit(rows, [], hashes, errors)["counts"]
            self.assertEqual(
                counts,
                {
                    "verified": 0,
                    "preview": 1,
                    "unverified": 1,
                    "mismatch": 0,
                    "review": 0,
                },
            )

    def test_verified_only_blocks_unknown_before_adb(self):
        with (
            tempfile.TemporaryDirectory() as d,
            patch("mi2apple.subprocess.run") as cmd,
        ):
            with self.assertRaises(ValueError):
                prepare([row(status="本地候选")], ["demo.jpg"], Path(d) / "out", True)
            cmd.assert_not_called()

    def test_rechecks_bytes_after_pull(self):
        def fake_pull(command, **kwargs):
            Path(command[-1]).write_bytes(DATA)

        rows = [
            row(status="本地候选", original_status="verified", matched_sha1="a" * 40)
        ]
        with (
            tempfile.TemporaryDirectory() as d,
            patch("mi2apple.subprocess.run", side_effect=fake_pull),
            patch("mi2apple.hashes", return_value=[("/sdcard/Demo/demo.jpg", REF)]),
        ):
            path = Path(d) / "out"
            with self.assertRaisesRegex(ValueError, "原件与历史引用"):
                prepare(rows, ["demo.jpg"], path, True)
            self.assertFalse((path / "batch.json").exists())


class AgentTests(unittest.TestCase):
    def call_cli(self, *args, code=0):
        p = subprocess.run(
            [sys.executable, "-B", ROOT / "mi2apple.py", *args],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(p.returncode, code, p.stdout)
        self.assertFalse(p.stderr)
        self.assertNotIn("sensitive-example", p.stdout)
        result = json.loads(p.stdout)
        self.assertEqual(result["schema_version"], 1)
        self.assertEqual(result["ok"], not code)
        return result

    def test_contract_and_redaction(self):
        result = self.call_cli("--json", "describe")["result"]
        self.assertEqual(result["commands"]["add"]["effect"], "write_photos")
        self.call_cli("unknown-sensitive-example", "--json", code=2)
        self.call_cli(
            "plan", "dummy", "--snapshot", "missing-sensitive-example", "--json", code=1
        )

    def test_folder_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            folder = root / "sensitive-example"
            folder.mkdir()
            (folder / "renamed.jpg").write_bytes(DATA)
            baseline = root / "before.json"
            baseline.write_text(json.dumps([row(referenced_sha1=REF)]))
            args = (
                "originals",
                root / "report",
                "--folder",
                folder,
                "--baseline",
                baseline,
                "--json",
            )
            result = self.call_cli(*args)
            self.assertEqual(result["result"]["counts"]["verified"], 1)
            self.assertEqual(
                (root / "report/verified.txt").read_text(), "renamed.jpg\n"
            )
            self.assertEqual(self.call_cli(*args, code=1)["error"], "output_exists")
