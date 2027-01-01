import base64
import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch
from urllib.error import HTTPError
from xml.etree import ElementTree

import generate_tts as tts


class GeneratorTests(unittest.TestCase):
    @patch.dict("os.environ", GOOGLE_TTS_API_KEY="secret")
    @patch("generate_tts.urlopen")
    def test_google_list(self, send):
        standard = dict(name="Standard", languageCodes=["cmn-TW"], ssmlGender="MALE")
        chirp = dict(standard, name="cmn-TW-Chirp3-HD-Aoede", ssmlGender="FEMALE")
        for voices, expected in [([standard, chirp], chirp), ([standard], standard)]:
            send.return_value = io.BytesIO(json.dumps({"voices": voices}).encode())
            output = io.StringIO()
            with patch("sys.argv", ["tts", "--provider", "google", "--list-voices"]), redirect_stdout(output):
                tts.main()
            request = send.call_args.args[0]
            self.assertEqual(request.get_method(), "GET")
            self.assertEqual(request.full_url, tts.GOOGLE_URL + "/voices?languageCode=cmn-TW")
            self.assertEqual(request.get_header("X-goog-api-key"), "secret")
            self.assertEqual(output.getvalue().splitlines()[1:], [
                f"{expected['name']}\tcmn-TW\t{expected['ssmlGender']}"])

    @patch.dict("os.environ", GOOGLE_TTS_API_KEY="secret")
    @patch("generate_tts.time.sleep")
    @patch("generate_tts.urlopen")
    @patch("generate_tts.readings", return_value=[["經文", "第二段"]])
    def test_google_generate(self, readings, send, sleep):
        tag = b"ID3" + bytes(7)
        def response(audio):
            encoded = base64.b64encode(audio).decode()
            return io.BytesIO(json.dumps({"audioContent": encoded}).encode())

        error = HTTPError("", 429, "", {}, io.BytesIO())
        self.addCleanup(error.close)
        send.side_effect = [error, response(tag + b"a"), response(tag + b"b")]
        name = "cmn-TW-Chirp3-HD-Aoede"
        with tempfile.TemporaryDirectory() as root:
            argv = ["tts", "--provider", "google", "--day", "1", "--output-dir", root, "--voice-name", name]
            with patch("sys.argv", argv):
                tts.main()
                tts.main()
            self.assertEqual(send.call_count, 3)
            sleep.assert_any_call(1)
            request = send.call_args.args[0]
            self.assertEqual(request.full_url, tts.GOOGLE_URL + "/text:synthesize")
            self.assertEqual(request.get_method(), "POST")
            self.assertEqual(request.get_header("X-goog-api-key"), "secret")
            self.assertEqual(json.loads(request.data), {
                "input": {"text": "第二段"}, "voice": {"languageCode": "cmn-TW", "name": name},
                "audioConfig": {"audioEncoding": "MP3"}})
            folder = name.lower()
            self.assertEqual((Path(root) / folder / "001.mp3").read_bytes(), tag + b"ab")
            index = json.loads((Path(root) / "manifest.json").read_text("utf8"))
            self.assertEqual(index["voices"][folder]["days"], [1])

    @patch("generate_tts.urlopen")
    def test_google_limit(self, send):
        with self.assertRaises(ValueError):
            tts.synthesize_google("Aoede", "字" * 1601, "key", 0)
        send.assert_not_called()

    def test_plan(self):
        days = tts.readings()
        self.assertEqual(len(days), 365)
        self.assertTrue(all(parts and all(0 < len(p) <= 1200 for p in parts)
                            for parts in days))
        self.assertEqual([p.split("。")[0] for p in days[0]],
                         [f"詩篇，第 {i} 篇" for i in range(1, 4)])

    @patch("generate_tts.time.sleep")
    @patch("generate_tts.urlopen")
    def test_request(self, send, sleep):
        send.side_effect = [HTTPError("", code, "", {}, None) for code in (429, 503)]
        send.side_effect = [*send.side_effect, io.BytesIO(b"mp3")]
        self.assertEqual(tts.synthesize("yunjhe", "<&>", "key", "eastus", 0.3), b"mp3")
        request = send.call_args.args[0]
        voice = ElementTree.fromstring(request.data)[0]
        self.assertEqual(voice.attrib["name"], "zh-TW-YunJheNeural")
        self.assertEqual(voice[0].tag.split("}")[-1], "prosody")
        self.assertEqual(voice[0].attrib["rate"], "-10%")
        self.assertEqual(voice[0].text, "<&>")
        self.assertEqual(request.get_header("X-microsoft-outputformat"), tts.FORMAT)
        self.assertEqual([c.args[0] for c in sleep.call_args_list], [0.3, 1, 0.3, 2, 0.3])

    def test_rate_validation(self):
        for rate in ("-50%", "+100%", "0.5%"):
            self.assertEqual(tts.validate_rate(rate), rate)
        for rate in ("-50.01%", "100.01%", "10", "1e2%", "NaN%", '0%" /><voice>', "0%\n"):
            with self.subTest(rate=rate), self.assertRaises(ValueError):
                tts.validate_rate(rate)

    @patch("generate_tts.urlopen", return_value=io.BytesIO(b"mp3"))
    @patch("generate_tts.readings", return_value=[["詩篇"]] * 365)
    def test_cli_rate(self, readings, send):
        with tempfile.TemporaryDirectory() as root:
            argv = ["tts", "--day", "1", "--voice", "yunjhe", "--delay", "0",
                    "--output-dir", root, "--rate", "-15%"]
            with patch("sys.argv", argv), patch.dict("os.environ", AZURE_SPEECH_KEY="key",
                                                     AZURE_SPEECH_REGION="eastus"):
                tts.main()
            prosody = ElementTree.fromstring(send.call_args.args[0].data)[0][0]
            self.assertEqual(prosody.attrib["rate"], "-15%")
            self.assertEqual(json.loads((Path(root) / "manifest.json").read_bytes())["rate"], "-15%")

    @patch("generate_tts.urlopen")
    def test_list_voices(self, send):
        voices = [
            dict(ShortName="Taiwan", Locale="zh-TW", Gender="Male"),
            dict(ShortName="China", Locale="zh-CN", Gender="Female"),
            dict(ShortName="Multilingual", Locale="en-US", Gender="Female",
                 SecondaryLocaleList=["zh-TW"]),
            dict(ShortName="DragonHD", Locale="en-US", Gender="Male",
                 SecondaryLocaleList=["zh-CN"]),
            dict(ShortName="OtherDragonHD", Locale="en-US", Gender="Male",
                 SecondaryLocaleList=["fr-FR"]),
        ]
        send.return_value = io.BytesIO(json.dumps(voices).encode())
        output = io.StringIO()
        with patch("sys.argv", ["tts", "--list-voices"]), redirect_stdout(output), \
                patch.dict("os.environ", AZURE_SPEECH_KEY="key", AZURE_SPEECH_REGION="eastus"):
            tts.main()
        send.assert_called_once()
        request = send.call_args.args[0]
        self.assertEqual(request.get_method(), "GET")
        self.assertEqual(request.full_url,
                         "https://eastus.tts.speech.microsoft.com/cognitiveservices/voices/list")
        self.assertEqual(request.get_header("Ocp-apim-subscription-key"), "key")
        self.assertEqual(output.getvalue().splitlines(), [
            "ShortName\tLocale\tGender", "Taiwan\tzh-TW\tMale", "China\tzh-CN\tFemale",
            "Multilingual\ten-US\tFemale", "DragonHD\ten-US\tMale"])
        with self.assertRaises(ValueError):
            tts.list_voices("key", "bad.region")

    @patch("generate_tts.urlopen", return_value=io.BytesIO(b"mp3"))
    @patch("generate_tts.readings", return_value=[["詩篇<&>"]] * 365)
    def test_custom_voice(self, readings, send):
        name = "zh-CN-Xiaochen:DragonHDLatestNeural"
        folder = "zh-cn-xiaochen_dragonhdlatestneural"
        with tempfile.TemporaryDirectory() as root:
            argv = ["tts", "--voice", "both", "--voice-name", name, "--day", "1",
                    "--rate", "0%", "--delay", "0", "--output-dir", root]
            with patch("sys.argv", argv), patch.dict("os.environ", AZURE_SPEECH_KEY="key",
                                                     AZURE_SPEECH_REGION="eastus"):
                tts.main()
            send.assert_called_once()
            speak = ElementTree.fromstring(send.call_args.args[0].data)
            self.assertEqual(speak.attrib["{http://www.w3.org/XML/1998/namespace}lang"], "zh-CN")
            self.assertEqual(speak[0].attrib["name"], name)
            self.assertEqual(len(speak[0]), 0)
            self.assertEqual(speak[0].text, "詩篇<&>")
            self.assertTrue((Path(root) / folder / "001.mp3").is_file())
            info = json.loads((Path(root) / "manifest.json").read_bytes())["voices"][folder]
            self.assertEqual((info["name"], info["days"]), (name, [1]))

    @patch("generate_tts.synthesize", return_value=b"mp3")
    @patch("generate_tts.readings", return_value=[["詩篇"]] * 365)
    def test_consecutive_custom_voices(self, readings, synth):
        with tempfile.TemporaryDirectory() as root, \
                patch.dict("os.environ", AZURE_SPEECH_KEY="key", AZURE_SPEECH_REGION="eastus"):
            for name, day in [("zh-TW-FirstNeural", "1"), ("zh-CN-Second:HD", "2")]:
                argv = ["tts", "--voice-name", name, "--day", day, "--output-dir", root]
                with patch("sys.argv", argv):
                    tts.main()
                if day == "1":
                    (Path(root) / name.lower() / "003.mp3").write_bytes(b"mp3")
            voices = json.loads((Path(root) / "manifest.json").read_bytes())["voices"]
            self.assertEqual(voices["zh-tw-firstneural"]["days"], [1, 3])
            self.assertEqual(voices["zh-cn-second_hd"]["days"], [2])

    @patch("generate_tts.synthesize", return_value=b"mp3")
    @patch("generate_tts.synthesize_google", return_value=b"mp3")
    def test_switch_providers_in_same_directory(self, google, azure):
        providers = [("azure", tts.VOICES), ("google", tts.GOOGLE_VOICES)]
        for first, second in (providers, providers[::-1]):
            with self.subTest(first=first[0]), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                for provider, voices in (first, second):
                    tts.generate(root, voices, [["text"]] * 3, [1, 2] if provider == first[0] else [2],
                                 False, "key", "eastus", 0, voice_info=voices, provider=provider)
                    if provider == first[0]:
                        for voice in voices:
                            (root / voice / "001.mp3").unlink()
                            (root / voice / "003.mp3").write_bytes(b"mp3")

                index = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
                expected = {voice: dict(info, days=[2, 3]) for voice, info in first[1].items()}
                expected.update({voice: dict(info, days=[2]) for voice, info in second[1].items()})
                self.assertEqual(index["voices"], expected)

    def test_unsafe_manifest_entries(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "manifest.json"
            entries = {key: {"name": key, "label": "測試"}
                       for key in ("../outside", "yunjhe", "NUL", "bad/path")}
            path.write_text(json.dumps({"voices": entries}), encoding="utf-8")
            tts.manifest(root, tts.DEFAULT_RATE)
            voices = json.loads(path.read_bytes())["voices"]
            self.assertEqual(set(voices), set(tts.VOICES))
            self.assertEqual(voices["yunjhe"]["name"], tts.VOICES["yunjhe"]["name"])

    def test_builtin_voice_collision(self):
        with patch("sys.argv", ["tts", "--voice-name", "YunJhe"]), \
                self.assertRaisesRegex(ValueError, "內建語音衝突"):
            tts.main()

    def test_invalid_voice_name(self):
        for name in ("", "a:b:c", "a:", "../a", "a\\b", 'a"><voice>', "a\n", "NUL"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                tts.validate_voice_name(name)

    @patch("generate_tts.Request")
    def test_invalid_region(self, request):
        for region in ("", "EastUS", "eastus\n", "x.example", "x@host", "x/y", "x:80"):
            with self.subTest(region=region), self.assertRaises(ValueError):
                tts.synthesize("yunjhe", "text", "key", region, 0)
        request.assert_not_called()

    @patch("generate_tts.time.sleep")
    @patch("generate_tts.urlopen")
    def test_http_failures(self, send, sleep):
        for code, attempts in ((429, 4), (503, 4), (401, 1)):
            with self.subTest(code=code):
                send.reset_mock()
                send.side_effect = HTTPError("", code, "", {}, None)
                self.addCleanup(send.side_effect.close)
                with self.assertRaises(HTTPError) as caught:
                    tts.synthesize("yunjhe", "text", "key", "eastus", 0)
                self.assertEqual(caught.exception.code, code)
                self.assertEqual(send.call_count, attempts)

    @patch("generate_tts.time.sleep")
    @patch("generate_tts.urlopen", return_value=io.BytesIO())
    def test_empty_response(self, send, sleep):
        with self.assertRaises(ValueError):
            tts.synthesize("yunjhe", "text", "key", "eastus", 0)
        send.assert_called_once()

    def test_merge_mp3(self):
        tag = b"ID3\x04\x00\x00\x00\x00\x01\x02" + bytes(130)
        self.assertEqual(b"".join(tts.merge_mp3([tag + b"a", tag + b"b", b"c"])),
                         tag + b"abc")
        for invalid in (b"ID3", tag[:10], tag[:6] + b"\x80" + tag[7:]):
            with self.assertRaises(ValueError):
                list(tts.merge_mp3([b"a", invalid]))

    @patch("generate_tts.synthesize")
    def test_resume(self, synth):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            path = root / "hsiaochen/001.mp3"
            def run(force=False):
                tts.generate(root, ["hsiaochen"], [["甲", "乙"], ["丙"]],
                             [1, 2], force, "key", "region", 0)

            synth.side_effect = [b"a", b"b", ValueError("error")]
            with self.assertRaises(ValueError):
                run()
            self.assertEqual(path.read_bytes(), b"ab")
            self.assertFalse(path.with_name("002.mp3").exists())
            manifest = root / "manifest.json"
            self.assertEqual(json.loads(manifest.read_bytes())["rate"], "-10%")
            self.assertEqual(json.loads(manifest.read_bytes())["voices"]["hsiaochen"]["days"], [1])
            synth.side_effect = [b"c"]
            run()
            self.assertEqual(json.loads(manifest.read_bytes())["voices"]["hsiaochen"]["days"], [1, 2])
            old = path.read_bytes()
            files = set(path.parent.iterdir())
            synth.side_effect = [b"d", ValueError("error")]
            with self.assertRaises(ValueError):
                run(True)
            self.assertEqual(path.read_bytes(), old)
            self.assertEqual(set(path.parent.iterdir()), files)
