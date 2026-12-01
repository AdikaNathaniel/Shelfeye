// Face counting with Espressif's ESP-DL models, which ship inside Arduino-ESP32 2.x.
// Same two-stage setup as Espressif's CameraWebServer example: a fast model
// proposes candidates, a second one confirms them.
#include "counters.h"

#include "human_face_detect_mnp01.hpp"
#include "human_face_detect_msr01.hpp"

namespace faces {

static HumanFaceDetectMSR01* stage1 = nullptr;
static HumanFaceDetectMNP01* stage2 = nullptr;

int count(camera_fb_t* fb, std::vector<Box>& boxes) {
  if (!fb || fb->format != PIXFORMAT_RGB565) return -1;
  if (!stage1) {
    // score threshold, overlap threshold, max boxes, resize
    stage1 = new HumanFaceDetectMSR01(0.1F, 0.5F, 20, 0.2F);
    stage2 = new HumanFaceDetectMNP01(0.5F, 0.3F, 20);
  }
  std::vector<int> shape = {(int)fb->height, (int)fb->width, 3};
  std::list<dl::detect::result_t>& candidates = stage1->infer((uint16_t*)fb->buf, shape);
  std::list<dl::detect::result_t>& found = stage2->infer((uint16_t*)fb->buf, shape, candidates);

  int i = 0;
  for (const auto& f : found) {
    Serial.printf("  face %d: score %.2f, box (%d,%d)-(%d,%d)\n", ++i, f.score, f.box[0], f.box[1], f.box[2],
                  f.box[3]);
    boxes.push_back({f.box[0], f.box[1], f.box[2], f.box[3], 1});
  }
  return (int)found.size();
}

}  // namespace faces
