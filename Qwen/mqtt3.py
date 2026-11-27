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
import functools
import winsound
import shutil

# ★ 強制將工作目錄鎖定在 Python 腳本所在的資料夾，防止 HTTP 伺服器找不到 response.wav！
BASE_DIR = os.path.dirname(os.path.abspath(__file__))
os.chdir(BASE_DIR)

# 解決 OMP Error #15 衝突
os.environ["KMP_DUPLICATE_LIB_OK"] = "TRUE"

from faster_whisper import WhisperModel
from openai import OpenAI
import edge_tts
import paho.mqtt.client as mqtt

if os.name == 'nt':
    asyncio.set_event_loop_policy(asyncio.WindowsSelectorEventLoopPolicy())

# ================= 網路與伺服器設定 =================
HOST = "0.0.0.0"
PC_IP = "172.20.10.2"    
ESP32_IP = "172.20.10.3"  

MIC_PORT = 5002
TEXT_PORT = 5003       
IMAGE_PORT = 5004      
HTTP_PORT = 8000          
LM_STUDIO_URL = "http://127.0.0.1:1235/v1"

# ★ 用來追蹤 ESP32 是否有成功連進來下載語音的事件鎖
esp32_downloaded_event = threading.Event()

class VerboseHandler(http.server.SimpleHTTPRequestHandler):
    def log_message(self, format, *args):
        print(f"\n[HTTP 伺服器] 🎵 ESP32 正在串流下載語音: {args[0]}")
        if "response.wav" in str(args[0]):
            esp32_downloaded_event.set() # 標記 ESP32 已成功連入下載！

class ThreadingHTTPServer(socketserver.ThreadingMixIn, socketserver.TCPServer):
    allow_reuse_address = True
    daemon_threads = True

def start_http_server():
    handler = functools.partial(VerboseHandler, directory=BASE_DIR)
    with ThreadingHTTPServer(("", HTTP_PORT), handler) as httpd:
        print(f"[HTTP] 語音串流伺服器已啟動於 Port {HTTP_PORT} (目錄: {BASE_DIR})")
        httpd.serve_forever()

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

# 自動尋找系統中的 ffmpeg，若找不到則嘗試備用路徑
FFMPEG_PATH = shutil.which("ffmpeg") or r"C:\ffmpeg\bin\ffmpeg.exe" 

# ================= 讀取本地播放清單 =================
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
    print("\n[提示] 使用預設歌單:")

for wav_file, name in playlist_dict.items():
    playlist_prompt += f"- {name} (對應檔名: {wav_file})\n"
print(playlist_prompt)

# ================= 本機 LM Studio 與系統提示詞設定 =================
print(f"正在設定本機 LM Studio 連線 ({LM_STUDIO_URL})...")
llm_client = OpenAI(base_url=LM_STUDIO_URL, api_key="lm-studio")

SYSTEM_PROMPT = f"""你是一個友善、俏皮的繁體中文 AI 語音助理「小貝」，講話無厘頭，愛開玩笑。請用一兩句簡短、自然的口語回答使用者，並在句尾加上「唯一一個」對應的隱藏指令。請勿使用 Markdown、表格或表情符號。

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

# ================= TTS 與 ESP32 串流發聲功能 =================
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
    if os.path.exists(TTS_WAV): 
        try: os.remove(TTS_WAV)
        except: pass
    if not FFMPEG_PATH or not os.path.exists(FFMPEG_PATH):
        print(f"[錯誤] 找不到 ffmpeg！嘗試路徑: {FFMPEG_PATH}")
        return False
    cmd = [FFMPEG_PATH, "-y", "-i", TTS_MP3, "-ar", "16000", "-ac", "1", "-c:a", "pcm_s16le", TTS_WAV]
    try:
        res = subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
        return res.returncode == 0
    except Exception as e:
        print(f"[錯誤] 轉檔失敗: {e}")
        return False

def send_text_to_esp32(text):
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(5)
            s.connect((ESP32_IP, TEXT_PORT))
            s.sendall(text.encode('utf-8'))
    except Exception as e:
        print(f"\n[網路錯誤] 無法傳送指令到 ESP32 ({ESP32_IP}): {e}")

def get_wav_duration(filename):
    try:
        with wave.open(filename, 'r') as w:
            return w.getnframes() / float(w.getframerate())
    except:
        return 3.0

# ★ 優先讓 ESP32 串流播放語音；若被 Windows 防火牆阻擋則自動提示並改由電腦發聲！
def speak_on_esp32_and_wait(clean_answer):
    if not clean_answer:
        return
    
    # 1. 先將文字顯示在 ESP32 螢幕上
    send_text_to_esp32(clean_answer)
    
    # 2. 產生語音檔 (這段期間剛好讓 ESP32 畫完螢幕字幕)
    if create_tts_with_retry(clean_answer) and convert_to_wav():
        esp32_downloaded_event.clear()
        
        # 加上時間戳記避免快取，發送串流網址給 ESP32
        url = f"http://{PC_IP}:{HTTP_PORT}/{TTS_WAV}"
        print(f"[系統] 傳送串流指令給 ESP32: {url}")
        send_text_to_esp32(f"[CMD:TTS:{url}]")
        
        duration = get_wav_duration(TTS_WAV)
        
        # 等待最多 2.5 秒，看 ESP32 有沒有連進 HTTP 伺服器下載 response.wav
        if esp32_downloaded_event.wait(timeout=2.5):
            print(f"🔊 [ESP32 喇叭] 正在播放語音 (預計 {duration:.1f} 秒)...")
            time.sleep(duration + 1.2) # 等待 ESP32 播完語音並回到待機狀態
            print("✅ [ESP32 喇叭] 語音播放完畢！")
        else:
            print("\n⚠️ [防火牆攔截警告] ESP32 無法連入電腦的 Port 8000 下載語音！")
            print("👉 自動切換為電腦本機喇叭代播 response.wav...")
            winsound.PlaySound(TTS_WAV, winsound.SND_FILENAME)
            time.sleep(0.5)

# ================= 系統主迴圈 =================
mic_server = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
mic_server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
mic_server.bind((HOST, MIC_PORT))
mic_server.listen(1)

print("\n==================================================")
print("  AI 語音助理 (ESP32-S3 PSRAM 串流終極版)")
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
                
                match_light = re.search(r'\[LIGHT:(ON|OFF)\]', answer)
                match_play = re.search(r'\[PLAY:(.+?)\]', answer)
                match_vol = re.search(r'\[VOL:(\d+)\]', answer)
                
                clean_answer = re.sub(r'\[(PLAY|VOL|LIGHT):.*?\]', '', answer).strip()
                
                # 1. 開關燈任務：先發送 MQTT，再由 ESP32 播放 response.wav
                if match_light:
                    action = match_light.group(1)
                    try:
                        mqtt_client.publish(MQTT_TOPIC, action)
                        print(f"\n⚡ [MQTT] 已優先發送電燈指令: {action} 至 {MQTT_TOPIC}")
                    except Exception as e:
                        print(f"\n[MQTT] 傳送指令失敗: {e}")

                # 2. 播放歌曲任務：先等 ESP32 播完 response.wav，再播放 SD 卡音樂
                if music_file := (match_play.group(1) if match_play else None):
                    music_file = music_file.strip()
                    song_name = playlist_dict.get(music_file, music_file)
                    
                    speak_on_esp32_and_wait(clean_answer)
                    
                    print(f"🎵 [執行任務] 啟動 ESP32 播放音樂: {music_file} ({song_name})")
                    send_text_to_esp32(f"🎵 正在準備播放:\n{song_name}\n\n[按 BOOT 鍵可停止]")
                    time.sleep(0.5)
                    send_text_to_esp32(f"[CMD:PLAY:{music_file}]")
                    
                # 3. 音量任務：先等 ESP32 播完 response.wav，再調整音量
                elif match_vol:
                    vol_level = match_vol.group(1)
                    
                    speak_on_esp32_and_wait(clean_answer)
                    
                    print(f"🔊 [執行任務] 啟動 ESP32 音量調整: {vol_level}")
                    send_text_to_esp32(f"🔊 音量已調整為: {vol_level}")
                    time.sleep(0.5)
                    send_text_to_esp32(f"[CMD:VOL:{vol_level}]")
                    time.sleep(1.5)
                    send_text_to_esp32(f"聆聽喚醒詞 \"{WAKE_WORD}\"...")
                    
                # 4. 一般聊天或開關燈後續發聲
                else:
                    speak_on_esp32_and_wait(clean_answer)
                    send_text_to_esp32(f"聆聽喚醒詞 \"{WAKE_WORD}\"...")

            except Exception as e:
                print("\n錯誤:", e)
                send_text_to_esp32("系統發生錯誤")
                speak_on_esp32_and_wait("抱歉，系統發生了一點錯誤。")
                send_text_to_esp32(f"聆聽喚醒詞 \"{WAKE_WORD}\"...")
            
            microphone.clear()

    except KeyboardInterrupt:
        print("\n系統停止。")
        break
    finally:
        if connection: connection.close()

mic_server.close()
mqtt_client.loop_stop()