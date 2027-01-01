import argparse
import calendar
import json
import math
import os
import re
import site
import sys
from difflib import SequenceMatcher
from pathlib import Path

if __package__:
    from .generate_tts import span, write_atomic
else:
    from generate_tts import span, write_atomic


TRADITIONAL = str.maketrans(dict(zip(
    "耶穌聖經詩禱禰祂國靈愛說話為來這個們與從對將給見聽當時裡後無萬眾義信實約書傳道門開關進長過還遠離讓誰認識贖賜應許稱頌讚榮耀權貴寶憐憫憑選擇獻祭壇殿潔淨罪惡戰爭勝敗軍敵殺滅隨領帶歸復轉變發頭身體腳眷顧親兒孫婦樂歡喜憂傷難懼怕淚飢餓飲飽糧麥魚鳥樹葉風雲電裳馬車銀錢買賣產業僕僕師僕僕會眾猶亞羅馬約翰賽彌爾撒瑪利亞穀穗盡總數幾點兩場處間歲晝東邊邇種類別樣寫讀記錄證據謀計謊誠誡誓謙虛驕傲憤怒審判罰寬恕醫治尋找護衛擔憂盼望願賴靠懷念創造預備賓客勞動務終結結果豐盛滿足堅強軟弱壯麗廣闊深淺顯明隱藏燈火燒煉燦爛響聲喚叫呼喚聰聽願意應當禮儀禱告懇求嚐試驗僕傳福音",
    "耶稣圣经诗祷祢祂国灵爱说话为来这个们与从对将给见听当时里后无万众义信实约书传道门开关进长过还远离让谁认识赎赐应许称颂赞荣耀权贵宝怜悯凭选择献祭坛殿洁净罪恶战争胜败军敌杀灭随领带归复转变发头身体脚眷顾亲儿孙妇乐欢喜忧伤难惧怕泪饥饿饮饱粮麦鱼鸟树叶风云电裳马车银钱买卖产业仆仆师仆仆会众犹亚罗马约翰赛弥尔撒玛利亚谷穗尽总数几点两场处间岁昼东边迩种类别样写读记录证据谋计谎诚诫誓谦虚骄傲愤怒审判罚宽恕医治寻找护卫担忧盼望愿赖靠怀念创造预备宾客劳动务终结结果丰盛满足坚强软弱壮丽广阔深浅显明隐藏灯火烧炼灿烂响声唤叫呼唤聪听愿意应当礼仪祷告恳求尝试验仆传福音",
    strict=True,
)))
TRADITIONAL.update(str.maketrans("裏祢祂", "里你他"))


def normalize(value):
    return re.sub(r"[^\u3400-\u9fff0-9]", "", value.translate(TRADITIONAL))


def read_plan():
    html = (Path(__file__).resolve().parents[1] / "index.html").read_text("utf8")
    data, _ = json.JSONDecoder().raw_decode(html.split("const DATA=", 1)[1])
    return data


def passages(data, day):
    for b, c, start, end in data["plan"][day - 1]:
        book = data["books"][b]
        verses = book["c"][c - 1]
        first, last = start or 1, end or len(verses)
        unit = "篇" if b == 27 else "章"
        title = f"{book['n']}，第 {c} {unit}"
        if start or end:
            title += f"，第 {first} 至 {last} 節"
        yield None, title + "。"
        for v in range(first, last + 1):
            yield f"{b}:{c}:{v}", verses[v - 1]


def characters(words, duration):
    previous = 0
    for word in words:
        value = normalize(word.word)
        if not value:
            continue
        start = min(duration, max(previous, word.start))
        end = min(duration, max(start, word.end))
        step = (end - start) / len(value)
        for i, char in enumerate(value):
            yield char, start + i * step, min(end, start + (i + 1) * step)
        previous = end


def align(parts, words, duration):
    reference = ""
    ranges = []
    for verse_id, value in parts:
        start = len(reference)
        reference += normalize(value)
        if verse_id is not None:
            ranges.append((verse_id, start, len(reference)))

    chars = list(characters(words, duration))
    heard = "".join(char for char, _, _ in chars)
    matches = SequenceMatcher(None, reference, heard, autojunk=False)
    blocks = matches.get_matching_blocks()
    if len(reference) >= 30 and any(size >= 2 for _, _, size in blocks):
        blocks = [block for block in blocks if block.size != 1]
    times = []
    previous = 0
    matched = 0
    for a, b, size in blocks:
        # 最後的空區塊以音檔終點補齊尾端缺字。
        target = chars[b][1] if size else duration
        missing = a - len(times)
        for i in range(missing):
            left = previous + (target - previous) * i / missing
            right = previous + (target - previous) * (i + 1) / missing
            times.append((left, right))
        for _, start, end in chars[b:b + size]:
            times.append((start, end))
            previous = end
        matched += size

    verses = []
    for verse_id, first, stop in ranges:
        start = times[first][0] if first < len(times) else duration
        end = times[stop - 1][1] if stop > first else start
        verses.append({"id": verse_id, "s": round(start, 2), "e": round(end, 2)})
    return verses, matched / len(reference) if reference else 0


def valid_output(path, day, voice, ids):
    try:
        data = json.loads(path.read_text("utf8"))
        duration = data["duration"]
        verses = data["verses"]
        if (data["day"] != day or data["voice"] != voice or
                type(duration) not in (int, float) or not math.isfinite(duration)
                or duration <= 0 or not ids or len(verses) != len(ids)):
            return False
        previous = 0
        for verse, expected in zip(verses, ids):
            start, end = verse["s"], verse["e"]
            if (verse["id"] != expected or type(start) not in (int, float)
                    or type(end) not in (int, float)
                    or not previous <= start <= end <= duration):
                return False
            previous = start
        return True
    except (OSError, ValueError, TypeError, KeyError, OverflowError):
        return False


def save(path, day, voice, duration, verses):
    data = {"day": day, "voice": voice, "duration": round(duration, 2), "verses": verses}
    path.parent.mkdir(parents=True, exist_ok=True)
    write_atomic(path, [json.dumps(data, ensure_ascii=False, indent=2).encode("utf8")])


_dll_handles = {}


def register_cuda_dlls():
    if os.name != "nt":
        return
    for root in [*site.getsitepackages(), site.getusersitepackages()]:
        if not root:
            continue
        for directory in Path(root).glob("nvidia/*/bin"):
            if directory in _dll_handles or not directory.is_dir():
                continue
            try:
                # 保留控制代碼並補進 PATH，讓延遲載入的 CUDA DLL 可直接找到。
                _dll_handles[directory] = os.add_dll_directory(str(directory))
                text = str(directory)
                path_env = os.environ.get("PATH", "")
                if text not in path_env.split(os.pathsep):
                    os.environ["PATH"] = text + os.pathsep + path_env if path_env else text
            except OSError:
                continue


def voice_key(value):
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", value):
        raise argparse.ArgumentTypeError("語音目錄鍵僅限英數、底線與連字號")
    if re.fullmatch(r"CON|PRN|AUX|NUL|(?:COM|LPT)[0-9]", value, re.IGNORECASE):
        raise argparse.ArgumentTypeError("語音目錄鍵不可使用 Windows 保留名稱")
    return value


def selected_days(month, day):
    months = span(month, 12)
    days = span(day, 365)
    return [d for d in days if (calendar_month(d) in months)]


def calendar_month(day):
    for month in range(1, 13):
        day -= calendar.monthrange(2027, month)[1]
        if day <= 0:
            return month


def transcribe(model, path):
    segments, info = model.transcribe(
        str(path), language="zh", word_timestamps=True,
        vad_filter=True, condition_on_previous_text=False,
        initial_prompt="繁體中文和合本聖經。耶和華是我的牧者。主耶穌基督、聖靈、以色列。",
    )
    return [word for segment in segments for word in segment.words or []], info.duration


def run(args):
    days = selected_days(args.month, args.day)
    data = read_plan()
    root = args.output_dir or args.audio_dir / "timings"
    folders = sorted(args.audio_dir.iterdir()) if args.voice == "all" else [args.audio_dir / args.voice]
    model = None
    device = "cuda" if args.device == "auto" else args.device
    found = False
    for folder in folders:
        if not folder.is_dir() or folder.is_symlink() or not any(folder.glob("*.mp3")):
            continue
        voice = voice_key(folder.name)
        for day in days:
            source = folder / f"{day:03d}.mp3"
            if not source.is_file():
                continue
            found = True
            path = root / voice / f"{day:03d}.json"
            parts = list(passages(data, day))
            ids = [key for key, _ in parts if key is not None]
            if not args.force and valid_output(path, day, voice, ids):
                print(f"略過 {path}")
                continue
            if model is None:
                register_cuda_dlls()
                from faster_whisper import WhisperModel
            while True:
                try:
                    if model is None:
                        precision = "float16" if device == "cuda" else "int8"
                        model = WhisperModel(args.model, device=device, compute_type=precision)
                    words, duration = transcribe(model, source)
                    break
                except Exception as error:
                    if args.device != "auto" or device != "cuda":
                        raise
                    print(f"CUDA 執行失敗，改用 CPU int8：{error}", file=sys.stderr)
                    device, model = "cpu", None
            if not math.isfinite(duration) or round(duration, 2) <= 0:
                raise ValueError(f"{source} 音檔時長無效：{duration}")
            verses, coverage = align(parts, words, duration)
            save(path, day, voice, duration, verses)
            print(f"{path} 字元匹配率 {coverage:.1%}")
    if not found:
        raise ValueError("指定範圍內找不到每日 MP3")


def main():
    for stream in (sys.stdout, sys.stderr):
        stream.reconfigure(encoding="utf8")
    parser = argparse.ArgumentParser(description="將每日讀經語音對齊至逐節時間軸")
    parser.add_argument("--audio-dir", type=Path, default=Path("audio"), help="音檔目錄，預設 audio")
    parser.add_argument("--output-dir", type=Path, help="輸出目錄，預設音檔目錄下的 timings")
    parser.add_argument("--voice", type=voice_key, default="all", help="語音目錄鍵，預設 all")
    parser.add_argument("--month", default="1-12", help="月份或範圍，例如 1-3")
    parser.add_argument("--day", default="1-365", help="全年日序或範圍，例如 1-7")
    parser.add_argument("--device", choices=["auto", "cuda", "cpu"], default="auto",
                        help="預設優先使用 CUDA，失敗時改用 CPU")
    parser.add_argument("--model", default="small", help="模型名稱，預設 small")
    parser.add_argument("--force", action="store_true", help="重新產生已有的時間軸")
    try:
        run(parser.parse_args())
    except (ValueError, OSError, ImportError, RuntimeError, argparse.ArgumentTypeError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
