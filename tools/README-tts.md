# 2027 讀經語音產檔

在專案根目錄使用 Python 3.9 以上版本。先免金鑰查看全年與每月字數，再預覽指定日。統計包含章節提示及標點，可用來估算 F0 每月 50 萬字元額度。

```powershell
python -X utf8 tools/generate_tts.py --dry-run
python -X utf8 tools/generate_tts.py --dry-run --preview-day 1
$speechKey = Read-Host "Speech Key" -AsSecureString
$env:AZURE_SPEECH_KEY = [System.Net.NetworkCredential]::new("", $speechKey).Password
$speechKey.Dispose()
$env:AZURE_SPEECH_REGION = Read-Host "Speech Region"
python tools/generate_tts.py --month 1
python tools/generate_tts.py --month 2-3 --voice hsiaochen
python tools/generate_tts.py --day 32-35 --voice yunjhe --output-dir audio
```

預設全年雙聲（both），曉臻為 hsiaochen，雲哲為 yunjhe。月份和天數同時指定時取交集。每次請求前等待 0.3 秒，可用 `--delay` 調整。遇到 429 或 5xx 最多重試三次。

中斷後重跑相同指令即可跳過非空 MP3。指定 `--force` 可重新產檔。每章或每 1,200 字內分段，全部成功後才替換當日檔案。索引 `manifest.json` 的 `voices` 下各語音的 `days` 列出已完成的年度日序。

在 Cloudflare R2 的目標 bucket 上傳音檔，保留 `audio/hsiaochen/001.mp3` 和 `audio/yunjhe/001.mp3` 等路徑。確認物件類型為 `audio/mpeg`，最後上傳 `audio/manifest.json` 並設定為 `application/json`。


## 語速試聽

`--rate` 調整相對於語音原速的百分比，預設 `-10%`。可用 -50% 至 +100% 的整數或小數百分比。以下分開存放第 1 天雙聲試聽檔。

```powershell
python tools/generate_tts.py --day 1 --voice both --output-dir audio/baseline --force
python tools/generate_tts.py --day 1 --voice both --rate -15% --output-dir audio/slower --force
```

`manifest.json` 的 `rate` 記錄本次執行的設定。既有檔案可能保留原語速。

## 查詢中文語音與試聽 DragonHD

在 PowerShell 設定好 `AZURE_SPEECH_KEY` 與 `AZURE_SPEECH_REGION` 後，先查詢該區域的語音。清單顯示 ShortName、Locale 和 Gender，查詢不消耗 TTS 字元額度。

```powershell
python -X utf8 tools/generate_tts.py --list-voices
python -X utf8 tools/generate_tts.py --day 1 --voice-name "zh-CN-Xiaochen:DragonHDLatestNeural" --rate 0% --output-dir audio/dragonhd --force
```

請依清單替換範例中的 ShortName。`--voice-name` 優先於 `--voice`，只產生指定語音。`--rate 0%` 省略 SSML 的 `prosody` 標籤。範例音檔位於 `audio/dragonhd/zh-cn-xiaochen_dragonhdlatestneural/001.mp3`，索引以相同資料夾名稱為鍵，保留原始 ShortName。

## Google Cloud TTS（Chirp 3: HD）

在 PowerShell 遮蔽輸入金鑰，查詢臺灣華語語音，再試產第 1 天。

```powershell
$env:GOOGLE_TTS_API_KEY = [System.Net.NetworkCredential]::new('', (Read-Host 'Google TTS API Key' -AsSecureString)).Password
python -X utf8 tools/generate_tts.py --provider google --list-voices
python -X utf8 tools/generate_tts.py --provider google --day 1 --output-dir audio-google
python -X utf8 tools/generate_tts.py --provider google --day 1 --output-dir audio-google --voice-name cmn-TW-Chirp3-HD-Aoede
```

預設產生女聲 Aoede 和男聲 Charon。最後一行示範單聲產檔，已有音檔會跳過。目錄使用小寫語音名稱。Google 每段文字上限為 4,800 個 UTF-8 位元組，合成時省略語速設定。
