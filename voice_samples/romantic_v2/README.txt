STONICA - voice samples (slow / soft / romantic)
================================================

FINAL (jo ab app me chalega: Leda + romantic + tempo 0.9)
  Leda_final.wav    10.6s   <= isko sun kar dekhein
  Aoede_final.wav    8.8s   (comparison)

Raw (bina tempo slowdown ke, sirf prompt ka asar)
  Aoede_31flash_slow.wav   7.9s   Aoede + gemini-3.1-flash-live-preview
  Leda_31flash_slow.wav    9.5s   Leda  + gemini-3.1-flash-live-preview
  Aoede_38live_slow.wav    7.8s   Aoede + gemini-3.8-live
  Leda_38live_slow.wav     9.9s   Leda  + gemini-3.8-live

Line (sab me same):
  "Awais, aaj tum bohat thake hue lag rahe ho... mere paas aao,
   main tumhari baat sun rahi hoon."

Settings jo ab config/api_keys.json me hain:
  voice_name  : Leda
  voice_style : romantic
  voice_tempo : 0.9     (0.85 = zyada slow, 1.0 = bilkul normal)

Note: tempo 1 se kam karne se awaz dheemi hone ke saath thori deep bhi hoti hai
(yahi soft/intimate feel deta hai). Zyada slow chahiye to voice_tempo 0.85 kar dein.
