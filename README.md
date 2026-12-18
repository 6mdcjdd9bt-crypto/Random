# Leuchtfeuer

Ein kleines Browserspiel: Als Leuchtturmwärter lotst du in einer Sturmnacht Schiffe mit dem Lichtkegel an Felsen vorbei in den Hafen.

- **Zielen:** Der Lichtkegel folgt Maus oder Finger (Tastatur: ← → bzw. A/D).
- **Bündeln:** Maustaste oder Leertaste halten (auf dem Handy der Knopf „Bündeln“): schmaler, dafür weiter.
- Schiffe im Licht steuern den Hafen an und weichen den Felsen aus, die du beleuchtest. Im Dunkeln halten sie nur ungefähr Kurs.
- Felsen werfen Schatten, Nebel schluckt Licht, Blitze zeigen kurz die ganze Küste.
- Eine rot blinkende Laterne heißt: Die Crew hört Brandung voraus.
- Drei Wracks, und das Spiel ist vorbei. Jede überstandene Nacht entzündet eine Laterne neu.

Alles steckt in `index.html`: Canvas-Rendering, 2D-Raycasting für Licht und Schatten, und der Klang ist mit der Web Audio API synthetisiert (keine Assets). Einfach im Browser öffnen.

`P`/`Esc` pausiert, `M` schaltet den Ton.
