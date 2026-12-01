// Camera and microSD pins, chosen with a -D flag in platformio.ini.
// To support another board, add a block with its pin numbers.
//
// The microSD card is wired one of two ways:
//   SD_USE_SD_MMC  - the SD_MMC interface (1-bit): SD_CLK_PIN, SD_CMD_PIN, SD_D0_PIN
//   SD_USE_SPI     - plain SPI: SD_SCK_PIN, SD_MISO_PIN, SD_MOSI_PIN, SD_CS_PIN
#pragma once

#if defined(CAMERA_MODEL_DFROBOT_DFR1154)
// DFRobot ESP32-S3 AI Camera. Pins from DFRobot's own examples
// (github.com/DFRobot/DFR1154_Examples: "5.3 CameraWebServer" for the camera,
// "6.9 Timed camera" for the microSD card, which uses SD.begin(10) on the
// ESP32-S3's default SPI pins).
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
// microSD over SPI
#define SD_USE_SPI
#define SD_SCK_PIN 12
#define SD_MISO_PIN 13
#define SD_MOSI_PIN 11
#define SD_CS_PIN 10

#elif defined(CAMERA_MODEL_ESP32S3_EYE)
// Most generic "ESP32-S3 CAM" boards (ESP32-S3-WROOM N8R8 + OV3660/OV2640 +
// microSD, like the Freenove kit) use the ESP32-S3-EYE layout. If the camera
// fails to start, compare these numbers with your board's pinout sheet.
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
// microSD in 1-bit SD_MMC mode
#define SD_USE_SD_MMC
#define SD_CLK_PIN 39
#define SD_CMD_PIN 38
#define SD_D0_PIN 40

#else
#error "Choose a board in platformio.ini, e.g. -DCAMERA_MODEL_DFROBOT_DFR1154 or -DCAMERA_MODEL_ESP32S3_EYE"
#endif
