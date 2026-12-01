// Pins for each supported board, chosen with a -D flag in platformio.ini.
// -1 means the board doesn't have that part.
#pragma once

#if defined(BOARD_DFROBOT_DFR1154)
// DFRobot ESP32-S3 AI Camera. Camera pins from DFRobot's own example
// (github.com/DFRobot/DFR1154_Examples, "5.3 CameraWebServer"); speaker pins
// from "5.2 Recording & Playback" (i2s.setPins(45, 46, 42)); LED, IR and BOOT
// from the DFRobot wiki.
#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 5
#define SIOD_GPIO_NUM 8
#define SIOC_GPIO_NUM 9
#define Y9_GPIO_NUM 4
#define Y8_GPIO_NUM 6
#define Y7_GPIO_NUM 7
#define Y6_GPIO_NUM 14
#define Y5_GPIO_NUM 17
#define Y4_GPIO_NUM 21
#define Y3_GPIO_NUM 18
#define Y2_GPIO_NUM 16
#define VSYNC_GPIO_NUM 1
#define HREF_GPIO_NUM 2
#define PCLK_GPIO_NUM 15

#define SPK_BCLK_PIN 45   // MAX98357 I2S amplifier
#define SPK_LRCLK_PIN 46
#define SPK_DOUT_PIN 42
#define STATUS_LED_PIN 3  // on while counting
#define IR_LED_PIN 47     // infrared lights, for counting in the dark
#define BUTTON_PIN 0      // BOOT button

#elif defined(BOARD_ESP32S3_EYE)
// Generic ESP32-S3 CAM (same layout as ../esp32s3/src/board_pins.h).
#define PWDN_GPIO_NUM -1
#define RESET_GPIO_NUM -1
#define XCLK_GPIO_NUM 15
#define SIOD_GPIO_NUM 4
#define SIOC_GPIO_NUM 5
#define Y9_GPIO_NUM 16
#define Y8_GPIO_NUM 17
#define Y7_GPIO_NUM 18
#define Y6_GPIO_NUM 12
#define Y5_GPIO_NUM 10
#define Y4_GPIO_NUM 8
#define Y3_GPIO_NUM 9
#define Y2_GPIO_NUM 11
#define VSYNC_GPIO_NUM 6
#define HREF_GPIO_NUM 7
#define PCLK_GPIO_NUM 13

// No speaker on this board. To add one, wire a MAX98357 to three free GPIOs
// and put their numbers here.
#define SPK_BCLK_PIN -1
#define SPK_LRCLK_PIN -1
#define SPK_DOUT_PIN -1
#define STATUS_LED_PIN -1
#define IR_LED_PIN -1
#define BUTTON_PIN 0

#else
#error "Choose a board in platformio.ini, e.g. -DBOARD_DFROBOT_DFR1154"
#endif
