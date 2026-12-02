# Sound: main volume, which apps are playing, turning music down while you talk.
# The real code is in audio_windows.py or audio_linux.py; this file only picks the one for this system,
# so the rest of Mind just says "import audio" everywhere.
import sys

import everywhere

if everywhere.WINDOWS:
    import audio_windows as real
else:
    import audio_linux as real  # (Mac: pactl isn't there, so every answer is "nothing" for now)

sys.modules[__name__] = real
