import argparse
import base64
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
GOOGLE_URL = "https://texttospeech.googleapis.com/v1"
GOOGLE_VOICES = {
    "cmn-tw-chirp3-hd-aoede": {"label": "Aoede", "name": "cmn-TW-Chirp3-HD-Aoede"},
    "cmn-tw-chirp3-hd-charon": {"label": "Charon", "name": "cmn-TW-Chirp3-HD-Charon"},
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


def validate_voice_name(name):
    if not re.fullmatch(r"[A-Za-z0-9-]+(?::[A-Za-z0-9-]+)?", name):
        raise ValueError("--voice-name 格式無效")
    if re.fullmatch(r"(?i:con|prn|aux|nul|com[0-9]|lpt[0-9])", name):
        raise ValueError("--voice-name 不可使用 Windows 保留名稱")
    return name


def endpoint(region):
    if not re.fullmatch(r"[a-z0-9-]+", region):
        raise ValueError("AZURE_SPEECH_REGION 格式無效")
    return f"https://{region}.tts.speech.microsoft.com/cognitiveservices"


def list_voices(key, region):
    request = Request(endpoint(region) + "/voices/list",
                      headers={"Ocp-Apim-Subscription-Key": key})
    with urlopen(request, timeout=90) as response:
        voices = json.load(response)
    print("ShortName\tLocale\tGender")
    for voice in voices:
        name = voice["ShortName"]
        locale = voice["Locale"]
        multilingual = "Multilingual" in name or "DragonHD" in name
        supports_chinese = any(value.startswith("zh-")
                               for value in voice.get("SecondaryLocaleList", []))
        if locale in ("zh-TW", "zh-CN") or (multilingual and supports_chinese):
            print(name, locale, voice["Gender"], sep="\t")


def list_google_voices(key):
    request = Request(GOOGLE_URL + "/voices?languageCode=cmn-TW",
                      headers={"X-Goog-Api-Key": key})
    with urlopen(request, timeout=90) as response:
        voices = [v for v in json.load(response)["voices"] if "cmn-TW" in v["languageCodes"]]
    chirp = [v for v in voices if "Chirp3-HD" in v["name"]]
    print("name\tlanguageCodes\tssmlGender")
    for voice in chirp or voices:
        print(voice["name"], ",".join(voice["languageCodes"]), voice["ssmlGender"], sep="\t")


def split_google_chunks(content, max_bytes=200, max_sentence_bytes=150):
    def split_with_closers(text, seps):
        parts = [p for p in re.split(f"(?<=[{seps}])", text) if p]
        merged = []
        for part in parts:
            m = re.match(r"^[」』）》】]+", part)
            if m and merged:
                merged[-1] += m.group()
                part = part[m.end():]
            if part:
                merged.append(part)
        return merged

    def break_long(text, seps):
        if len(text.encode("utf-8")) <= max_sentence_bytes:
            return [text]
        if not seps:
            out, cur = [], ""
            for ch in text:
                if cur and len((cur + ch).encode("utf-8")) > max_sentence_bytes:
                    out.append(cur)
                    cur = ch
                else:
                    cur += ch
            return out + ([cur] if cur else [])
        result = []
        for part in split_with_closers(text, seps[0]):
            if len(part.encode("utf-8")) > max_sentence_bytes:
                result.extend(break_long(part, seps[1:]))
            else:
                result.append(part)
        return result

    chunks, current = [], ""
    for sentence in split_with_closers(content, "。！？"):
        if len(sentence.encode("utf-8")) > max_sentence_bytes:
            if current:
                chunks.append(current)
                current = ""
            chunks.extend(break_long(sentence, ["；：", "，、─"]))
            continue
        if current and len((current + sentence).encode("utf-8")) > max_bytes:
            chunks.append(current)
            current = sentence
        else:
            current += sentence
    if current:
        chunks.append(current)
    return chunks


def synthesize_google(name, content, key, delay):
    if len(content.encode("utf-8")) > 4800:
        raise ValueError("Google 文字超過 4800 位元組")
    locale = re.match(r"[a-z]{2,3}-[A-Z]{2}(?=-)", name)
    lang = locale.group() if locale else "cmn-TW"
    pieces = split_google_chunks(content) if "Chirp3-HD" in name else [content]
    audio_parts = []
    for piece in pieces:
        payload = {
            "input": {"text": piece},
            "voice": {"languageCode": lang, "name": name},
            "audioConfig": {"audioEncoding": "MP3"},
        }
        request = Request(GOOGLE_URL + "/text:synthesize", json.dumps(payload).encode("utf-8"),
                          {"X-Goog-Api-Key": key, "Content-Type": "application/json"})
        audio = base64.b64decode(json.loads(send_audio(request, delay))["audioContent"], validate=True)
        if not audio:
            raise ValueError("Google 回傳空音檔")
        audio_parts.append(audio)
    return b"".join(merge_mp3(audio_parts))


def synthesize(voice, content, key, region, delay, rate=DEFAULT_RATE, voice_info=VOICES):
    validate_rate(rate)
    name = validate_voice_name(voice_info[voice]["name"])
    locale = "-".join(name.split("-")[:2])
    if locale not in ("zh-TW", "zh-CN"):
        locale = "zh-TW"
    text = escape(content)
    if Decimal(rate[:-1]) != 0:
        text = f'<prosody rate="{rate}">{text}</prosody>'
    ssml = (f'<speak version="1.0" xmlns="http://www.w3.org/2001/10/synthesis" '
            f'xml:lang="{locale}"><voice name="{name}">{text}</voice></speak>')
    request = Request(endpoint(region) + "/v1",
                      ssml.encode(), {"Ocp-Apim-Subscription-Key": key,
                                      "Content-Type": "application/ssml+xml",
                                      "X-Microsoft-OutputFormat": FORMAT,
                                      "User-Agent": "HonanneReading"})
    return send_audio(request, delay)


def send_audio(request, delay):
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


def voice_folder(name):
    folder = validate_voice_name(name).lower().replace(":", "_")
    if folder in VOICES:
        raise ValueError(f"--voice-name 目錄鍵與內建語音衝突：{folder}")
    return folder


def custom_voices(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (FileNotFoundError, ValueError):
        return {}
    entries = data.get("voices") if isinstance(data, dict) else None
    if not isinstance(entries, dict):
        return {}
    builtins = {**VOICES, **GOOGLE_VOICES}
    custom = {}
    for folder, info in entries.items():
        if folder in builtins:
            custom[folder] = builtins[folder]
            continue
        if not isinstance(info, dict) or not isinstance(info.get("name"), str):
            continue
        name = info["name"]
        label = info.get("label")
        if not isinstance(label, str) or not label.strip():
            continue
        try:
            if folder == voice_folder(name):
                custom[folder] = {"name": name, "label": label}
        except ValueError:
            continue
    return custom


def manifest(root, rate, voice_info=VOICES):
    voices = {}
    entries = custom_voices(root / "manifest.json")
    entries.update(voice_info)
    for voice, info in entries.items():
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


def generate(root, voices, days, selected, force, key, region, delay, rate=DEFAULT_RATE,
             voice_info=VOICES, provider="azure"):
    validate_rate(rate)
    root.mkdir(parents=True, exist_ok=True)
    manifest(root, rate, voice_info)
    for day in selected:
        for voice in voices:
            path = root / voice / f"{day:03}.mp3"
            if not force and complete(path):
                continue
            path.parent.mkdir(exist_ok=True)
            print(f"產檔 {path}", flush=True)
            if provider == "google":
                chunks = (synthesize_google(voice_info[voice]["name"], part, key, delay)
                          for part in days[day - 1])
            else:
                chunks = (synthesize(voice, part, key, region, delay, rate, voice_info)
                          for part in days[day - 1])
            write_atomic(path, merge_mp3(chunks))
            manifest(root, rate, voice_info)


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
    parser.add_argument("--provider", choices=["azure", "google"], default="azure")
    parser.add_argument("--voice", choices=[*VOICES, "both"], default="both")
    parser.add_argument("--list-voices", action="store_true", help="查詢中文相關語音")
    parser.add_argument("--voice-name", type=validate_voice_name, metavar="ShortName",
                        help="只產生指定的語音，優先於 --voice")
    parser.add_argument("--month", default="1-12")
    parser.add_argument("--day", default="1-365")
    parser.add_argument("--output-dir", type=Path, default=Path("audio"))
    parser.add_argument("--force", action="store_true")
    parser.add_argument("--delay", type=float, default=0.3)
    parser.add_argument("--rate", default=DEFAULT_RATE, type=validate_rate,
                        help="Azure 語速百分比（-50%% 至 +100%%），預設 -10%%")
    # argparse treats negative percentages as options unless attached with '='.
    argv = sys.argv[1:]
    for i in range(len(argv) - 1, 0, -1):
        if argv[i - 1] == "--rate" and argv[i].startswith("-") and argv[i].endswith("%"):
            argv[i - 1:i + 1] = ["--rate=" + argv[i]]
    args = parser.parse_args(argv)
    if args.voice_name:
        folder = voice_folder(args.voice_name)
    google = args.provider == "google"
    if google and args.voice != "both" and not args.voice_name:
        parser.error("Google 請使用 --voice-name 指定單一語音")
    if google:
        key = os.getenv("GOOGLE_TTS_API_KEY")
        region = None
        if (args.list_voices or not args.dry_run) and not key:
            parser.error("請設定 GOOGLE_TTS_API_KEY")
    elif args.list_voices or not args.dry_run:
        key = os.getenv("AZURE_SPEECH_KEY")
        region = os.getenv("AZURE_SPEECH_REGION")
        if not key or not region:
            parser.error("請設定 AZURE_SPEECH_KEY 與 AZURE_SPEECH_REGION")
    if args.preview_day and not args.dry_run:
        parser.error("--preview-day 須搭配 --dry-run")
    if not math.isfinite(args.delay) or args.delay < 0:
        parser.error("--delay 須為有限非負數")
    try:
        if args.list_voices:
            return list_google_voices(key) if google else list_voices(key, region)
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
        defaults = GOOGLE_VOICES if google else VOICES
        voice_info = defaults.copy()
        voices = defaults if args.voice == "both" else [args.voice]
        if args.voice_name:
            voice_info[folder] = {"name": args.voice_name, "label": args.voice_name}
            voices = [folder]
        generate(args.output_dir, voices, days, chosen, args.force, key, region, args.delay,
                 args.rate, voice_info, args.provider)
    except HTTPError as error:
        detail = ""
        try:
            body = error.read().decode("utf-8", errors="replace").strip()
            if body:
                try:
                    msg = json.loads(body).get("error", {}).get("message", "")
                except ValueError:
                    msg = body
                if msg:
                    detail = f"（{msg[:200]}）"
        except Exception:
            pass
        raise SystemExit(f"{'Google' if google else 'Azure'} HTTP {error.code}{detail}，請檢查額度及設定，已保留完成進度")
    except (OSError, ValueError, IndexError, KeyError) as error:
        raise SystemExit(f"產檔中止，已保留完成進度。{error}")


if __name__ == "__main__":
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    main()

