import tempfile
import unittest
from pathlib import Path

from inventory import local_index, parse_index, summarize


class InventoryTests(unittest.TestCase):
    def test_media_index(self):
        line = (
            "Row: 0 _id=198, _size=900000, datetaken=NULL, date_modified=1000000000, "
            "is_favorite=1, volume_name=external_primary, relative_path=DCIM/Camera/, "
            "_display_name=测试, 1.JPG"
        )
        rows = list(parse_index(line, "image"))
        self.assertEqual(rows[0]["name"], "测试, 1.JPG")
        self.assertEqual(rows[0]["size"], 900000)
        self.assertEqual(rows[0]["favorite"], "1")
        self.assertEqual(list(parse_index("No result found.", "video")), [])
        with self.assertRaises(ValueError):
            list(parse_index(line + "\ninvalid", "image"))

    def test_local_variants(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            mock = b'<x GCamera:MotionPhoto="1">'
            (root / "a.jpg").write_bytes(mock)
            (root / "b.jpg").write_bytes(mock)
            (root / "cloud").mkdir()
            (root / "cloud/a.JPG").write_bytes(b"other")
            rows = list(local_index(root))
            result = summarize(rows)
            self.assertEqual(result["local_files"], 3)
            self.assertEqual(result["local_distinct_hashes"], 2)
            self.assertEqual(result["local_motion_candidates"], 2)
            self.assertEqual(result["names_with_size_variants"], 1)
            self.assertEqual(sum(1 for x in rows if x["check_size"]), 2)
            self.assertEqual((root / "a.jpg").read_bytes(), mock)


class HeaderTests(unittest.TestCase):
    def test_cloud_preview(self):
        from scan_headers import classify

        row = {"name": "VID_1.jpg"}
        classify(row, b'\xff\xd8{"sha1":"' + b"ab" * 20 + b'","ext":"mp4"}')
        self.assertEqual(row["referenced_ext"], "mp4")
        self.assertFalse(row["motion_name"])

    def test_camera(self):
        from scan_headers import classify

        row = {"name": "MVIMG_1.jpg"}
        classify(
            row,
            b'\xff\xd8Exif\x00\x00II*\x00\x08\x00\x00\x00\x01\x00\x10\x01\x02\x00\x05\x00\x00\x00\x16\x00\x00\x00DEMO\x00 GCamera:MotionPhoto="1"',
        )
        self.assertEqual(row["model"], "DEMO")
        self.assertTrue(row["motion_name"] and row["motion_hint"])

    def test_reference_without_extension(self):
        from scan_headers import classify

        row = {"name": "MVIMG_2.jpg"}
        classify(row, b'\xff\xd8ASCII\0\0\0{"sha1":"' + b"cd" * 20 + b'"}')
        self.assertEqual(row["referenced_sha1"], "cd" * 20)
        self.assertIsNone(row["referenced_ext"])


class MigrationTests(unittest.TestCase):
    def test_screening(self):
        from mi2apple import classify

        x = {"size": 1200, "local_date": "2001-01-01"}
        self.assertEqual(classify(x, "2001-01-01"), "本地候选")
        x.update(motion_name=True)
        self.assertEqual(classify(x, "2001-01-01"), "动态待核查")
        x.update(referenced_sha1="ff" * 20)
        self.assertEqual(classify(x, "2001-01-01"), "等待云原件")
        self.assertEqual(classify(x, "2001-01-02"), "早期暂跳过")

    def test_motion_length_and_poster(self):
        from motion import split

        movie = b"\x00\x00\x00\x10ftypisom1234"
        picture = b'\xff\xd8MotionPhotoPresentationTimestampUs="301234" Item:Length="16"\xff\xd9'
        self.assertEqual(split(picture + movie), (picture, movie, 0.301234))
        with self.assertRaises(ValueError):
            split(picture + movie[:-1])
        with self.assertRaises(ValueError):
            split(picture[:-2] + b'{"sha1":"' + b"01" * 20 + b'"}\xff\xd9' + movie)

    def test_replay_never_adds_again(self):
        import json
        from unittest.mock import patch

        import mi2apple

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            image = root / "abc.jpg"
            image.write_bytes(b"example")
            key = mi2apple.digest(image)
            (root / "batch.json").write_text(
                json.dumps(
                    [
                        {
                            "key": key,
                            "picture": str(image),
                            "source": str(image),
                            "imageHash": key,
                            "movie": None,
                        }
                    ]
                )
            )
            (root / "verified.jsonl").write_text(
                json.dumps({"key": key, "album": "test"}) + "\n"
            )
            with (
                patch.object(mi2apple, "BASE", root),
                patch.object(
                    mi2apple, "launch", side_effect=RuntimeError("stop")
                ) as mock,
            ):
                with self.assertRaises(RuntimeError):
                    mi2apple.submit(root, "test", "add")
                self.assertEqual(mock.call_args.args[0], "verify")
                with self.assertRaises(ValueError):
                    mi2apple.submit(root, "other", "add")


class ReleaseTests(unittest.TestCase):
    def test_batch_cannot_reference_external_files(self):
        import json
        from unittest.mock import patch

        import mi2apple

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            batch = root / "batch"
            batch.mkdir()
            photo = root / "outside.jpg"
            photo.write_bytes(b"fixture")
            (batch / "batch.json").write_text(json.dumps([{"picture": str(photo)}]))
            with patch.object(mi2apple, "launch") as launch:
                with self.assertRaises(ValueError):
                    mi2apple.submit(batch, "Demo", "add")
                launch.assert_not_called()

    def test_no_default_date_cutoff(self):
        import json
        import sys
        from unittest.mock import patch

        import mi2apple

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            snap = root / "snapshot.json"
            snap.write_text(
                json.dumps(
                    [
                        {
                            "taken_ms": "1000000000000",
                            "size": 50,
                            "folder": "Demo/",
                            "name": "sample.jpg",
                        }
                    ]
                )
            )
            out = root / "plan"
            with (
                patch.object(mi2apple, "BASE", root),
                patch.object(
                    sys, "argv", ["mi2apple", "plan", str(out), "--snapshot", str(snap)]
                ),
            ):
                mi2apple.main()
            self.assertEqual((out / "本地候选.txt").read_text(), "Demo/sample.jpg\n")

    def test_icon_resource(self):
        import plistlib

        root = Path(__file__).resolve().parent
        info = plistlib.loads((root / "Info.plist").read_bytes())
        icon = (root / "assets" / info["CFBundleIconFile"]).read_bytes()
        self.assertEqual(icon[:4], b"icns")
        self.assertEqual(int.from_bytes(icon[4:8], "big"), len(icon))
