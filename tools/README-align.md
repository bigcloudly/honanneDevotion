# 逐節語音時間軸

在專案根目錄使用 Windows PowerShell。RTX 4060 請先更新 NVIDIA 驅動程式，使用 CUDA 12 與 cuDNN 9。

```powershell
py -3.13 -m venv .venv-align
.\.venv-align\Scripts\Activate.ps1
python -m pip install faster-whisper "av<16"
python -m pip install nvidia-cublas-cu12 nvidia-cudnn-cu12
$env:Path = "$env:VIRTUAL_ENV\Lib\site-packages\nvidia\cublas\bin;$env:VIRTUAL_ENV\Lib\site-packages\nvidia\cudnn\bin;$env:Path"
```

每次開新終端機請重新啟用環境並設定 Path。首次執行會下載 small 模型，快取後可離線使用。純 CPU 可省略 NVIDIA 步驟並指定 `--device cpu`。預設先用 CUDA，失敗時切換 CPU。

確認已有 `audio/<語音目錄>/001.mp3`，先試跑第 1 天，再批次處理全年現有音檔。

```powershell
python -X utf8 tools/align_timings.py --day 1
python -X utf8 tools/align_timings.py --month 1-12 --day 1-365
```

預設掃描所有語音，可指定 `--voice cmn-tw-wavenet-a`。月份與全年日序取交集。合法 JSON 會自動略過，指定 `--force` 可重跑。匹配率包含章節提示，低匹配率時請抽聽核對逐節起點。

在 rclone 設定名為 r2 的 Cloudflare R2 遠端，將 BUCKET 換成實際桶名。若 MP3 位於桶內 audio 目錄，使用以下指令保留相同路徑。

```powershell
rclone copy audio/timings r2:BUCKET/audio/timings --progress
```
