# 宏恩 2027 一年讀經打卡

每日讀經、打卡、月曆進度與經文分享。網站集中在 `index.html`。
使用原生 HTML、CSS、JavaScript、Canvas 和 localStorage，外部載入 Google Fonts 與 Firebase 10.12.2。
本機預覽可在專案目錄執行 `python -m http.server 8000`，開啟 http://localhost:8000/。
部署方式待確認。程式支援同源 iframe 嵌入。

## index.html 結構（約略行號）

- 1–8 頁面標題與字型，9–122 樣式。
- 124–231 頁首、進度圖、今日讀經、月曆與設定。第 132 行內嵌 WebP 圖片。
- 232–234 經文與全年計畫。第 233 行的 DATA 占檔案約 96%。
- 235–347 iframe、Firebase 設定、日期、打卡狀態、本機儲存與同步。
- 348–437 經文標籤、進度統計與房屋圖繪製。
- 438–665 今日讀經、選節、LINE 分享與經文圖卡。
- 666–716 月曆、設定與畫面更新。
- 717–836 Google 登入與 Firestore 連線。
- 837–939 事件綁定、執行環境支援與頁面結尾。
