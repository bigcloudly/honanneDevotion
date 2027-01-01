import argparse
import calendar
import json
import math
import os
import re
import sys
import tempfile
import time
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen
from xml.sax.saxutils import escape

FORMAT = "audio-24khz-48kbitrate-mono-mp3"
VOICES = {
    "hsiaochen": {"label": "曉臻", "name": "zh-TW-HsiaoChenNeural"},
    "yunjhe": {"label": "雲哲", "name": "zh-TW-YunJheNeural"},
}
LIMIT = 1200


def readings():
    html = Path(__file__).resolve().parents[1].joinpath("index.html").read_text("utf8")
    data, _ = json.JSONDecoder().raw_decode(html.split("const DATA=", 1)[1])
    if len(data["plan"]) != 365:
        raise ValueError("讀經計畫須有 365 天")
    days = []
    for day, entries in enumerate(data["plan"], 1):
        parts = []
        for b, chapter, start, end in entries:
            book = data["books"][b]
            verses = book["c"][chapter - 1]
            first, last = start or 1, end or len(verses)
            if b < 0 or chapter < 1 or not 1 <= first <= last <= len(verses):
                raise ValueError(f"第 {day} 天經文範圍錯誤")
            unit = "篇" if b == 27 else "章"
            part = f"{book['n']}，第 {chapter} {unit}"
            if start or end:
                part += f"，第 {first} 至 {last} 節"
            part += "。"
            for verse in verses[first - 1:last]:
                if len(part) + len(verse) > LIMIT:
                    parts.append(part)
                    part = ""
                part += verse
            parts.append(part)
        days.append(parts)
    return days


DEFAULT_RATE = "-10%"


def validate_rate(rate):
    if not re.fullmatch(r"[+-]?[0-9]+(?:\.[0-9]+)?%", rate) or not -50 <= Decimal(rate[:-1]) <= 100:
        raise ValueError("--rate 須為 -50% 至 +100% 的百分比")
    return rate


def synthesize(voice, content, key, region, delay, rate=DEFAULT_RATE):
    validate_rate(rate)
    if not re.fullmatch(r"[a-z0-9-]+", region):
        raise ValueError("AZURE_SPEECH_REGION 格式無效")
    name = VOICES[voice]["name"]
    ssml = (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xml:lang="zh-TW"><voice name="{name}">'
            f'<prosody rate="{rate}">{escape(content)}</prosody></voice></speak>')
    request = Request(f"https://{region}.tts.speech.microsoft.com/cognitiveservices/v1",
                      ssml.encode(), {"Ocp-Apim-Subscription-Key": key,
                                      "Content-Type": "application/ssml+xml",
                                      "X-Microsoft-OutputFormat": FORMAT,
                                      "User-Agent": "HonanneReading"})
    for attempt in range(4):
        time.sleep(delay)
        try:
            with urlopen(request, timeout=90) as response:
                audio = response.read()
                if not audio:
                    raise ValueError("Azure 回傳空音檔")
                return audio
        except HTTPError as error:
            if attempt == 3 or not (error.code == 429 or 500 <= error.code < 600):
                raise
            retry = error.headers.get("Retry-After", "")
            time.sleep(max(2 ** attempt, int(retry) if retry.isdigit() else 0))


def complete(path):
    return path.is_file() and path.stat().st_size > 0


def write_atomic(path, chunks):
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as temp:
        try:
            for chunk in chunks:
                temp.write(chunk)
            temp.close()
            Path(temp.name).replace(path)
        finally:
            temp.close()
            Path(temp.name).unlink(missing_ok=True)


def manifest(root, rate):
    voices = {}
    for voice, info in VOICES.items():
        days = [day for day in range(1, 366)
                if complete(root / voice / f"{day:03}.mp3")]
        voices[voice] = dict(info, days=days)
    data = dict(version=1, format=FORMAT, updatedAt=datetime.now(timezone.utc).isoformat(),
                rate=rate, voices=voices)
    write_atomic(root / "manifest.json", [json.dumps(data, ensure_ascii=False, indent=2).encode()])


def merge_mp3(chunks):
    for index, chunk in enumerate(chunks):
        if index and chunk.startswith(b"ID3"):
            size = chunk[6:10]
            if len(size) != 4 or any(byte & 0x80 for byte in size):
                raise ValueError("ID3v2 標籤長度格式無效")
            offset = 10
            for position, byte in enumerate(size):
                offset += byte << (7 * (3 - position))
            if chunk[3] == 4 and chunk[5] & 0x10:
                offset += 10
            if offset >= len(chunk):
                raise ValueError("ID3v2 標籤後缺少音訊資料")
            chunk = chunk[offset:]
        yield chunk


def generate(root, voices, days, selected, force, key, region, delay, rate=DEFAULT_RATE):
    validate_rate(rate)
    root.mkdir(parents=True, exist_ok=True)
    manifest(root, rate)
    for day in selected:
        for voice in voices:
            path = root / voice / f"{day:03}.mp3"
            if not force and complete(path):
                continue
            path.parent.mkdir(exist_ok=True)
            print(f"產檔 {path}", flush=True)
            chunks = (synthesize(voice, part, key, region, delay, rate) for part in days[day - 1])
            write_atomic(path, merge_mp3(chunks))
            manifest(root, rate)


def span(value, maximum):
    start, _, end = value.partition("-")
    first, last = int(start), int(end or start)
    if value.endswith("-") or not 1 <= first <= last <= maximum:
        raise ValueError(f"範圍須在 1 至 {maximum} 之間")
    return range(first, last + 1)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--preview-day", type=int, choices=range(1, 366), metavar="1-365")
    parser.add_argument("--voice", choices=[*VOICES, "both"], default="both")
    parser.add_argument("--month", default="1-12")
    parser.add_argument("--day", default="1-365")
    parser.add_argument("--output-dir", type=Path, default=Path("audio"))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--delay", type=float, default=0.3)
    parser.add_argument("--rate", default=DEFAULT_RATE, type=validate_rate,
                        help="語速百分比（-50%% 至 +100%%），預設 -10%%")
    # argparse treats negative percentages as options unless attached with '='.
    argv = sys.argv[1:]
    for i in range(len(argv) - 1, 0, -1):
        if argv[i - 1] == "--rate" and argv[i].startswith("-") and argv[i].endswith("%"):
            argv[i - 1:i + 1] = ["--rate=" + argv[i]]
    args = parser.parse_args(argv)
    if args.preview_day and not args.dry_run:
        parser.error("--preview-day 須搭配 --dry-run")
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error("--delay 須為有限非負數")
    try:
        months, selected = span(args.month, 12), span(args.day, 365)
        days = readings()
        counts = [sum(map(len, parts)) for parts in days]
        offset = 0
        chosen = []
        if args.dry_run:
            print("2027 年｜單語音｜雙語音")
            print(f"全年 {sum(counts)} {2 * sum(counts)}")
        for month in range(1, 13):
            end = offset + calendar.monthrange(2027, month)[1]
            if args.dry_run:
                count = sum(counts[offset:end])
                print(f"{month:2} 月 {count} {2 * count}")
            if month in months:
                chosen.extend(day for day in selected if offset < day <= end)
            offset = end
        if not chosen:
            parser.error("月份與天數沒有交集")
        if args.preview_day:
            parts = days[args.preview_day - 1]
            print(f"第 {args.preview_day} 天，共 {len(parts)} 段")
            for i, part in enumerate(parts, 1):
                print(f"[{i}｜{len(part)} 字] {part}")
        if args.dry_run:
            return
        key = os.getenv("AZURE_SPEECH_KEY")
        region = os.getenv("AZURE_SPEECH_REGION")
        if not key or not region:
            parser.error("請設定 AZURE_SPEECH_KEY 與 AZURE_SPEECH_REGION")
        voices = VOICES if args.voice == "both" else [args.voice]
        generate(args.output_dir, voices, days, chosen, args.force, key, region, args.delay, args.rate)
    except HTTPError as error:
        raise SystemExit(f"Azure HTTP {error.code}，請檢查額度及設定，已保留完成進度")
    except (OSError, ValueError, IndexError, KeyError) as error:
        raise SystemExit(f"產檔中止，已保留完成進度。{error}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()

