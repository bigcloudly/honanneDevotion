import argparse
import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import align_timings as timing


class AlignmentTests(unittest.TestCase):
    def test_blank_words_and_missing_edges(self):
        words = [SimpleNamespace(word="  ", start=0, end=4),
                 SimpleNamespace(word="乙", start=2, end=3)]
        verses, coverage = timing.align([("1", "甲"), ("2", "乙"), ("3", "丙")], words, 6)
        self.assertEqual([(v["s"], v["e"]) for v in verses], [(0, 2), (2, 3), (3, 6)])
        self.assertEqual(coverage, 1 / 3)

    def test_no_matches(self):
        words = [SimpleNamespace(word="丁", start=1, end=2)]
        verses, coverage = timing.align([("1", "甲"), ("2", "乙")], words, 6)
        self.assertEqual(coverage, 0)
        self.assertEqual([(v["s"], v["e"]) for v in verses], [(0, 3), (3, 6)])

    def test_reserved_voice_keys(self):
        names = ["con", "PrN", "AUX", "nul"]
        names.extend(f"{prefix}{i}" for prefix in ("Com", "lPt") for i in range(10))
        for name in names:
            with self.subTest(name=name), self.assertRaises(argparse.ArgumentTypeError):
                timing.voice_key(name)
        self.assertEqual(timing.voice_key("COM10"), "COM10")

    def test_invalid_duration_preserves_output(self):
        with tempfile.TemporaryDirectory() as root:
            folder = Path(root) / "voice"
            folder.mkdir()
            (folder / "001.mp3").touch()
            output = Path(root) / "timings" / "voice" / "001.json"
            output.parent.mkdir(parents=True)
            output.write_bytes(b"existing")
            args = argparse.Namespace(month="1", day="1", audio_dir=Path(root),
                                      output_dir=None, voice="voice", device="cpu",
                                      model="test", force=True)
            module = SimpleNamespace(WhisperModel=lambda *args, **kwargs: object())
            with patch.dict(sys.modules, faster_whisper=module), patch.object(timing, "transcribe") as transcribe:
                for duration in (float("nan"), float("inf"), -float("inf"), -1, 0, 0.004):
                    transcribe.return_value = ([], duration)
                    with self.subTest(duration=duration), self.assertRaisesRegex(ValueError, "時長無效"):
                        timing.run(args)
                    self.assertEqual(output.read_bytes(), b"existing")

    def test_normalization(self):
        self.assertEqual(timing.normalize(" 聖經，耶穌！禱告 12。"), "圣经耶稣祷告12")

    def test_title_and_interpolation(self):
        parts = [(None, "詩篇"), ("1", "愛"), ("2", "天地"), ("3", "人"), ("4", "光")]
        words = [SimpleNamespace(word="诗篇，爱", start=0, end=3),
                 SimpleNamespace(word="光", start=9, end=10)]
        verses, coverage = timing.align(parts, words, 10)
        self.assertEqual([(v["s"], v["e"]) for v in verses],
                         [(2, 3), (3, 7), (7, 9), (9, 10)])
        self.assertEqual(coverage, 4 / 7)

    def test_empty_and_overlapping_words(self):
        parts = [("1", "甲"), ("2", "乙"), ("3", "丙")]
        words = [SimpleNamespace(word="甲", start=-1, end=2),
                 SimpleNamespace(word="乙", start=1, end=9)]
        for input_words in ([], words):
            verses, _ = timing.align(parts, input_words, 3)
            self.assertEqual([v["id"] for v in verses], ["1", "2", "3"])
            previous = 0
            for verse in verses:
                self.assertTrue(previous <= verse["s"] <= verse["e"] <= 3)
                previous = verse["e"]
        self.assertEqual(timing.align(parts, [], 3)[0][1]["s"], 1)

    def test_plan_and_filters(self):
        parts = list(timing.passages(timing.read_plan(), 1))
        self.assertEqual(parts[0], (None, "詩篇，第 1 篇。"))
        self.assertEqual(parts[1][0], "27:1:1")
        self.assertEqual(timing.selected_days("2", "30-33"), [32, 33])
        with self.assertRaises(argparse.ArgumentTypeError):
            timing.voice_key("../audio")

    def test_json_and_resume(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "voice").mkdir()
            (root / "voice/001.mp3").touch()
            args = SimpleNamespace(audio_dir=root, output_dir=None, voice="all",
                                   month="1", day="1", force=False, device="auto", model="small")
            path = root / "timings/voice/001.json"
            parts = list(timing.passages(timing.read_plan(), 1))
            ids = [key for key, _ in parts if key]
            verses, _ = timing.align(parts, [], 12.3456)
            timing.save(path, 1, "voice", 12.3456, verses)
            data = json.loads(path.read_text("utf8"))
            self.assertEqual(data, dict(day=1, voice="voice", duration=12.35, verses=verses))
            with patch.dict("sys.modules", faster_whisper=None):
                timing.run(args)
                args.force = True
                with self.assertRaises(ImportError):
                    timing.run(args)
            self.assertEqual(list(path.parent.iterdir()), [path])
            data["verses"].pop()
            path.write_text(json.dumps(data), "utf8")
            self.assertFalse(timing.valid_output(path, 1, "voice", ids))
            path.write_text("{", "utf8")
            self.assertFalse(timing.valid_output(path, 1, "voice", ids))
