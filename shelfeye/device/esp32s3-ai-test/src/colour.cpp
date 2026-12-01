// Colour counting with Espressif's ESP-DL ColorDetector.
#include "counters.h"

#include "color_detector.hpp"

namespace colour {

static ColorDetector* detector = nullptr;
static bool haveColour = false;
static const int MIN_PATCH = 64;  // pixels in the detector's 160x120 image

static void ensure() {
  if (detector) return;
  detector = new ColorDetector();
  detector->set_detection_shape({120, 160, 1});  // work at half size: faster, less noise
  detector->set_color_thresh_offset({10, 60, 60});  // how far hue/saturation/brightness may stray
}

bool learn(camera_fb_t* fb) {
  if (!fb || fb->format != PIXFORMAT_RGB565) return false;
  ensure();
  const int w = fb->width, h = fb->height;
  // A 40x40 square in the middle of the picture: [left, top, right, bottom]
  std::vector<int> box = {w / 2 - 20, h / 2 - 20, w / 2 + 20, h / 2 + 20};
  detector->clear_color();
  detector->register_color((uint16_t*)fb->buf, {h, w, 3}, box, MIN_PATCH, "target");
  haveColour = detector->get_registered_colors_num() > 0;
  if (haveColour) {
    std::vector<uint8_t> t = detector->get_registered_colors()[0].color_thresh;
    Serial.print("  learned colour range (HSV min/max):");
    for (uint8_t v : t) Serial.printf(" %d", v);
    Serial.println();
  }
  return haveColour;
}

bool learned() { return haveColour; }

int count(camera_fb_t* fb, std::vector<Box>& boxes) {
  if (!haveColour || !fb || fb->format != PIXFORMAT_RGB565) return -1;
  std::vector<std::vector<color_detect_result_t>>& results =
      detector->detect((uint16_t*)fb->buf, {(int)fb->height, (int)fb->width, 3});
  if (results.empty()) return 0;
  int i = 0;
  for (const auto& r : results[0]) {
    Serial.printf("  patch %d: area %d, box (%d,%d)-(%d,%d)\n", ++i, r.area, r.box[0], r.box[1], r.box[2], r.box[3]);
    boxes.push_back({r.box[0], r.box[1], r.box[2], r.box[3], 1});
  }
  return (int)results[0].size();
}

}  // namespace colour
