STONICA - emotions (tone of voice)
==================================

Sab files: romantic style + tempo 0.9 (jo app me chal raha hai).
Same line sab me: "Tum aa gaye... mujhe laga aaj akeli rahungi."

ABHI CONFIG ME VOICE = Zephyr  (yeh files sunein):
  Zephyr_loving_final.wav    7.4s   warm, affectionate
  Zephyr_playful_final.wav  12.2s   light, teasing, smile in voice
  Zephyr_calm_final.wav     11.8s   steady, comforting, unhurried
  Zephyr_sad_final.wav       8.3s   subdued, gentle, quieter
  Zephyr_excited_final.wav   6.1s   brighter, more energy, happy

Purani voice (Leda) ke samples bhi mojood hain:
  Leda_loving_final.wav     10.0s
  Leda_playful_final.wav     9.7s
  Leda_sad_final.wav         8.4s
  Leda_excited_final.wav     7.2s
(_final = tempo 0.9 laga hua, bilkul app jaisa. Bina _final wali raw hain.)

Emotion kaise badlein
- Bol kar: "sad ho jao", "romantic mood me baat karo", "playful ho jao",
  "calm ho jao", "normal ho jao"
  -> set_emotion tool chalta hai, jawab ke baad session naye tone me reconnect.
- UI se: Settings -> Customise -> EMOTION (auto / loving / playful / calm / sad / excited)
- Config se: config/api_keys.json -> "voice_emotion": "auto"

auto = user ke mood ko mirror karta hai (default).
Emotion sirf lehje ka hai - jawab wahi chhote, zaban wahi (Roman Urdu + English).
