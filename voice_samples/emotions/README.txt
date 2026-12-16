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

Emotion
- Ab emotion koi setting nahi hai: female voices (Zephyr / Kore) khud ba khud
  user ke mood ko mirror karti hain, har turn, bina tool ke.
- Female voice ki do timbre hain: Zephyr (light, airy) aur Kore (deep, warm).
  Jo feeling chahiye wahi chunein - dono par persona aur emotion same hai.
- Male voice (Puck) plain rehti hai - us par emotion apply nahi hota.
- Settings -> Customise me VOICE (FEMALE / MALE), RELATIONSHIP MODE
  (Close Friend / Girlfriend), VOICE SPEED aur VOICE VOLUME chunte hain.
  Relationship mode sirf female voice par lagta hai.
- Female voice ki persona: warm 24-year-old companion, user ki zaban mirror
  karti hai (Roman Urdu / Hinglish / English), mazak par hasi, pareshani par
  narm aur caring. Short answers aur tool sachai wahi rehte hain.
- Purane "voice_emotion" / set_emotion ka koi asar nahi (ignore hota hai).
- Expressive TTS ab gemini-3.8-flash-tts par chalta hai (style metadata
  support karta hai); fallback gemini-3.8-flash-lite-tts.
- "Awaz bari/loud" lage to VOICE VOLUME 70% ya 55% par rakhein; 100% par
  Live API ka signal desktop ke baqi audio se kaafi tez hota hai.
