# ShelfEye on-device AI test

A test firmware for checking whether the ESP32-S3 can **count objects by
itself**, with no OpenAI and no API key, and then **say the number** through
the speaker. Wi-Fi is used only for a live view page on your own network, so
you can see what the camera sees. Nothing goes to the internet.

It's separate from the real firmware in `../esp32s3` and doesn't share code
with it.

Built for the **DFRobot ESP32-S3 AI Camera (DFR1154)**, which has a speaker
amplifier. It also builds for the generic ESP32-S3 CAM board, which has no
speaker, so there the count is only printed.

## Three ways of counting

| Mode | How it works | Good for | Needs first |
|---|---|---|---|
| **objects** (default) | Compares the photo with a photo of the empty surface and counts the separate shapes that appeared | Any product, no training | A photo of the empty shelf (`b`), and a camera that doesn't move |
| **faces** | Espressif's pre-trained face-detection neural network (ESP-DL) | Showing that real AI runs on the chip | Nothing |
| **colour** | Espressif's colour detector learns one product's colour, then counts patches of it | Products of one distinct colour | Showing it the product (`r`) |

The faces and colour models are part of the Arduino-ESP32 2.x core, so
nothing has to be downloaded or trained. The voice is the "SAM" speech
synthesiser, which also runs on the chip: it sounds robotic, but it needs no
files and no internet connection.

## Wi-Fi

The Wi-Fi name and password are in `src/wifi_secrets.h`. Git ignores this file,
so it's never committed. On a fresh copy, copy `src/wifi_secrets.example.h` to
`src/wifi_secrets.h` and fill it in. The ESP32 only connects to 2.4 GHz Wi-Fi.

## Build (doesn't touch the board)

```
cd device/esp32s3-ai-test
pio run                      # DFRobot board
pio run -e generic_s3_eye    # generic ESP32-S3 CAM board
```

## Flash and try it (when you're ready)

```
pio run -t upload
pio device monitor
```

The board should say **"Ready"**, and the log should show the camera sensor
name and a list of commands. A few seconds later it says **"Wi-Fi connected.
My address is ..."** and prints the address too.

### Live view

Open the address it gave, for example `http://192.168.1.23/`, on a phone or
laptop connected to the same Wi-Fi. `http://shelfeye-test.local/` works on
most devices too, and typing `ip` in the serial monitor prints the address
again.

The page shows:
- the live camera picture, at a few frames a second
- a green box around everything the last count found, with its number. A box
  marked `×3` was counted as three touching objects
- **What it saw** (objects mode): red over everything that differs from the
  background, which is the quickest way to see why a count is wrong
- buttons for the mode, Count, Take background, Learn one object's size and
  Learn colour, with the same results as the serial commands
- sliders for the settings below. In colour mode, a dashed square shows where
  to hold the product

Counting still happens on the board. The page only shows the results.

### Counting objects

1. Point the camera at an **empty** surface or shelf and keep it still (a stand or tape helps).
2. Type `b` (or hold BOOT for 1 second). It says **"Background saved"**.
3. Put a few things in view, spaced apart.
4. Type `c` (or press BOOT briefly). It says, for example, **"I counted four objects"**.

To see what it saw, type `p`. Every `#` marks a spot that's different from the
background.

### Counting faces and colours

- **Faces:** type `m` until it says "faces mode", then `c`.
- **Colour:** hold one product in the middle of the picture and type `r`. It
  says "Colour learned". Then `c` counts patches of that colour.

## Commands

| Command | What it does |
|---|---|
| `c` | Count now (also a short press of BOOT) |
| `m` | Next mode: objects -> faces -> colour |
| `b` | Photograph the empty background (objects mode) |
| `u` | Learn the size of one object: put exactly one in view |
| `r` | Learn the colour in the middle of the picture |
| `p` | Print what the last count saw |
| `t <n>` | How different a pixel must be to count (default 40). Raise it if shadows or noise get counted |
| `a <n>` | Ignore shapes smaller than n pixels (default 40, out of 160x120) |
| `split on` / `split off` | Count big shapes as several objects or not (see below) |
| `v <0-100>` | Speaker volume |
| `ir on` / `ir off` | Infrared lights |
| `auto <s>` | Count every s seconds (`auto 0` stops) |
| `mode <name>` | Switch to objects, faces or colour |
| `ip` | Print the live view address |

## Things to expect

- **Objects that touch merge into one shape.** With splitting on, a shape at
  least 1.6x the size of one object counts as several. "One object" is the size
  you taught it with `u`. Without that, it's the median shape size, but only
  when at least 3 shapes are visible. This works well for identical products
  and badly for mixed sizes.
- **Objects hidden behind others can't be counted.** This also applies to the
  OpenAI version.
- **A change in lighting looks like new objects.** Exposure is frozen when you
  take the background, so type `b` again if the lighting changes.
- **Shadows** next to objects usually join the object's shape. A strong shadow
  on its own can count as an extra object; raise `t` if that happens.
- **It doesn't know what the products are.** It counts them but doesn't name
  them. Recognising products on the ESP32 itself would need a custom model,
  such as Edge Impulse FOMO trained on photos of your products. That would be
  the next step if this test looks promising.

## Files

| File | What it is |
|---|---|
| `src/main.cpp` | Button, serial commands, and running a count and speaking the result |
| `src/objects.cpp` | Background comparison and shape counting |
| `src/faces.cpp` | ESP-DL face detection |
| `src/colour.cpp` | ESP-DL colour detection |
| `src/speech.cpp` | Offline voice and numbers as words |
| `src/cam.cpp` | Camera at 320x240 RGB565, shared by counting and the live view |
| `src/web.cpp` | Wi-Fi, the page server (port 80) and the live stream (port 81) |
| `src/web_page.h` | The live view page |
| `src/wifi_secrets.h` | Your Wi-Fi name and password (not committed) |
| `src/board_pins.h` | Pins for the DFRobot board (from DFRobot's own examples) and the generic board |
