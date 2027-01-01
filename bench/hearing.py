"""How well, and how fast, the speech models understand real people.

    uv run --extra voice python bench/hearing.py                    # parakeet and base.en
    uv run --extra voice python bench/hearing.py small.en --clips 10

Downloads recordings once: sentences from Google's FLEURS (English and French, CC BY 4.0) and
single words from its Speech Commands (CC BY 4.0), a few hundred MB. Nothing is sent anywhere.
The models take turns on every clip, so a busy computer slows them all alike.
"""

import argparse
import csv
import io
import random
import re
import statistics
import tarfile
import time
import urllib.request
import wave
import zipfile
from pathlib import Path

import numpy as np

from live_screen.voice.ears import RATE, transcriber
from live_screen.voice.talk import CACHE

FOLDER = CACHE.parent / "bench"
FLEURS = "https://huggingface.co/datasets/google/fleurs/resolve/main/data"
WORDS = "https://storage.googleapis.com/download.tensorflow.org/data/mini_speech_commands.zip"
CLIPS = 34  # of each language; the last few of 40 are the voices behind them
SPOKEN = ("yes", "no", "stop", "left", "right")


def sentences(language: str) -> list[tuple[str, np.ndarray]]:
    folder = FOLDER / language
    if not (folder / "done").exists():
        folder.mkdir(parents=True, exist_ok=True)
        print(f"downloading {language}...")
        table = urllib.request.urlopen(f"{FLEURS}/{language}/test.tsv").read().decode()
        rows = csv.reader(io.StringIO(table), delimiter="\t", quoting=csv.QUOTE_NONE)
        text = {row[1]: row[3] for row in rows}
        packed = urllib.request.urlopen(f"{FLEURS}/{language}/audio/test.tar.gz")
        kept = 0
        with tarfile.open(fileobj=packed, mode="r|gz") as tar:
            for member in tar:
                name = Path(member.name).name
                if member.isfile() and name in text and kept < 40:
                    (folder / f"{kept:02}.wav").write_bytes(tar.extractfile(member).read())
                    (folder / f"{kept:02}.txt").write_text(text[name])
                    kept += 1
                if kept == 40:
                    break
        (folder / "done").touch()
    found = []
    for path in sorted(folder.glob("*.wav")):
        data = path.read_bytes()  # 32-bit floats, which the wave module can't read
        audio = np.frombuffer(data[data.index(b"data") + 8 :], dtype="<f4")
        found.append((path.with_suffix(".txt").read_text(), audio / np.abs(audio).max() * 0.5))
    return found


def single_words() -> list[tuple[str, np.ndarray]]:
    folder = FOLDER / "words"
    if not (folder / "done").exists():
        folder.mkdir(parents=True, exist_ok=True)
        print("downloading single words...")
        packed = zipfile.ZipFile(io.BytesIO(urllib.request.urlopen(WORDS).read()))
        pick = random.Random(3)
        for word in SPOKEN:
            start = f"mini_speech_commands/{word}/"
            names = sorted(n for n in packed.namelist() if n.startswith(start) and n.endswith(".wav"))
            for i, name in enumerate(pick.sample(names, 40)):
                (folder / f"{word}_{i:02}.wav").write_bytes(packed.read(name))
        (folder / "done").touch()
    found = []
    noise = np.random.default_rng(2)
    for path in sorted(folder.glob("*.wav")):
        with wave.open(str(path)) as file:
            audio = np.frombuffer(file.readframes(file.getnframes()), "<i2") / 32768
        around = [noise.normal(size=int(s * RATE)) * max(audio.std() * 0.02, 1e-4) for s in (0.35, 0.45)]
        found.append((path.stem.split("_")[0], np.concatenate([around[0], audio, around[1]])))
    return found


def behind(audio: np.ndarray, others: np.ndarray, decibels: float) -> np.ndarray:
    return audio + np.resize(others, len(audio)) * audio.std() / 10 ** (decibels / 20)


def words(text: str) -> list[str]:
    return re.sub(r"[^\w' ]+", " ", text.lower().replace("’", "'").replace("-", " ")).split()


def mistakes(said: list[str], heard: list[str]) -> int:
    """Words to insert, drop or change to turn what was heard into what was said."""
    row = list(range(len(heard) + 1))
    for i, a in enumerate(said, 1):
        before, row[0] = row[0], i
        for j, b in enumerate(heard, 1):
            before, row[j] = row[j], min(row[j] + 1, row[j - 1] + 1, before + (a != b))
    return row[-1]


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("models", nargs="*", default=["parakeet", "base.en"])
    parser.add_argument("--clips", type=int, default=CLIPS, help="sentences per language")
    args = parser.parse_args()
    models = {name: transcriber(name, CACHE) for name in args.models}

    tests = {}
    for language, title in (("en_us", "English"), ("fr_fr", "French")):
        clips = sentences(language)
        crowd = sum(np.resize(audio / audio.std(), 30 * RATE) for _, audio in clips[CLIPS:])
        crowd = crowd / crowd.std()
        clips = clips[: min(args.clips, CLIPS)]
        tests[title] = clips
        for decibels in (10, 5):
            tests[f"{title}, voices {decibels} dB quieter"] = [
                (text, behind(audio, crowd, decibels)) for text, audio in clips
            ]
    tests["one word"] = single_words()

    print("\n| recordings | model | words wrong | seconds a clip | slowest |\n| --- | --- | --- | --- | --- |")
    for title, clips in tests.items():
        wrong, took = dict.fromkeys(models, 0), {name: [] for name in models}
        for text, audio in clips:
            for name, hear in models.items():
                if title.startswith("French") and name.endswith(".en"):
                    continue
                began = time.perf_counter()
                heard = hear(audio.astype(np.float32))
                took[name].append(time.perf_counter() - began)
                wrong[name] += mistakes(words(text), words(heard))
        total = sum(len(words(text)) for text, _ in clips)
        for name, times in took.items():
            if times:
                print(f"| {title} | {name} | {wrong[name] / total:.1%} "
                      f"| {statistics.median(times):.2f} | {max(times):.2f} |", flush=True)  # fmt: skip


if __name__ == "__main__":
    main()
