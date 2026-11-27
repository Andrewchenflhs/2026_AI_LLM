import socket
import wave
import os
import re
import asyncio
import subprocess
import threading
import time
import http.server
import socketserver
import winsound
import shutil  # ★ Python 內建音效模組，直接由電腦精準播放 WAV 並等待結束

# 解決 OMP Error #15 衝突
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

from faster_whisper import WhisperModel
from openai import OpenAI
import edge_tts
import paho.mqtt.client as mqtt

# 解決 Windows 下 asyncio 與 Edge-TTS 造成的死結卡死問題
if os.name == 'nt':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# ================= 網路與伺服器設定 =================
HOST = "0.0.0.0"
PC_IP = "172.20.10.11"    
ESP32_IP = "172.20.10.4"  

MIC_PORT = 5002
TEXT_PORT = 5003       
IMAGE_PORT = 5004      
HTTP_PORT = 8000          
LM_STUDIO_URL = "http://127.0.0.1:1234/v1"

# 啟動背景 HTTP 伺服器 (保留給 ESP32 串流備用)
class VerboseHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"\n[HTTP 伺服器] 🎵 ESP32 正在下載語音: {args[0]}")

def start_http_server():
    try:
        socketserver.TCPServer.allow_reuse_address = True
        with socketserver.TCPServer(("", HTTP_PORT), VerboseHandler) as httpd:
            httpd.serve_forever()
    except Exception as e:
        pass

threading.Thread(target=start_http_server, daemon=True).start()

# ================= MQTT 設定 =================
MQTT_BROKER = "mqttgo.io"
MQTT_PORT = 1883
MQTT_TOPIC = "Andrew/relay"

mqtt_client = mqtt.Client()
try:
    mqtt_client.connect(MQTT_BROKER, MQTT_PORT, 60)
    mqtt_client.loop_start()
    print(f"[MQTT] 成功連線至 {MQTT_BROKER}")
except Exception as e:
    print(f"[MQTT] 連線失敗: {e}")

# ================= 音訊與喚醒設定 =================
SAMPLE_RATE = 16000
CHANNELS = 1
SAMPLE_WIDTH = 2
WAKE_SECONDS = 2
COMMAND_SECONDS = 5 
WAKE_BYTES = SAMPLE_RATE * SAMPLE_WIDTH * WAKE_SECONDS
COMMAND_BYTES = SAMPLE_RATE * SAMPLE_WIDTH * COMMAND_SECONDS
WAKE_WORD = "小貝"

VALID_WAKE_WORDS = [
    "小杯","小背","小愛", "小貝", "小矮", "Chào ai", "So I", "Bye.",
    "小黑","小案","曉愛", "筱愛", "筱艾", "小孩", "曉還", "xiao ai", "xiaoai"
]

WAKE_FILE = "wake_chunk.wav"
COMMAND_FILE = "command.wav"
TTS_MP3 = "response.mp3"
TTS_WAV = "response.wav"
LATEST_PHOTO = "latest_photo.jpg"
has_new_photo = False

FFMPEG_PATH = shutil.which("ffmpeg") or r"C:\ffmpeg\bin\ffmpeg.exe" 

# ================= 讀取本地播放清單 =================
# 預設內建歌單（若同目錄有 playlist.txt 則會自動載入覆蓋）
playlist_dict = {
    "track01.mp3": "晴天",
    "track02.wav": "洋蔥",
    "track03.wav": "動物派對",
    "track04.wav": "洋蔥",
    "track08.mp3": "小幸運"
}
playlist_prompt = ""

if os.path.exists("playlist.txt"):
    playlist_dict.clear()
    with open("playlist.txt", "r", encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if "=" in line:
                wav_file, name = line.split("=", 1)
                playlist_dict[wav_file.strip()] = name.strip()
    print("\n[系統] 已從 playlist.txt 載入本地歌單:")
else:
    print("\n[提示] 當前目錄無 playlist.txt，使用預設歌單:")

for wav_file, name in playlist_dict.items():
    playlist_prompt += f"- {name} (對應檔名: {wav_file})\n"
print(playlist_prompt)

# ================= 本機 LM Studio 與系統提示詞設定 =================
print(f"正在設定本機 LM Studio 連線 ({LM_STUDIO_URL})...")
llm_client = OpenAI(base_url=LM_STUDIO_URL, api_key="lm-studio")

SYSTEM_PROMPT = f"""你是一個友善、活潑的繁體中文 AI 語音助理「小貝」。請用一兩句簡短、自然的口語回答使用者，並在句尾加上「唯一一個」對應的隱藏指令。請勿使用 Markdown、表格或表情符號。

【實體記憶卡歌單】
{playlist_prompt}

【嚴格規則】
1. 每次回答最多只能加「一個」指令標籤！沒有提到的功能絕對禁止加上標籤！
2. 使用者說的歌名如果有同音錯別字、少字或發音相近（例如：動物派->動物派對、薄天/情天->晴天、養臭->洋蔥），請自動聯想並直接播放歌單中最接近的歌，不要反問！
3. 點歌在句尾加 [PLAY:對應檔名]
4. 調音量(範圍 0 到 21，最大 21)在句尾加 [VOL:數字]
5. 開燈在句尾加 [LIGHT:ON]，關燈加 [LIGHT:OFF]
6. 普通日常聊天或問問題，直接回答即可，句尾「絕對不要」加任何標籤。

【回答標準範例】
使用者：打開電燈
助理：沒問題，馬上幫你把電燈打開！[LIGHT:ON]

使用者：把燈關掉
助理：好的，電燈已經關閉囉！[LIGHT:OFF]

使用者：我要聽動物派
助理：好喔，馬上為你播放動物派對！[PLAY:track03.wav]

使用者：聲音太小了調到20
助理：收到，馬上幫你把音量調到20！[VOL:20]

使用者：你好嗎
助理：我超好的呀！隨時準備幫你放音樂跟開關燈喔！
"""

chat_history = [
    {"role": "system", "content": SYSTEM_PROMPT}
]

print("\n正在載入 Whisper 語音辨識模型...")
whisper_model = WhisperModel("base", device="cpu", compute_type="int8")
print("Whisper 載入完成！")

# ================= 影像接收伺服器 =================
def image_server_task():
    global has_new_photo
    img_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    img_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    img_server.bind((HOST, IMAGE_PORT))
    img_server.listen(1)
    
    while True:
        try:
            conn, addr = img_server.accept()
            print("\n[相機] 正在接收照片...")
            img_data = bytearray()
            while True:
                chunk = conn.recv(4096)
                if not chunk: break
                img_data.extend(chunk)
            conn.close()
            
            if len(img_data) > 0:
                with open(LATEST_PHOTO, "wb") as f: f.write(img_data)
                has_new_photo = True
                print("[相機] 照片已儲存！")
                send_text_to_esp32("照片接收成功！")
        except Exception as e:
            print(f"[相機] 影像接收錯誤: {e}")

threading.Thread(target=image_server_task, daemon=True).start()

# ================= 麥克風串流類別 =================
class MicrophoneStream:
    def __init__(self, connection):
        self.connection = connection
        self.buffer = bytearray()
        self.lock = threading.Lock()
        self.condition = threading.Condition(self.lock)
        self.running = True
        self.thread = threading.Thread(target=self._reader, daemon=True)
        self.thread.start()

    def _reader(self):
        try:
            while self.running:
                data = self.connection.recv(4096)
                if not data: break
                with self.condition:
                    self.buffer.extend(data)
                    max_buffer = SAMPLE_RATE * SAMPLE_WIDTH * 10
                    if len(self.buffer) > max_buffer:
                        del self.buffer[:len(self.buffer) - max_buffer]
                    self.condition.notify_all()
        except Exception as e:
            pass
        finally:
            self.running = False
            with self.condition: self.condition.notify_all()

    def clear(self):
        with self.condition: self.buffer.clear()

    def get_audio(self, required_bytes):
        with self.condition:
            while len(self.buffer) < required_bytes and self.running:
                self.condition.wait(timeout=1)
            if len(self.buffer) < required_bytes: return None
            audio = bytes(self.buffer[:required_bytes])
            del self.buffer[:required_bytes]
            return audio

def save_wav(pcm_data, filename):
    with wave.open(filename, "wb") as wav:
        wav.setnchannels(CHANNELS)
        wav.setsampwidth(SAMPLE_WIDTH)
        wav.setframerate(SAMPLE_RATE)
        wav.writeframes(pcm_data)

def transcribe(filename):
    segments, _ = whisper_model.transcribe(
        filename, 
        language="zh", 
        initial_prompt="小貝、播放、打開電燈、關閉電燈、音量", 
        beam_size=5, 
        vad_filter=True,
        vad_parameters=dict(min_silence_duration_ms=500)
    )
    return "".join([s.text for s in segments]).strip()

def ask_local_llm(question):
    global has_new_photo, chat_history
    if has_new_photo:
        has_new_photo = False
        
    chat_history.append({"role": "user", "content": question})
    
    response = llm_client.chat.completions.create(
        model="local-model",
        messages=chat_history,
        temperature=0.2,
        max_tokens=100
    )
    
    answer = response.choices[0].message.content.strip()
    chat_history.append({"role": "assistant", "content": answer})
    
    if len(chat_history) > 7:
        chat_history = [chat_history[0]] + chat_history[-6:]
        
    return answer

# ================= TTS 與本機發聲功能 =================
async def generate_tts(text, filename):
    communicate = edge_tts.Communicate(text, "zh-TW-HsiaoChenNeural")
    await communicate.save(filename)

def create_tts_with_retry(text):
    print("\n[系統] 準備產生 TTS 語音...")
    for attempt in range(1, 4):
        try:
            print(f"產生語音中... 嘗試 {attempt}/3")
            asyncio.run(generate_tts(text, TTS_MP3))
            print("TTS 語音產生成功！")
            return True
        except Exception as e:
            print(f"TTS 嘗試失敗: {e}")
            time.sleep(1)
    return False

def convert_to_wav():
    if os.path.exists(TTS_WAV): os.remove(TTS_WAV)
    cmd = [FFMPEG_PATH, "-y", "-i", TTS_MP3, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", TTS_WAV]
    res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    return res.returncode == 0

def send_text_to_esp32(text):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect((ESP32_IP, TEXT_PORT))
            s.sendall(text.encode('utf-8'))
    except Exception as e:
        print(f"\n[網路錯誤] 無法傳送指令到 ESP32 ({ESP32_IP}): {e}")

# ★ 核心修改：直接播放電腦本機的 response.wav，並精準等待播放完畢才往下執行任務！
def speak_answer_blocking(answer):
    if not answer:
        return
    if create_tts_with_retry(answer):
        if convert_to_wav():
            print("🔊 [播放語音] 正在播放本機 response.wav...")
            # SND_FILENAME (不含 SND_ASYNC) 會自動暫停程式，直到整段語音播放結束！
            winsound.PlaySound(TTS_WAV, winsound.SND_FILENAME)
            print("✅ [播放語音] response.wav 播放完畢！")
        else:
            print("[錯誤] FFmpeg 轉檔失敗！")
    else:
        print("[錯誤] 無法產生語音檔案！")

# ================= 系統主迴圈 =================
mic_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
mic_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
mic_server.bind((HOST, MIC_PORT))
mic_server.listen(1)

print("\n==================================================")
print("  AI 語音助理 (本機發聲 + 任務時序精準控制版)")
print("==================================================")

while True:
    print("\n正在等待 ESP32 連線...")
    connection = None
    try:
        connection, address = mic_server.accept()
        connection.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        
        ESP32_IP = address[0]
        PC_IP = connection.getsockname()[0]
        print(f"\n✅ ESP32 麥克風已連線！")
        print(f"👉 電腦端 IP        : {PC_IP}")
        print(f"👉 ESP32 IP         : {ESP32_IP}")
        
        microphone = MicrophoneStream(connection)
        microphone.clear()

        while True:
            print(f'\n正在聆聽喚醒詞 "{WAKE_WORD}"... (請隨時開口)')
            
            wake_audio = microphone.get_audio(WAKE_BYTES)
            if not wake_audio: 
                print("\n[系統] 麥克風連線已斷開，準備重新連線...")
                break 

            save_wav(wake_audio, WAKE_FILE)
            wake_text = transcribe(WAKE_FILE)
            
            if wake_text.strip():
                print(f"[語音除錯] 辨識結果: {wake_text}")
            
            clean_text = re.sub(r'[^\w\s]', '', wake_text.lower()).replace(" ", "")
            
            is_awake = False
            for w in VALID_WAKE_WORDS:
                clean_w = re.sub(r'[^\w\s]', '', w.lower()).replace(" ", "")
                if clean_w in clean_text:
                    is_awake = True
                    break
                    
            if not is_awake: 
                continue

            print("\n[偵測到喚醒詞] 系統已喚醒！")
            send_text_to_esp32("我在聽，請說...")
            
            microphone.clear()
            command_audio = bytearray()
            cmd_one_sec_bytes = COMMAND_BYTES // COMMAND_SECONDS
            
            print("錄製指令中: ", end="", flush=True)
            for i in range(COMMAND_SECONDS, 0, -1):
                print(f"{i}...", end=" ", flush=True)
                chunk = microphone.get_audio(cmd_one_sec_bytes)
                if not chunk:
                    break
                command_audio.extend(chunk)
                
            if len(command_audio) < COMMAND_BYTES:
                break
                
            print("0 (結束錄製)")
            command_audio = bytes(command_audio)

            save_wav(command_audio, COMMAND_FILE)
            command_text = transcribe(COMMAND_FILE)
            print("您說:", command_text)
            if not command_text:
                microphone.clear()
                continue

            print("\n正在詢問本機 AI 模型...")
            send_text_to_esp32("思考中...")
            think_send_time = time.time()
            
            try:
                answer = ask_local_llm(command_text)
                cost_t = time.time() - think_send_time
                print(f"\n[本機 AI 回覆 ({cost_t:.2f}秒)]: {answer}")
                
                # 確保 ESP32 已經完成上一次「思考中...」的 1 秒讀取超時
                if cost_t < 1.2:
                    time.sleep(1.2 - cost_t)
                    
                # 解析各類指令標籤
                match_light = re.search(r'\[LIGHT:(ON|OFF)\]', answer)
                match_play = re.search(r'\[PLAY:(.+?)\]', answer)
                match_vol = re.search(r'\[VOL:(\d+)\]', answer)
                
                # 清除所有隱藏標籤，留下乾淨的回覆文字
                clean_answer = re.sub(r'\[(PLAY|VOL|LIGHT):.*?\]', '', answer).strip()
                
                # =========================================================================
                # ★ 流程 1：開關燈 MQTT 任務 -> 【先發送 MQTT 指令】，再播放 response.wav
                # =========================================================================
                if match_light:
                    action = match_light.group(1)
                    try:
                        mqtt_client.publish(MQTT_TOPIC, action)
                        print(f"\n⚡ [MQTT] 已優先發送電燈指令: {action} 至 {MQTT_TOPIC}")
                    except Exception as e:
                        print(f"\n[MQTT] 傳送指令失敗: {e}")

                # =========================================================================
                # ★ 流程 2：播放歌曲任務 -> 【先播放完 response.wav】，結束後再執行播歌任務
                # =========================================================================
                if music_file := (match_play.group(1) if match_play else None):
                    music_file = music_file.strip()
                    song_name = playlist_dict.get(music_file, music_file)
                    
                    # 1. 先在 ESP32 螢幕顯示回覆字幕，並於本機播放 response.wav (等待播完)
                    if clean_answer:
                        send_text_to_esp32(clean_answer)
                        speak_answer_blocking(clean_answer)
                    
                    # 2. response.wav 播放結束後，才開始執行 ESP32 播放音樂任務！
                    print(f"🎵 [執行任務] 啟動 ESP32 播放音樂: {music_file} ({song_name})")
                    send_text_to_esp32(f"🎵 正在準備播放:\n{song_name}\n\n[按 BOOT 鍵可停止]")
                    time.sleep(1.5) # 預留 1.5 秒讓 ESP32 畫完歌名畫面，避免指令黏在一起
                    send_text_to_esp32(f"[CMD:PLAY:{music_file}]")
                    
                # =========================================================================
                # ★ 流程 3：調整音量任務 -> 【先播放完 response.wav】，結束後再執行音量任務
                # =========================================================================
                elif match_vol:
                    vol_level = match_vol.group(1)
                    
                    if clean_answer:
                        send_text_to_esp32(clean_answer)
                        speak_answer_blocking(clean_answer)
                    
                    print(f"🔊 [執行任務] 啟動 ESP32 音量調整: {vol_level}")
                    send_text_to_esp32(f"🔊 音量已調整為: {vol_level}")
                    time.sleep(1.5)
                    send_text_to_esp32(f"[CMD:VOL:{vol_level}]")
                    time.sleep(2.0)
                    send_text_to_esp32(f"聆聽喚醒詞 \"{WAKE_WORD}\"...")
                    
                # =========================================================================
                # ★ 流程 4：開關燈後續發聲 / 一般聊天 -> 播放 response.wav
                # =========================================================================
                else:
                    if clean_answer:
                        send_text_to_esp32(clean_answer)
                        speak_answer_blocking(clean_answer)
                    time.sleep(1.0)
                    send_text_to_esp32(f"聆聽喚醒詞 \"{WAKE_WORD}\"...")

            except Exception as e:
                print("\n錯誤:", e)
                send_text_to_esp32("系統發生錯誤\n請看電腦端訊息")
                speak_answer_blocking("抱歉，系統發生了一點錯誤。")
                time.sleep(1.5)
                send_text_to_esp32(f"聆聽喚醒詞 \"{WAKE_WORD}\"...")
            
            # 清空在播放語音期間麥克風錄到的環境音，避免自己觸發自己
            microphone.clear()

    except KeyboardInterrupt:
        print("\n系統停止。")
        break
    finally:
        if connection: connection.close()

mic_server.close()
mqtt_client.loop_stop()