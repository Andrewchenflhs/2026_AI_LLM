# 2026 專題製作：ESP32-S3 + AI 大語言模型多模態邊緣裝置

本專案結合 **ESP32-S3 邊緣開發板** 與 **PC 端 AI 伺服器**，實現具備即時語音對話、影像辨識與多模態互動的智慧助理。

---

## 系統架構

```
[ ESP32-S3 CAM 終端 ]
  ├── 麥克風 (I2S)：錄製語音 -> TCP (Port 5002) 傳輸至 PC
  ├── 攝影機 (OV2640)：拍攝照片 -> TCP (Port 5004) 傳輸至 PC
  ├── 螢幕 (LovyanGFX)：顯示系統狀態與回覆文字 <- TCP (Port 5003)
  └── 喇叭 (I2S Audio)：串流播放語音 <- HTTP Server (Port 8000)
             ▲                                │
             │           Wi-Fi 區域網路        │
             ▼                                ▼
[ PC 端 AI 伺服器 (mqtt3.py) ]
  ├── 語音轉文字 (ASR)：faster-whisper
  ├── 大語言模型 (LLM)：LM Studio (本地 Qwen 模型) / OpenAI / Google Gemini
  └── 文字轉語音 (TTS)：Edge-TTS 產生 WAV 音訊並由內建 HTTP 串流服務輸出
```

---

## 目錄結構

```
d:\2026專題製作AI_LLM\
├── Qwen\
│   ├── esp32_Qwen\
│   │   └── esp32_Qwen.ino     # ESP32-S3 核心韌體程式碼
│   ├── mqtt3.py               # PC 端主要 AI 服務端伺服器 (Whisper + LLM + TTS + Socket)
│   └── 安裝軟體與版本.txt       # 開發環境相依紀錄
├── CH341_Driver\              # USB 轉串口驅動程式
├── setup1_All.bat             # 一鍵環境安裝腳本 (Python, LM Studio, Arduino)
├── requirements.txt           # Python 核心依賴清單
├── .gitignore                 # Git 忽略設定
└── README.md                  # 專案總覽文件
```

---

## 軟硬體環境需求

### 1. Arduino IDE 開發環境
- **建議版本**：Arduino IDE 2.3.2+
- **開發板核心**：ESP32 by Espressif Systems
- **已配置函式庫與版本**：
  - `PubSubClient` (v2.8.0)
  - `ArduinoJson` (v7.4.3)
  - `ESP32-audioI2S-master` (v3.4.5)
  - `Adafruit NeoPixel` (v1.15.5)
  - `LovyanGFX` (v1.2.33)

### 2. PC 端 Python 環境
- **Python 版本**：Python 3.11+
- **安裝依賴**：
  ```bash
  pip install -r requirements.txt
  ```

### 3. 本地大語言模型 (LM Studio)
- 啟動 **LM Studio**
- 載入推薦模型（例如：`Qwen2.5-7B-Instruct` 或類似模型）
- 啟動 Local Server（預設埠號 `1234`，URL: `http://127.0.0.1:1234/v1`）

---

## 快速開始

1. **設定 Wi-Fi 與 IP**：
   - 查詢電腦本機 IP（例：`172.20.10.11`）。
   - 修改 `Qwen/esp32_Qwen/esp32_Qwen.ino` 中的 `ssid`、`password` 與 `PC_IP`。
   - 確認 `Qwen/mqtt3.py` 中的 `PC_IP` 與相關設定。
2. **燒錄韌體**：
   - 使用 Arduino IDE 打開 `Qwen/esp32_Qwen/esp32_Qwen.ino`，選擇對應的 ESP32-S3 開發板型號並上傳。
3. **啟動 PC 服務**：
   ```bash
   cd Qwen
   python mqtt3.py
   ```
4. **開始對話**：
   - 按下 ESP32 上的按鍵進行錄音對話。
