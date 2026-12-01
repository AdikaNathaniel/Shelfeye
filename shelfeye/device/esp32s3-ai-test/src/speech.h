// Speaks short English sentences through the board's speaker, fully offline:
// the "SAM" speech synthesiser runs on the ESP32 itself (robotic voice, no files,
// no internet). On a board without a speaker it only prints what it would say.
#pragma once
#include <Arduino.h>

namespace speech {

void begin();
bool hasSpeaker();
void say(const String& text);   // queued: returns at once, spoken in the background
String state();                 // e.g. "idle, 3 sentences spoken", for the status command
void setVolume(int percent);    // 0-100
int volume();

// 0..999999 as English words, e.g. 42 -> "forty two". SAM can't read digits.
String numberWords(int n);

}  // namespace speech
