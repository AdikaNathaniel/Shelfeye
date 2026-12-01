#include "cam.h"

#include <Arduino.h>
#include <esp_log.h>
#include <freertos/FreeRTOS.h>
#include <freertos/semphr.h>

#include "board_pins.h"

namespace cam {

static char name[24] = "unknown";
static SemaphoreHandle_t lock = nullptr;  // one user of the frame buffer at a time
static volatile bool ready = false;      // the live view may ask before the camera has started

bool begin() {
  lock = xSemaphoreCreateMutex();
  // The driver's log task has a tiny stack and dropped-frame warnings are normal.
  esp_log_level_set("cam_hal", ESP_LOG_NONE);
  esp_log_level_set("camera", ESP_LOG_ERROR);

  camera_config_t c = {};
  c.pin_pwdn = PWDN_GPIO_NUM;
  c.pin_reset = RESET_GPIO_NUM;
  c.pin_xclk = XCLK_GPIO_NUM;
  c.pin_sccb_sda = SIOD_GPIO_NUM;
  c.pin_sccb_scl = SIOC_GPIO_NUM;
  c.pin_d7 = Y9_GPIO_NUM;
  c.pin_d6 = Y8_GPIO_NUM;
  c.pin_d5 = Y7_GPIO_NUM;
  c.pin_d4 = Y6_GPIO_NUM;
  c.pin_d3 = Y5_GPIO_NUM;
  c.pin_d2 = Y4_GPIO_NUM;
  c.pin_d1 = Y3_GPIO_NUM;
  c.pin_d0 = Y2_GPIO_NUM;
  c.pin_vsync = VSYNC_GPIO_NUM;
  c.pin_href = HREF_GPIO_NUM;
  c.pin_pclk = PCLK_GPIO_NUM;
  c.xclk_freq_hz = 10000000;  // raw frames: a slower clock lets PSRAM keep up (GC2145 needs it)
  c.ledc_timer = LEDC_TIMER_0;
  c.ledc_channel = LEDC_CHANNEL_0;
  c.pixel_format = PIXFORMAT_RGB565;  // both the OV3660 and the GC2145 support this
  c.frame_size = FRAMESIZE_QVGA;      // 320x240: what the face model was trained around
  c.fb_count = 1;
  c.fb_location = CAMERA_FB_IN_PSRAM;
  c.grab_mode = CAMERA_GRAB_WHEN_EMPTY;

  esp_err_t err = esp_camera_init(&c);
  if (err != ESP_OK) {
    Serial.printf("Camera init failed: 0x%x (check the pins in src/board_pins.h)\n", err);
    return false;
  }
  sensor_t* s = esp_camera_sensor_get();
  camera_sensor_info_t* info = esp_camera_sensor_get_info(&s->id);
  if (info) strlcpy(name, info->name, sizeof(name));

  // The first frames come while exposure and white balance are still adjusting.
  delay(500);
  for (int i = 0; i < 5; i++) {
    camera_fb_t* fb = esp_camera_fb_get();
    if (fb) esp_camera_fb_return(fb);
    delay(100);
  }
  ready = true;
  return true;
}

const char* sensorName() { return name; }

camera_fb_t* grab(bool fresh) {
  if (!lock || !ready) return nullptr;  // not started (yet), or it failed to start
  if (xSemaphoreTake(lock, pdMS_TO_TICKS(5000)) != pdTRUE) return nullptr;
  if (fresh) {
    camera_fb_t* stale = esp_camera_fb_get();
    if (stale) esp_camera_fb_return(stale);
  }
  camera_fb_t* fb = esp_camera_fb_get();
  if (!fb) xSemaphoreGive(lock);
  return fb;
}

void release(camera_fb_t* fb) {
  if (!fb) return;
  esp_camera_fb_return(fb);
  xSemaphoreGive(lock);
}

void lockExposure(bool lock) {
  sensor_t* s = esp_camera_sensor_get();
  if (!s) return;
  // Not every sensor driver has every setting.
  if (s->set_exposure_ctrl) s->set_exposure_ctrl(s, lock ? 0 : 1);
  if (s->set_gain_ctrl) s->set_gain_ctrl(s, lock ? 0 : 1);
  if (s->set_whitebal) s->set_whitebal(s, lock ? 0 : 1);
}

}  // namespace cam
