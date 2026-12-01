#include "speech.h"

#include <AudioOutputI2S.h>
#include <ESP8266SAM.h>
#include <freertos/FreeRTOS.h>
#include <freertos/queue.h>
#include <freertos/task.h>

#include "board_pins.h"

namespace speech {

static AudioOutputI2S* out = nullptr;
static ESP8266SAM* sam = nullptr;
static int volumePercent = 60;

// Speaking happens on its own task, fed by a queue, so a sentence (or a stuck
// speaker) never holds up counting, the button or the live view.
struct Sentence {
  char text[200];
};
static QueueHandle_t queue = nullptr;
static volatile bool talking = false;
static volatile uint32_t sentencesSpoken = 0;

static void speechTask(void*) {
  Sentence s;
  for (;;) {
    if (xQueueReceive(queue, &s, portMAX_DELAY) != pdTRUE) continue;
    talking = true;
    sam->Say(out, s.text);
    talking = false;
    sentencesSpoken++;
  }
}

void begin() {
  if (SPK_DOUT_PIN < 0) return;
  out = new AudioOutputI2S(0, AudioOutputI2S::EXTERNAL_I2S);
  out->SetPinout(SPK_BCLK_PIN, SPK_LRCLK_PIN, SPK_DOUT_PIN);
  sam = new ESP8266SAM();
  sam->SetVoice(ESP8266SAM::VOICE_SAM);
  setVolume(volumePercent);
  queue = xQueueCreate(4, sizeof(Sentence));
  xTaskCreatePinnedToCore(speechTask, "speech", 8192, nullptr, 1, nullptr, 1);
}

bool hasSpeaker() { return sam != nullptr; }

void say(const String& text) {
  Serial.printf("Saying: \"%s\"\n", text.c_str());
  if (!queue) return;
  Sentence s;
  strlcpy(s.text, text.c_str(), sizeof(s.text));
  if (xQueueSend(queue, &s, 0) != pdTRUE) Serial.println("  (speaker busy, sentence skipped)");
}

String state() {
  if (!sam) return "no speaker";
  String s = talking ? "speaking" : "idle";
  s += ", " + String(sentencesSpoken) + " sentences spoken";
  const int waiting = uxQueueMessagesWaiting(queue);
  if (waiting) s += ", " + String(waiting) + " waiting";
  return s;
}

void setVolume(int percent) {
  volumePercent = constrain(percent, 0, 100);
  if (out) out->SetGain(volumePercent / 100.0f * 1.5f);  // gain above ~1.5 clips
}

int volume() { return volumePercent; }

static const char* ONES[] = {"zero",    "one",     "two",       "three",    "four",     "five",    "six",
                             "seven",   "eight",   "nine",      "ten",      "eleven",   "twelve",  "thirteen",
                             "fourteen", "fifteen", "sixteen",  "seventeen", "eighteen", "nineteen"};
static const char* TENS[] = {"", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"};

static String under1000(int n) {
  String s;
  if (n >= 100) {
    s = String(ONES[n / 100]) + " hundred";
    n %= 100;
    if (n == 0) return s;
    s += " and ";
  }
  if (n < 20) return s + ONES[n];
  s += TENS[n / 10];
  if (n % 10) s += String(" ") + ONES[n % 10];
  return s;
}

String numberWords(int n) {
  if (n < 0) return "minus " + numberWords(-n);
  if (n < 1000) return under1000(n);
  String s = under1000(n / 1000) + " thousand";
  if (n % 1000) s += " " + under1000(n % 1000);
  return s;
}

}  // namespace speech
