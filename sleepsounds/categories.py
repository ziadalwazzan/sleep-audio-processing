"""Map the 521 AudioSet / YAMNet classes onto a handful of friendly sleep-sound categories."""
from __future__ import annotations

import csv
from pathlib import Path

# category -> (colour used in the report, exact YAMNet display names)
CATEGORIES: dict[str, tuple[str, list[str]]] = {
    "Snoring": ("#ff7a59", ["Snoring"]),
    "Talking": ("#4cc9f0", ["Speech", "Child speech, kid speaking", "Conversation", "Narration, monologue",
                            "Babbling", "Speech synthesizer", "Whispering", "Shout", "Yell", "Bellow",
                            "Chatter", "Hubbub, speech noise, speech babble"]),
    "Cough": ("#f9c74f", ["Cough", "Throat clearing"]),
    "Breathing/Gasp": ("#90be6d", ["Breathing", "Wheeze", "Gasp", "Pant", "Snort", "Sniff", "Sigh"]),
    "Sneeze": ("#f9844a", ["Sneeze"]),
    "Laughing": ("#ffd166", ["Laughter", "Baby laughter", "Giggle", "Snicker", "Belly laugh", "Chuckle, chortle"]),
    "Groan/Cry": ("#c77dff", ["Groan", "Grunt", "Wail, moan", "Whimper", "Crying, sobbing", "Baby cry, infant cry",
                              "Screaming", "Whoop"]),
    "Singing/Humming": ("#f72585", ["Singing", "Humming", "Whistling", "Chant", "Mantra", "Child singing",
                                    "Synthetic singing", "Rapping", "Choir", "Yodeling"]),
    "Mouth/Body": ("#43aa8b", ["Chewing, mastication", "Biting", "Gargling", "Stomach rumble",
                               "Burping, eructation", "Hiccup", "Fart", "Heart sounds, heartbeat", "Gurgling"]),
    "Movement/Rustle": ("#a8dadc", ["Rustle", "Rub", "Scratch", "Shuffle", "Zipper (clothing)",
                                    "Crumpling, crinkling", "Creak", "Thump, thud", "Squeak", "Clicking",
                                    "Walk, footsteps", "Run", "Hands", "Finger snapping", "Clapping", "Tap",
                                    "Rattle", "Slap, smack", "Clip-clop", "Explosion", "Fireworks", "Firecracker",
                                    "Burst, pop", "Pop", "Boom", "Smash, crash", "Bang", "Crackle", "Rustling leaves"]),
    "Door/Knock": ("#b08968", ["Door", "Knock", "Doorbell", "Slam", "Sliding door", "Cupboard open or close",
                               "Drawer open or close"]),
    "Alarm/Phone": ("#e63946", ["Telephone", "Telephone bell ringing", "Ringtone", "Alarm", "Alarm clock",
                                "Beep, bleep", "Buzzer", "Smoke detector, smoke alarm", "Siren", "Civil defense siren",
                                "Telephone dialing, DTMF"]),
    "Animal": ("#80ed99", []),      # filled from class index range below
    "Music/TV": ("#9d4edd", []),
    "Other noise": ("#8d99ae", []),
}
# Generic classes that say nothing about *what* the sound is. They never decide a category.
GENERIC = {"Silence", "Noise", "Inside, small room", "Inside, large room or hall", "Inside, public space",
           "Outside, urban or manmade", "Outside, rural or natural", "Static", "White noise", "Pink noise",
           "Hum", "Environmental noise", "Mains hum", "Background noise", "Reverberation", "Echo", "Sound effect",
           "Buzz", "Noise (generic)", "Distortion", "Throbbing", "Air conditioning", "Mechanical fan", "Vibration"}

ANIMAL_RANGE = range(67, 132)    # "Animal" .. end of the animal block in the class map
MUSIC_RANGE = range(132, 277)    # "Music" .. end of the music block

# categories that may be chosen as an event label (Other noise is the fallback)
LABELLED = [c for c in CATEGORIES if c != "Other noise"]


def color(cat: str) -> str:
    return CATEGORIES.get(cat, ("#8d99ae", []))[0]


def load_class_map(path: Path) -> list[str]:
    with open(path, newline="") as f:
        rows = list(csv.DictReader(f))
    names = [None] * len(rows)
    for r in rows:
        names[int(r["index"])] = r["display_name"]
    return names  # type: ignore[return-value]


def build_class_to_category(names: list[str]) -> list[str]:
    """Return, for every class index, the category name (or 'Other noise')."""
    by_name = {}
    for cat, (_, members) in CATEGORIES.items():
        for m in members:
            by_name.setdefault(m, cat)
    out = []
    for i, n in enumerate(names):
        cat = by_name.get(n)
        if cat is None and n not in GENERIC:
            if i in ANIMAL_RANGE:
                cat = "Animal"
            elif i in MUSIC_RANGE:
                cat = "Music/TV"
        out.append(cat or "Other noise")
    return out
