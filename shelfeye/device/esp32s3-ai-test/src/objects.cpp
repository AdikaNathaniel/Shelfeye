// Counting objects by comparing with a photo of the empty surface.
//
// 1. Shrink the 320x240 frame to 160x120 (averaging 2x2 pixels cuts noise).
// 2. Mark each pixel that differs from the background photo by more than `threshold`.
// 3. Clean the mask: remove specks, fill small holes.
// 4. Find the separate shapes (connected pixels) and drop ones under `minArea`.
// 5. Optionally treat a shape much bigger than one object as several touching objects.
#include <algorithm>

#include "counters.h"

namespace objects {

int threshold = 40;
int minArea = 40;
bool split = true;
int unitArea = 0;

static const int W = 160, H = 120, N = W * H;
static uint8_t* background = nullptr;  // N * 3 bytes RGB
static uint8_t* frame = nullptr;       // N * 3 bytes RGB
static uint8_t* mask = nullptr;        // N bytes: 0/1, then 2 once a shape has claimed the pixel
static uint8_t* tmp = nullptr;         // N bytes
static uint16_t* stack = nullptr;      // N pixel indexes, for the shape search
static bool haveBg = false;

bool begin() {
  background = (uint8_t*)ps_malloc(N * 3);
  frame = (uint8_t*)ps_malloc(N * 3);
  mask = (uint8_t*)ps_malloc(N);
  tmp = (uint8_t*)ps_malloc(N);
  stack = (uint16_t*)ps_malloc(N * sizeof(uint16_t));
  if (mask) memset(mask, 0, N);  // the live view may show it before the first count
  return background && frame && mask && tmp && stack;
}

bool haveBackground() { return haveBg; }

// RGB565 from the camera (high byte first) -> 160x120 RGB888, averaging each block.
static bool shrink(camera_fb_t* fb, uint8_t* out) {
  if (!fb || fb->format != PIXFORMAT_RGB565 || fb->width < W || fb->height < H) return false;
  const int bx = fb->width / W, by = fb->height / H;
  for (int y = 0; y < H; y++) {
    for (int x = 0; x < W; x++) {
      int r = 0, g = 0, b = 0;
      for (int dy = 0; dy < by; dy++) {
        const uint8_t* p = fb->buf + ((size_t)(y * by + dy) * fb->width + x * bx) * 2;
        for (int dx = 0; dx < bx; dx++, p += 2) {
          const uint16_t px = (uint16_t)(p[0] << 8) | p[1];
          r += ((px >> 11) & 0x1F) << 3;
          g += ((px >> 5) & 0x3F) << 2;
          b += (px & 0x1F) << 3;
        }
      }
      const int n = bx * by;
      uint8_t* o = out + (y * W + x) * 3;
      o[0] = r / n;
      o[1] = g / n;
      o[2] = b / n;
    }
  }
  return true;
}

void setBackground(camera_fb_t* fb) { haveBg = shrink(fb, background); }

// 3x3 erode (keep a pixel only if all neighbours are set) or dilate (set if any is).
static void morph(const uint8_t* in, uint8_t* out, bool erode) {
  for (int y = 0; y < H; y++) {
    for (int x = 0; x < W; x++) {
      int set = 0, total = 0;
      for (int dy = -1; dy <= 1; dy++) {
        const int yy = y + dy;
        if (yy < 0 || yy >= H) continue;
        for (int dx = -1; dx <= 1; dx++) {
          const int xx = x + dx;
          if (xx < 0 || xx >= W) continue;
          total++;
          set += in[yy * W + xx] ? 1 : 0;
        }
      }
      out[y * W + x] = erode ? (set == total) : (set > 0);
    }
  }
}

// Builds `mask` from a frame. Returns false if there's no background or bad frame.
static bool buildMask(camera_fb_t* fb) {
  if (!haveBg || !shrink(fb, frame)) return false;
  for (int i = 0; i < N; i++) {
    const uint8_t* a = frame + i * 3;
    const uint8_t* b = background + i * 3;
    const int d = std::max({abs(a[0] - b[0]), abs(a[1] - b[1]), abs(a[2] - b[2])});
    mask[i] = d > threshold;
  }
  // Open (erode, dilate): removes specks of sensor noise.
  morph(mask, tmp, true);
  morph(tmp, mask, false);
  // Close (dilate, erode): fills small holes and cracks inside an object.
  morph(mask, tmp, false);
  morph(tmp, mask, true);
  return true;
}

// Finds the shapes in `mask` (8-connected). Marks visited pixels with 2.
static void findBlobs(std::vector<Blob>& blobs) {
  blobs.clear();
  for (int start = 0; start < N; start++) {
    if (mask[start] != 1) continue;
    Blob b = {W, H, 0, 0, 0, 1};
    int top = 0;
    stack[top++] = start;
    mask[start] = 2;
    while (top > 0) {
      const int i = stack[--top];
      const int x = i % W, y = i / W;
      b.area++;
      b.x0 = std::min(b.x0, x);
      b.y0 = std::min(b.y0, y);
      b.x1 = std::max(b.x1, x);
      b.y1 = std::max(b.y1, y);
      for (int dy = -1; dy <= 1; dy++) {
        const int yy = y + dy;
        if (yy < 0 || yy >= H) continue;
        for (int dx = -1; dx <= 1; dx++) {
          const int xx = x + dx;
          if (xx < 0 || xx >= W) continue;
          const int j = yy * W + xx;
          if (mask[j] == 1) {
            mask[j] = 2;
            stack[top++] = j;  // each pixel is pushed once, so N slots are enough
          }
        }
      }
    }
    if (b.area >= minArea) blobs.push_back(b);
  }
}

static int medianArea(const std::vector<Blob>& blobs) {
  std::vector<int> areas;
  for (const Blob& b : blobs) areas.push_back(b.area);
  std::sort(areas.begin(), areas.end());
  return areas.empty() ? 0 : areas[areas.size() / 2];
}

bool count(camera_fb_t* fb, Result& out) {
  out = Result();
  if (!buildMask(fb)) return false;
  findBlobs(out.list);
  out.blobs = (int)out.list.size();

  // Size of one object: learned with the 'u' command, else the median shape
  // (only meaningful when at least 3 shapes are visible).
  int unit = unitArea;
  if (unit == 0 && out.list.size() >= 3) unit = medianArea(out.list);

  for (Blob& b : out.list) {
    b.units = 1;
    // Only split clearly oversized shapes (1.6x one object or more).
    if (split && unit > 0 && b.area * 10 >= unit * 16) b.units = (b.area + unit / 2) / unit;
    out.estimated += b.units;
  }
  return true;
}

bool learnUnit(camera_fb_t* fb) {
  Result r;
  if (!count(fb, r) || r.list.size() != 1) return false;
  unitArea = r.list[0].area;
  return true;
}

const uint8_t* lastMask() { return mask; }

void printMask() {
  // 80 columns x 30 rows: every 2nd column, every 4th row.
  for (int y = 0; y < H; y += 4) {
    char line[W / 2 + 1];
    for (int x = 0; x < W; x += 2) line[x / 2] = mask[y * W + x] ? '#' : '.';
    line[W / 2] = 0;
    Serial.println(line);
  }
}

}  // namespace objects
