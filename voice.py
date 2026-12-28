"""Spoken voice for the shorts, made on this Mac with Kokoro (Apache 2.0, fine for business use).

The model files live outside the repo in ../voice/ (kokoro-v1.0.onnx, voices-v1.0.bin). config.json
"voice" names the speaker (for example "am_michael"); missing or "off" means silent videos. If anything
goes wrong speak() returns None and the video is made without sound: a voice must never block a post.
"""

import re
from pathlib import Path

MODEL_DIR = Path(__file__).resolve().parent.parent / "voice"
SPEED = 1.15
_kokoro = None

ONES = ("zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen "
        "sixteen seventeen eighteen nineteen").split()
TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


NOUNS = {"truck", "trailer", "boat", "tractor", "loader", "forklift", "backhoe", "van", "bus", "excavator", "crane"}


def number(n):
    if n < 20:
        return ONES[n]
    if n < 100:
        return TENS[n // 10] + (f" {ONES[n % 10]}" if n % 10 else "")
    if n < 1000:
        return f"{ONES[n // 100]} hundred" + (f" {number(n % 100)}" if n % 100 else "")
    if n < 1_000_000:
        return f"{number(n // 1000)} thousand" + (f" {number(n % 1000)}" if n % 1000 else "")
    return f"{number(n // 1_000_000)} million" + (f" {number(n % 1_000_000)}" if n % 1_000_000 else "")


def pairs(n):
    """How people say years and model numbers: 1970 nineteen seventy, 2500 twenty-five hundred."""
    hi, lo = divmod(n, 100)
    if 2000 <= n <= 2009:
        return number(n)
    if lo == 0:
        return f"{number(hi)} hundred"
    return f"{number(hi)} {'oh ' if lo < 10 else ''}{number(lo)}"


def money(amount, over=True):
    """Rounded down so it is quick to say: 15,540 is "over fifteen thousand five hundred dollars".
    The exact figure is on screen."""
    n = int(amount)
    step = 1 if n < 1000 else 100 if n < 100_000 else 1000
    low = n - n % step
    return f"{'over ' if over and n != low else ''}{number(low)} dollars"


def quick_money(amount):
    """The shortest natural way to say a bid: 6,473 is "over sixty four hundred", 12,900 "over twelve thousand"."""
    n = int(amount)
    step = 1 if n < 100 else 100 if n < 10_000 else 1000
    low = n - n % step
    if low < 100:
        return money(amount)
    said = number(low) if low % 1000 == 0 or low < 1000 else pairs(low)
    return f"{'over ' if n != low else ''}{said}"


def spoken_name(title, max_words=5):
    """Turn a listing title into something that sounds natural out loud."""
    t = title.replace("…", " ").split(",")[0]
    t = re.sub(r"\([^)]*\)", " ", t)
    # trim codes nobody says out loud
    t = re.sub(r"\b([46]\s?x\s?[246]|[42A]WD|(super\s?crew|supercrew|crew|double|quad|extended|ext|king|super)\s+cab|"
               r"XLT?|HD|[24]\s?(?:dr|door)|sdn|SE|LS|inc|super\s?duty|heavy\s?duty|pickup(?:\s+truck)?)\b", " ", t, flags=re.I)
    t = re.sub(r"\bF[- ]?([1-7])50\b", lambda m: f"F {ONES[int(m.group(1))]} fifty", t, flags=re.I)
    t = re.sub(r"\b(\d{4})(HD)?\b", lambda m: pairs(int(m.group(1))), t)
    words = re.sub(r"[^\w\s'-]", " ", t).split()
    noun = words[-1].lower() if words and words[-1].lower() in NOUNS else None
    # number words don't count towards the limit
    out, count = [], 0
    for w in words:
        count += w.lower() not in ONES + TENS + ["hundred", "thousand", "oh"]
        if count > max_words:
            break
        out.append(w.title() if w.isupper() and len(w) > 3 else w)
    if noun and noun not in " ".join(out).lower():      # "Ford F-800 Dump" -> "... Dump Truck"
        out.append(noun)
    return " ".join(out)


def speak(text, path, speaker):
    """Write `text` as a WAV at `path`. Returns its length in seconds, or None."""
    global _kokoro
    if not speaker or speaker == "off":
        return None
    try:
        import soundfile
        from kokoro_onnx import Kokoro
        if _kokoro is None:
            _kokoro = Kokoro(str(MODEL_DIR / "kokoro-v1.0.onnx"), str(MODEL_DIR / "voices-v1.0.bin"))
        samples, rate = _kokoro.create(text, voice=speaker, speed=SPEED, lang="en-us")
        soundfile.write(str(path), samples, rate)
        return len(samples) / rate
    except Exception as err:
        print(f"   voice failed, video stays silent: {type(err).__name__}: {str(err)[:120]}")
        return None
