// Cheap on-device image checks, so we only pay for an OpenAI call when the shelf changes.
#pragma once
#include <Arduino.h>
#include "camera.h"

namespace imaging {

constexpr int FP_WIDTH = 160;
constexpr int FP_HEIGHT = 120;
constexpr size_t FP_SIZE = FP_WIDTH * FP_HEIGHT;
constexpr int PIXEL_DIFF_LEVEL = 30;  // 0-255; smaller differences are sensor noise

// A small greyscale copy of a photo (FP_SIZE bytes in `out`).
bool fingerprint(const camera::Photo& photo, uint8_t* out);

// Fraction (0.0-1.0) of pixels that differ noticeably between two fingerprints.
float changedFraction(const uint8_t* a, const uint8_t* b);

// Which parts of the picture changed: GRID_W x GRID_H cells (5x5 fingerprint
// pixels each), row by row from the top-left, '1' where at least GRID_CELL_PERCENT
// of the cell's pixels changed. When a count drops, the server marks the changed
// areas in red on the Shelf view page: that's where the boxes were taken from.
constexpr int GRID_W = 32;
constexpr int GRID_H = 24;
constexpr int GRID_CELL_PERCENT = 15;
String changeGrid(const uint8_t* before, const uint8_t* after);

}  // namespace imaging
