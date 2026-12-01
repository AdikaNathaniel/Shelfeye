// The three ways this test counts, all running on the ESP32-S3 itself.
//
//  faces   - Espressif's pre-trained face detection neural network (ESP-DL).
//            Counts people facing the camera. Shows real on-device AI with no training.
//  objects - Compares the photo with a photo of the empty surface/shelf and counts
//            the separate things that appeared. Works for any product, no training,
//            but needs a steady camera and a "background" photo first.
//  colour  - Espressif's colour detector (ESP-DL): you show it one product, it
//            learns that colour, then counts the patches of that colour.
#pragma once
#include <Arduino.h>
#include <esp_camera.h>
#include <vector>

// Where something was found, in the 320x240 camera picture.
struct Box {
  int x0, y0, x1, y1;
  int units;  // how many things this box was counted as
};

namespace faces {
// Number of faces found, or -1 if the model couldn't run. Adds their boxes to `boxes`.
int count(camera_fb_t* fb, std::vector<Box>& boxes);
}

namespace objects {

struct Blob {
  int x0, y0, x1, y1;  // bounding box, in the 160x120 working image
  int area;            // pixels
  int units;           // how many objects this blob is thought to be
};

struct Result {
  int blobs = 0;     // separate shapes found
  int estimated = 0; // blobs, plus extra for shapes big enough to be several touching objects
  std::vector<Blob> list;
};

// Settings, changeable over serial.
extern int threshold;  // how different (0-255) a pixel must be from the background
extern int minArea;    // shapes smaller than this many pixels are ignored (noise)
extern bool split;     // count a big shape as several objects, by size
extern int unitArea;   // size of one object in pixels (0 = guess from the median shape)

bool begin();
bool haveBackground();
void setBackground(camera_fb_t* fb);
bool count(camera_fb_t* fb, Result& out);
// Remembers the size of the one object in view, for splitting touching objects.
bool learnUnit(camera_fb_t* fb);
// Prints the last mask: '#' where something differs from the background.
void printMask();
// The last mask, MASK_W x MASK_H bytes, non-zero where something differed.
static const int MASK_W = 160, MASK_H = 120;
const uint8_t* lastMask();

}  // namespace objects

namespace colour {
// Learns the colour in the middle of the picture (hold one product there).
bool learn(camera_fb_t* fb);
bool learned();
// Patches of the learned colour, or -1 if nothing is learned yet. Adds their boxes to `boxes`.
int count(camera_fb_t* fb, std::vector<Box>& boxes);
}  // namespace colour
