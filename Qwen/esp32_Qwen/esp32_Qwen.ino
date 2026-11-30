#include <WiFi.h>
#include <Arduino.h>
#include <driver/i2s_std.h>
#include <LovyanGFX.hpp>
#include <esp_camera.h>
#include <SD_MMC.h>
#include "FS.h"      
#include "Audio.h"   

// ================= 網路設定 =================
const char* ssid = "Your SSID";         
const char* password = "Your Password"; 
const char* PC_IP = "172.20.10.2"; // ★ 請確認這與電腦端的 IP 相同

const uint16_t MIC_PORT = 5002;
const uint16_t TEXT_PORT = 5003;
const uint16_t IMAGE_PORT = 5004;

WiFiClient micClient;
WiFiServer textServer(TEXT_PORT);

Audio audio;

// 麥克風緩衝區記憶體指標
int32_t *i2s_read_buf = nullptr;
int16_t *tx_buf = nullptr;
static i2s_chan_handle_t s_rx_handle = NULL; 

// ================= 硬體腳位定義 =================
#define BUTTON_VIDEO_PIN      0  

#define SD_MMC_CMD 38 
#define SD_MMC_CLK 39 
#define SD_MMC_D0  40 

#define DISPLAY_MOSI_PIN      45
#define DISPLAY_MISO_PIN      -1
#define DISPLAY_CLK_PIN       3
#define DISPLAY_DC_PIN        47
#define DISPLAY_CS_PIN        14
#define DISPLAY_RST_PIN       21

#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 15
#define SIOD_GPIO_NUM 4
#define SIOC_GPIO_NUM 5
#define Y2_GPIO_NUM 11
#define Y3_GPIO_NUM 9
#define Y4_GPIO_NUM 8
#define Y5_GPIO_NUM 10
#define Y6_GPIO_NUM 12
#define Y7_GPIO_NUM 18
#define Y8_GPIO_NUM 17
#define Y9_GPIO_NUM 16
#define VSYNC_GPIO_NUM 6
#define HREF_GPIO_NUM 7
#define PCLK_GPIO_NUM 13

#define I2S_MIC_WS            1
#define I2S_MIC_SCK           2
#define I2S_MIC_SD            42
#define I2S_SPK_DOUT          19 
#define I2S_SPK_BCLK          20 
#define I2S_SPK_LRC           41 

// ================= LovyanGFX =================
class LGFX : public lgfx::LGFX_Device {
    lgfx::Panel_ILI9341 _panel_instance;
    lgfx::Bus_SPI       _bus_instance;
public:
    LGFX(void) {
        {
            auto cfg = _bus_instance.config();
            cfg.spi_host = SPI2_HOST; cfg.spi_mode = 0; cfg.freq_write = 40000000;
            cfg.spi_3wire  = true; cfg.use_lock   = true; cfg.dma_channel = SPI_DMA_CH_AUTO;
            cfg.pin_sclk = DISPLAY_CLK_PIN; cfg.pin_mosi = DISPLAY_MOSI_PIN;
            cfg.pin_miso = DISPLAY_MISO_PIN; cfg.pin_dc   = DISPLAY_DC_PIN;
            _bus_instance.config(cfg); _panel_instance.setBus(&_bus_instance);
        }
        {
            auto cfg = _panel_instance.config();
            cfg.pin_cs = DISPLAY_CS_PIN; cfg.pin_rst = DISPLAY_RST_PIN; cfg.pin_busy = -1;
            cfg.memory_width = 240; cfg.memory_height = 320; cfg.panel_width = 240; cfg.panel_height = 320;
            cfg.offset_x = 0; cfg.offset_y = 0; cfg.offset_rotation = 1; 
            cfg.dummy_read_pixel = 8; cfg.dummy_read_bits = 1; cfg.readable = false;
            cfg.invert = false; cfg.rgb_order = false; cfg.bus_shared = false;
            _panel_instance.config(cfg);
        }
        setPanel(&_panel_instance);
    }
};
LGFX lcd;

void initCamera() {
    camera_config_t config = {0};
    config.ledc_channel = LEDC_CHANNEL_0; config.ledc_timer = LEDC_TIMER_0;
    config.pin_d0 = Y2_GPIO_NUM; config.pin_d1 = Y3_GPIO_NUM; config.pin_d2 = Y4_GPIO_NUM;
    config.pin_d3 = Y5_GPIO_NUM; config.pin_d4 = Y6_GPIO_NUM; config.pin_d5 = Y7_GPIO_NUM;
    config.pin_d6 = Y8_GPIO_NUM; config.pin_d7 = Y9_GPIO_NUM; config.pin_xclk = XCLK_GPIO_NUM;
    config.pin_pclk = PCLK_GPIO_NUM; config.pin_vsync = VSYNC_GPIO_NUM; config.pin_href = HREF_GPIO_NUM;
    config.pin_sccb_sda = SIOD_GPIO_NUM; config.pin_sccb_scl = SIOC_GPIO_NUM;
    config.pin_pwdn = PWDN_GPIO_NUM; config.pin_reset = RESET_GPIO_NUM;
    config.xclk_freq_hz = 20000000; config.pixel_format = PIXFORMAT_JPEG;
    config.frame_size = FRAMESIZE_VGA; config.jpeg_quality = 12; config.fb_count = 1;
    // ★ 明確指定將相機畫面緩衝區放入 PSRAM，空出內部記憶體給 Wi-Fi 與 Audio！
    config.fb_location = CAMERA_FB_IN_PSRAM;
    esp_camera_init(&config);
    sensor_t * s = esp_camera_sensor_get();
    if (s != NULL) s->set_vflip(s, 1);
}

static void i2s_microphone_init(void) {
    i2s_chan_config_t chan_cfg = I2S_CHANNEL_DEFAULT_CONFIG(I2S_NUM_1, I2S_ROLE_MASTER);
    chan_cfg.dma_desc_num = 16; chan_cfg.dma_frame_num = 256;
    i2s_new_channel(&chan_cfg, NULL, &s_rx_handle);
    i2s_std_config_t std_cfg = {
        .clk_cfg = I2S_STD_CLK_DEFAULT_CONFIG(16000),
        .slot_cfg = I2S_STD_PHILIPS_SLOT_DEFAULT_CONFIG(I2S_DATA_BIT_WIDTH_32BIT, I2S_SLOT_MODE_MONO),
        .gpio_cfg = {
            .mclk = I2S_GPIO_UNUSED, .bclk = (gpio_num_t)I2S_MIC_SCK,
            .ws   = (gpio_num_t)I2S_MIC_WS, .dout = I2S_GPIO_UNUSED, .din  = (gpio_num_t)I2S_MIC_SD,
            .invert_flags = { .mclk_inv = false, .bclk_inv = false, .ws_inv = false },
        },
    };
    std_cfg.slot_cfg.slot_mask = I2S_STD_SLOT_LEFT;
    i2s_channel_init_std_mode(s_rx_handle, &std_cfg);
    i2s_channel_enable(s_rx_handle);
}

// ★ 新增通用播放守護函式：利用時間裕度確保網路串流與 SD 卡檔案不會因為瞬間延遲而中斷
void runAudioBlocking() {
    unsigned long startTime = millis();
    // 只要在啟動後的 800ms 內，或是 audio 正在執行中，就持續轉動音訊引擎
    while (audio.isRunning() || (millis() - startTime < 800)) {
        audio.loop();
        if (digitalRead(BUTTON_VIDEO_PIN) == LOW) {
            delay(300); 
            audio.stopSong();
            break;
        }
        vTaskDelay(pdMS_TO_TICKS(2));
    }
    audio.stopSong();
}

void setup() {
    Serial.begin(115200);
    delay(1000);

    // ★ 檢查並啟用 ESP32-S3 的 PSRAM
    if (psramFound()) {
        Serial.printf("[PSRAM] 偵測成功！可用 PSRAM 大小: %d Bytes\n", ESP.getFreePsram());
        i2s_read_buf = (int32_t *)ps_malloc(4096 * 4);
        tx_buf = (int16_t *)ps_malloc(4096 * 2);
    } else {
        Serial.println("[警告] 未偵測到 PSRAM！請在 Arduino IDE 工具選單將 PSRAM 設為 OPI PSRAM！");
        i2s_read_buf = (int32_t *)malloc(4096 * 4);
        tx_buf = (int16_t *)malloc(4096 * 2);
    }

    pinMode(BUTTON_VIDEO_PIN, INPUT_PULLUP);

    lcd.init(); 
    lcd.setRotation(1); 
    lcd.fillScreen(TFT_BLACK);
    lcd.setTextColor(TFT_WHITE, TFT_BLACK); 
    lcd.setFont(&fonts::efontTW_16); 
    lcd.setCursor(0, 10); 
    lcd.println("系統啟動中...\n");

    SD_MMC.setPins(SD_MMC_CLK, SD_MMC_CMD, SD_MMC_D0); 
    if (SD_MMC.begin("/sdcard", true)) {
        Serial.println("[SD] 卡片掛載成功！");
    }

    // Audio 物件若偵測到 PSRAM，底層會自動配置超大容量緩衝區
    audio.setPinout(I2S_SPK_BCLK, I2S_SPK_LRC, I2S_SPK_DOUT); 
    audio.setVolume(20); // ★ 預設開機音量直接調大為 20 (最高 21)
    audio.stopSong();

    i2s_microphone_init();
    initCamera();

    lcd.fillScreen(TFT_BLACK);
    lcd.setCursor(0, 40);
    lcd.println("正在連接 Wi-Fi...");
    
    WiFi.mode(WIFI_STA);
    WiFi.begin(ssid, password);
    while (WiFi.status() != WL_CONNECTED) { delay(500); Serial.print("."); }
    
    // ★ 關鍵：關閉 Wi-Fi 省電睡眠模式，大幅提升音訊串流下載速度與穩定度！
    WiFi.setSleep(false);

    lcd.fillScreen(TFT_BLACK);
    lcd.setCursor(0, 40);
    lcd.println("Wi-Fi 連線成功！");
    lcd.print("IP: ");
    lcd.println(WiFi.localIP().toString());
    lcd.println("\n聆聽喚醒詞 \"小貝\"..."); 

    textServer.begin();
    // ★ 將 readString() 的預設等待時間從 1000ms 縮短為 150ms，讓 ESP32 接收指令反應快 6 倍！
    textServer.setTimeout(150);
    Serial.println("=== 系統就緒 ===");
}

void loop() {
    // 1. 處理 Python 傳來的指令
    WiFiClient textClient = textServer.available();
    if (textClient) {
        textClient.setTimeout(150); // 快速讀取不卡頓
        String req = textClient.readString(); 
        textClient.stop(); // ★ 讀完立刻關閉連線，讓 Python 不用乾等！
        
        req.trim();
        Serial.println("\n[指令接收] " + req);

        if (req.startsWith("[CMD:PLAY:")) {
            int endIdx = req.indexOf(']');
            String file = req.substring(10, endIdx);
            file.trim();
            
            audio.stopSong();
            String path = "/" + file;
            if (audio.connecttoFS(SD_MMC, path.c_str())) {
                Serial.println("[SD] 開始播放音樂: " + path);
                runAudioBlocking();
                Serial.println("[SD] 音樂播放結束");
            } else {
                Serial.println("[錯誤] 無法讀取 SD 卡檔案: " + path);
            }
            
            lcd.fillScreen(TFT_BLACK);
            lcd.setCursor(0, 40);
            lcd.println("聆聽喚醒詞 \"小貝\"...");
        }
        else if (req.startsWith("[CMD:TTS:")) {
            int endIdx = req.indexOf(']');
            String url = req.substring(9, endIdx);
            url.trim();
            
            audio.stopSong();
            Serial.println("[TTS] 連線串流伺服器: " + url);
            
            if (audio.connecttohost(url.c_str())) {
                runAudioBlocking();
                Serial.println("[TTS] 語音播放結束");
            } else {
                Serial.println("[錯誤] 無法連線到 Python HTTP 伺服器！請檢查防火牆！");
            }
            
            lcd.fillScreen(TFT_BLACK);
            lcd.setCursor(0, 40);
            lcd.println("聆聽喚醒詞 \"小貝\"...");
        }
        else if (req.startsWith("[CMD:VOL:")) {
            int endIdx = req.indexOf(']');
            int vol = req.substring(9, endIdx).toInt();
            if (vol > 21) vol = 21; if (vol < 0) vol = 0;
            audio.setVolume(vol);
            Serial.printf("[設定] 音量已調整為: %d\n", vol);
        }
        else if (req.length() > 0) {
            lcd.fillScreen(TFT_BLACK);
            lcd.setCursor(0, 0);
            lcd.print(req);
        }
        return; 
    }

    // 2. 麥克風持續上傳
    if (!micClient.connected()) {
        micClient.connect(PC_IP, MIC_PORT);
    } else {
        size_t bytesRead = 0;
        i2s_channel_read(s_rx_handle, i2s_read_buf, 4096 * 4, &bytesRead, 0); 
        if (bytesRead > 0) {
            size_t samples = bytesRead / 4;
            for (size_t i = 0; i < samples; i++) {
                int32_t sample = i2s_read_buf[i] >> 11;
                if (sample > 32767) sample = 32767;
                if (sample < -32768) sample = -32768;
                tx_buf[i] = (int16_t)sample;
            }
            micClient.write((const uint8_t*)tx_buf, samples * 2);
        }
    }

    // 3. 相機拍照
    static unsigned long lastBtnTime = 0;
    if (digitalRead(BUTTON_VIDEO_PIN) == LOW && (millis() - lastBtnTime > 500)) {
        lcd.fillScreen(TFT_BLACK);
        lcd.setCursor(0, 40);
        lcd.println("拍照與傳送中...");
        
        camera_fb_t *fb = esp_camera_fb_get();
        if (fb) {
            WiFiClient imgClient;
            if (imgClient.connect(PC_IP, IMAGE_PORT)) {
                imgClient.write(fb->buf, fb->len);
                imgClient.stop();
                Serial.println("[相機] 照片傳送成功");
            } else {
                lcd.fillScreen(TFT_BLACK);
                lcd.setCursor(0, 40);
                lcd.println("照片傳送失敗！");
                delay(2000);
            }
            esp_camera_fb_return(fb);
        }
        lcd.fillScreen(TFT_BLACK);
        lcd.setCursor(0, 40);
        lcd.println("聆聽喚醒詞 \"小貝\"...");
        lastBtnTime = millis();
    }
    
    vTaskDelay(pdMS_TO_TICKS(1)); 
}

// ★ 加入底層 Audio 除錯訊息：如果串流失敗，會在 Arduino 序列埠監控視窗印出原因！
void audio_info(const char *info){
    Serial.print("[Audio 資訊] "); 
    Serial.println(info);
}
