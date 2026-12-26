"""Make the game's voice: one small sound file for every line a child hears.

    python -I scripts/voice/make_voice.py --voice <folder> --speaker <speaker.safetensors> --measure <other-voice.onnx>
                                          --listener <whisper-model-dir> [--at-once N]
                                          [--only KEY ...] [--again KEY ...] [--prune] [--check]

What is said comes from these places, and nowhere else:

  src/content/packs/*.json   every line of every content pack (`strings.en`): each is spoken as written
  src/voice/lines.json       the lines every world shares, and the counting words
  src/voice/lines/*.json     what a world needs beside its lines: the names of its pictures, said plainly, with
                             the first sound drawn out, and slowly; and sounds that are not speech at all

A clip is of one of seven kinds:

  line    a sentence, said as it is written (but see SAID_AS, for a word the voice gets wrong)
  read    a sentence read aloud, as a grown-up reads to a child with a finger under the words. It is told where
          each word begins
  word    one word, cut from the end of a few others (said quite alone, some words come out as other words)
  onset   one word with its first sound drawn out: "sssun"
  slow    one word said slowly, sound running into sound: "mmmaaap". Written with its sounds apart, "m-a-p", and
          told where in the clip each sound begins
  beats   one word said in its beats, with a breath between them: "el - e - phant". It is written that way,
          "el-e-phant", and is told where each beat begins
  sound   not speech: a drum, a bell. Made from arithmetic, by the recipes at the foot of this file

The voice does not say where in a word its sounds begin. Another one does: a plainer synthesiser, whose voice is
never in the game, which knows exactly which of its own samples belong to which sound. It says the same word, the two
are laid against each other, and what it knows of its own saying is carried across to the other (`Measure`).

What is written:

  src/assets/voice/en/<group>/<key>.mp3   the clips (mono MP3; a group is a world, or `common`)
  src/voice/manifest.json                 every clip: its words, how long it is, a checksum, what a speech
                                          recogniser heard when it was played back, and whether a person has
                                          listened to it yet (nobody has, until someone says so there)
  src/voice/timings/<group>.json          how long each clip of a group lasts, for the game
  src/voice/marks/<group>.json            for a clip that has words, beats or sounds to follow: when each begins,
                                          in seconds

The voice is a speech synthesiser run here, on this machine, ahead of time. The game itself never synthesises
speech and never fetches a sound from anywhere but its own files.

A clip is only made when it is missing or its words have changed, so clips that have been listened to and passed
stay exactly as they were. `--again KEY` makes named clips afresh; `--prune` deletes clips nothing asks for any
more; `--check` makes nothing and fails if anything is missing, stale or left over (it needs no models).

How a clip is checked. Nobody can listen to several hundred clips every time one line changes, and the tool that
makes them cannot listen at all. So every clip is played to a speech recogniser, and what it heard is written down
beside what was meant:

  matches       it heard exactly the words that were meant (or a word that sounds the same: "son" for "sun")
  in-sentence   (single words) it heard the word in what the clip was made from — the sentence it was cut from, or
                the word before a sound of it was drawn out — but not from the clip alone; a short word on its own
                is hard for a recogniser
  differs       it heard something else; the manifest says what
  made          (sounds that are not speech) there is nothing to recognise

A word in beats is checked before the breaths are put in: a recogniser cannot follow speech with a silence in the
middle of each word, and hears three short words or none. So `matches` says of such a clip that the word it was
cut from is the right word, and nothing about where the cuts fall.

A thing is said several times, each a little differently, and the first take that is heard right is kept. This is a
filter for gross faults — a wrong word, a clipped ending, noise — and no more than that. It cannot tell whether a
clip sounds kind, or clear to a three-year-old. A person has to listen; the grown-ups' area has a page for it, and
docs/QUALITY_REPORT.md says how far that has got.
"""

import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import wave
from concurrent.futures import ProcessPoolExecutor, as_completed
from functools import cache
from importlib.metadata import version
from math import gcd
from pathlib import Path

try:
    import numpy as np
    from scipy.signal import resample_poly
except ModuleNotFoundError:
    # Only making a clip needs these. `--check` reads lists and files.
    np = None

ROOT = Path(__file__).resolve().parents[2]
PACKS = ROOT / 'src/content/packs'
LINES = ROOT / 'src/voice/lines.json'
WORLD_LINES = ROOT / 'src/voice/lines'
MANIFEST = ROOT / 'src/voice/manifest.json'
TIMINGS = ROOT / 'src/voice/timings'
MARKS = ROOT / 'src/voice/marks'
CLIPS = ROOT / 'src/assets/voice/en'

# The voice is Phonon, a small open model: these are its files. Who is speaking is a file of its own.
MODEL_FILES = ['model.q8.gguf', 'config.json', 'tokenizer.json']
# How much longer than its habit it takes over its words, in the model's own terms. Its habit is about 190 words a
# minute; at 0.4 it is unhurried, at about 150. Slower than that it is unsteady: a sentence read for a finger to follow
# was tried at 0.7 and at 1.6, and came with its first word drawn out, or with a stop in the middle.
LINE_PACE = 0.4
# How much one take may differ from the next. A take has a number, and the same number is the same take again.
LIVELINESS = 0.3
TAKES = 12
BITRATE = '48k'

# A word on its own is said at the end of these, and cut out at the silence before it. Said quite alone, about one word
# in five was heard as another ("mop" as "Mopsin"); as a sentence after a sentence, "Sun." was heard as "Sunday." The
# voice that measures says the same: the "t" makes sure that it, too, closes its mouth before the word.
CARRIER = 'The next word is that, {word}.'
# After a comma this one is somebody being spoken to ("that, man"), and is said with no silence before it to cut it at.
CARRIERS = {'man': 'The next word is that. {word}.'}
# The shortest silence that can be the one before the word, in seconds, and how far from where the word should begin.
PAUSE = 0.06
NEAR = 0.2

# How long a sound is made to last when it is drawn out, in seconds: the first sound of "sssun", and each sound of
# "mmmaaap". Nothing is made more than a few times as long as it was said. The last is only the quiet put round a word
# while it is worked on.
ONSET_LASTS = 0.5
SLOW_LASTS = {'vowel': 0.32, 'hiss': 0.32, 'voiced': 0.34}
AT_MOST = 4.0
EDGE = 0.03

# This speaker's short i is a little open, and before an n it is easily taken for a short e: cut out alone, "tin" was
# heard as "ten" in every take there was, "pin" mostly as "pen" and "chin" as "chen". In these words the vowel is moved
# to where the voice before this one had it: what is at the first of each pair of pitches is put at the second (in
# hertz). Towards its two ends it is moved less and less, for as long as SOFTLY says, so that it still runs into the
# sounds beside it.
LIFTED = {'chin', 'pin', 'tin'}
LIFT = [(590, 480), (2060, 2350), (3900, 3900)]
SOFTLY = 0.03

# Quieter than this part of a clip's loudest moment is no longer speech: fifty decibels. A soft f or th is
# forty-five under, and is cut off by asking for more. What the voice leaves between two sentences is sixty under.
QUIET = 1 / 316
# Between two sentences this speaker leaves half a second to seven tenths. About one line in thirty has twice that, and a
# child takes a line for finished when it is not: no silence inside a line is left longer than this, in seconds.
REST = 0.7
# A sentence with a finger under its words has nowhere to stop. One take of "A hen on a hut" stopped for a second after
# the hen; it was heard right, and its words would have lit up at the wrong moments. A take with a silence longer than
# this inside it, in seconds, is thrown away. (The mouth is closed for a t for up to a fifth of a second.)
HALT = 0.25
# The silence put round a clip before it is listened to, in seconds.
PAD = 0.5
# The breath between two beats of a word, in seconds.
BREATH = 0.28

# Words a recogniser may write instead, because they sound exactly the same.
SOUND_ALIKE = {
    'sun': {'son'}, 'nose': {'knows'}, 'mat': {'matt'}, 'ant': {'aunt'}, 'fin': {'finn'}, 'ring': {'wring'},
    'rain': {'reign', 'rein'}, 'seed': {'cede'}, 'axe': {'ax'}, 'ink': {'inc'}, 'net': {'nett'}, 'pin': {'pinn'},
    'tin': {'tinn'}, 'cot': {'caught', 'cott'}, 'hut': {'hutt'}, 'ram': {'ramm'}, 'pan': {'pann'}, 'can': {'cann'},
    'sock': {'soc'}, 'one': {'won'}, 'two': {'too', 'to'}, 'four': {'for'}, 'eight': {'ate'}, 'bell': {'belle'},
    'log': {'logue'},
}  # fmt: skip
KINDS = {
    'lines': 'line', 'read': 'read', 'words': 'word', 'onsets': 'onset', 'slow': 'slow', 'beats': 'beats',
    'sounds': 'sound',
}  # fmt: skip

# What the voice says wrongly as it is written, a word or several, and how it is written for it instead. Only the voice
# is given the other spelling: what is shown is the line, and what is heard is held to the line. "Paused." was heard as
# "poused". The three yums were three, and were counted as four or five until they were said closer together.
SAID_AS = {'Paused.': 'Paused!', 'Yum, yum, yum': 'Yum-yum-yum'}

NUMBERS = ['zero', 'one', 'two', 'three', 'four', 'five', 'six', 'seven', 'eight', 'nine', 'ten', 'eleven', 'twelve']


def wanted():
    """Every clip the game asks for: key -> (group, kind, text)."""
    clips = {}

    def add(key, group, kind, text):
        if key in clips and clips[key][2] != text:
            raise SystemExit(f'"{key}" is asked for twice with different words.')
        clips[key] = (group, kind, text)

    for path in sorted(PACKS.glob('*.json')):
        pack = json.loads(path.read_text())
        for key, text in pack['strings']['en'].items():
            add(key, pack['world'], 'line', text)
    for path in [LINES, *sorted(WORLD_LINES.glob('*.json'))]:
        for group, kinds in json.loads(path.read_text())['groups'].items():
            for section, entries in kinds.items():
                for key, text in entries.items():
                    add(key, group, KINDS[section], text)
    for key in clips:
        if not re.fullmatch(r'[a-z0-9]+(?:[.-][a-z0-9]+)*', key):
            raise SystemExit(f'"{key}" cannot be a file name.')
    return clips


def plain(text):
    """Words only, the way they are compared: no capitals, no punctuation, numerals spelt out."""
    words = re.sub(r"[^a-z0-9' ]+", ' ', text.lower().replace('’', "'")).split()
    return ' '.join(NUMBERS[int(word)] if word.isdigit() and int(word) < len(NUMBERS) else word for word in words)


def for_the_voice(text):
    """A sentence as the voice is given it: as written, but for the words it says wrongly that way."""
    for word, spelt in SAID_AS.items():
        text = re.sub(rf'(?<!\w){re.escape(word)}(?!\w)', spelt, text)
    return text


def same_words(heard, wanted):
    """The same words, however the recogniser chose to space them: "sand castle" is "sandcastle"."""
    return heard == wanted or heard.replace(' ', '') == wanted.replace(' ', '')


def clip_path(group, key):
    return CLIPS / group / f'{key}.mp3'


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def load_manifest():
    if MANIFEST.exists():
        return json.loads(MANIFEST.read_text())
    return {'clips': {}}


def stale(clips, manifest):
    """What is missing or out of date, and what is left over."""
    todo = []
    for key, (group, kind, text) in clips.items():
        entry = manifest['clips'].get(key)
        path = clip_path(group, key)
        if entry is None or entry['text'] != text or entry['kind'] != kind or entry['group'] != group:
            todo.append(key)
        elif not path.exists() or sha256(path) != entry['sha256']:
            todo.append(key)
    leftover = [key for key in manifest['clips'] if key not in clips]
    files = {clip_path(group, key) for key, (group, _, _) in clips.items()}
    strays = [path for path in sorted(CLIPS.glob('*/*.mp3')) if path not in files]
    return todo, leftover, strays


# ----------------------------------------------------------------------------------------------------------------------
# Where in a word its sounds are.
# ----------------------------------------------------------------------------------------------------------------------


class NotMade(Exception):
    """A clip that cannot be made as it is asked for, and why."""


# How the measuring synthesiser speaks: slowly, and in exactly the same way each time.
MEASURED_AT = {'length_scale': 1.2, 'noise_scale': 0, 'noise_w_scale': 0}

# How it writes a word down, as far as taking one apart needs to know: the marks that are not sounds; the vowels
# (each run of them is the middle of one beat), the hisses and the stops; and the pairs written as two that are one.
STRESS = 'ˈˌ'
LONG = 'ː'
VOWELS = set('aɑæɐəɚɜɝɛeiɪoɔɒuʊʌ')
HISSES = set('fsʃθh')
STOPS = set('pbtdkɡg')
ONE_SOUND = {('t', 'ʃ'), ('d', 'ʒ')}


class Measure:
    """The synthesiser that knows where its own sounds are. Nothing it says is kept: only the times."""

    def __init__(self, path):
        from piper_tts import PiperVoice, SynthesisConfig

        # Without the `onnx` package it loads all the same and says nothing of where its sounds are.
        self.voice = PiperVoice.load(path, include_alignments=True)
        self.rate = self.voice.config.sample_rate
        self.config = SynthesisConfig(**MEASURED_AT)

    def say(self, text):
        """One sentence, and for each sound of it the samples that are its: (audio, [(sound, start, end)])."""
        chunks = list(self.voice.synthesize(text, self.config, include_alignments=True))
        if len(chunks) != 1 or chunks[0].phoneme_alignments is None:
            raise NotMade(
                'The measuring voice did not say which samples belong to which sound. That needs the onnx package '
                '(scripts/voice/requirements.txt) and a sentence said in one piece.'
            )
        spans, at = [], 0
        for each in chunks[0].phoneme_alignments:
            spans.append((each.phoneme, at, at + each.num_samples))
            at += each.num_samples
        return chunks[0].audio_float_array, spans

    def words(self, text):
        """A sentence, and when each of its words begins, in seconds."""
        audio, spans = self.say(text)
        starts, fresh = [], True
        for sound, start, _ in spans:
            if sound in '^$':
                continue
            if sound in ' .,!?':
                fresh = True
            elif fresh:
                starts.append(start / self.rate)
                fresh = False
        if len(starts) != len(plain(text).split()):
            raise NotMade(f'"{text}" has {len(plain(text).split())} words; the measuring voice says {len(starts)}.')
        return audio, starts

    @cache
    def word(self, word):
        """The carrier with a word at its end, and the sounds of the word in order: (audio, [(as written, start, what
        it is)]), in seconds.

        A stress mark belongs to the sound after it and a length mark to the vowel before it; vowels that run
        together are one sound, and so are the two letters a "ch" is written with.
        """
        audio, spans = self.say(CARRIERS.get(word, CARRIER).format(word=word))
        alone = [phoneme for phoneme in self.voice.phonemize(word)[0] if phoneme not in '.,!? ']
        stop = max(index for index, (phoneme, _, _) in enumerate(spans) if phoneme == '.')
        sounds, stressed = [], None
        for phoneme, start, _ in spans[stop - len(alone) : stop]:
            if phoneme in STRESS:
                stressed = start if stressed is None else stressed
                continue
            kinds = [('vowel', VOWELS), ('hiss', HISSES), ('stop', STOPS)]
            what = next((kind for kind, these in kinds if phoneme in these), 'voiced')
            if sounds and stressed is None:
                written, began, before = sounds[-1]
                if phoneme == LONG or what == before == 'vowel' or (written[-1], phoneme) in ONE_SOUND:
                    sounds[-1] = (written + phoneme, began, before)
                    continue
            sounds.append((phoneme, (start if stressed is None else stressed) / self.rate, what))
            stressed = None
        return audio, sounds


def spells_of(audio, rate):
    """The spells of sound in a recording: where each begins and ends, in samples. A click is not one."""
    frame = rate // 100
    level = np.sqrt(np.mean(audio[: len(audio) // frame * frame].reshape(-1, frame) ** 2, axis=1))
    loud = np.concatenate([[False], level >= max(5e-4, QUIET * float(level.max(initial=0))), [False]])
    edges = np.nonzero(np.diff(loud))[0].reshape(-1, 2)
    return [(int(start) * frame, int(end) * frame) for start, end in edges if end - start >= 3]


HEARD_AT = 16000
STEP = 80


def outline(audio, rate):
    """The shape of the sound, two hundred times a second: what a voice is doing with its mouth, and not its pitch."""
    from scipy.fft import dct

    step = gcd(HEARD_AT, rate)
    sound = resample_poly(np.asarray(audio, dtype=np.float64), HEARD_AT // step, rate // step)
    sound = np.pad(sound, 200)
    sound = np.append(sound[0], sound[1:] - 0.97 * sound[:-1])
    frames = np.lib.stride_tricks.sliding_window_view(sound, 400)[::STEP] * np.hanning(400)
    # Forty bands, spaced as an ear spaces them.
    ear = np.linspace(2595 * np.log10(1 + 80 / 700), 2595 * np.log10(1 + 7600 / 700), 42)
    edges = 700 * (10 ** (ear / 2595) - 1)
    pitches = np.fft.rfftfreq(512, 1 / HEARD_AT)
    bands = [
        np.clip(np.minimum((pitches - low) / (middle - low), (high - pitches) / (high - middle)), 0, None)
        for low, middle, high in zip(edges, edges[1:], edges[2:])
    ]
    power = np.abs(np.fft.rfft(frames, 512)) ** 2 @ np.array(bands).T
    shape = dct(np.log(power + 1e-5 * power.max()), norm='ortho')[:, :13]
    shape = (shape - shape.mean(0)) / (shape.std(0) + 1e-6)
    around = np.pad(shape, ((4, 4), (0, 0)), mode='edge')
    change = around[6:-2] - around[2:-6] + 2 * (around[8:] - around[:-8])
    both = np.hstack([shape, 0.6 * change / (change.std(0) + 1e-6)])
    return both / np.linalg.norm(both, axis=1, keepdims=True)


def laid_against(known, known_rate, other, other_rate):
    """Two sayings of the same words, laid against each other: which moment of the second is which of the first.

    Every hundredth part of one is matched to one of the other, in order, so that what is matched is as alike as it
    can be. Tried on two voices that both say where their sounds are, it put the beginning of a sound twenty
    milliseconds from where it was, in the middle of the range, and nine times in ten within sixty.
    """
    first, second = outline(known, known_rate), outline(other, other_rate)
    cost = 1 - first @ second.T
    rows, columns = cost.shape
    total = np.full((rows + 1, columns + 1), np.inf)
    total[0, 0] = 0
    came = np.zeros((rows + 1, columns + 1), dtype=np.int8)
    for corner in range(2, rows + columns + 1):
        i = np.arange(max(1, corner - columns), min(rows, corner - 1) + 1)
        j = corner - i
        here = cost[i - 1, j - 1]
        # On in both; or on in one while the other waits, which costs a little, so that neither waits for nothing.
        waits = 1.1 * here + 0.15
        ways = np.stack([total[i - 1, j - 1] + 2 * here, total[i - 1, j] + waits, total[i, j - 1] + waits])
        best = ways.argmin(0)
        total[i, j] = ways[best, np.arange(len(i))]
        came[i, j] = best
    pairs, i, j = [], rows, columns
    while i > 0 and j > 0:
        pairs.append((i - 1, j - 1))
        way = came[i, j]
        i, j = i - (way != 2), j - (way != 1)
    pairs = np.array(pairs[::-1])
    moments = np.unique(pairs[:, 0])
    matched = np.array([np.median(pairs[pairs[:, 0] == moment, 1]) for moment in moments])
    return lambda at: float(np.interp(at * HEARD_AT / STEP, moments, matched)) * STEP / HEARD_AT


# ----------------------------------------------------------------------------------------------------------------------
# Drawing a sound out.
# ----------------------------------------------------------------------------------------------------------------------


def drawn_out(audio, rate, sounds, lasts, lifted=False):
    """A word with its sounds made to last as long as `lasts` says, in seconds: (audio, where each now begins).

    What was said is taken apart, two hundred times a second, into its pitch, its colour and its breath, and put
    together again with the middle of each sound gone through more slowly (WORLD, by way of pyworld). The two ends of
    a sound are left as they were, so that it still runs into the next one; and so is a stop (p, t, k), which is a
    silence and a burst, and cannot be held. Laying the same short pieces of sound down several times over was tried
    first, and turned the creak at the end of a vowel into a rattle.

    With `lifted`, its vowel is moved as well, as LIFT says.
    """
    import pyworld

    sound = np.pad(audio.astype(np.float64), int(rate * EDGE))
    pitch, moments = pyworld.harvest(sound, rate)
    colour = np.log(pyworld.cheaptrick(sound, pitch, moments, rate))
    breath = pyworld.d4c(sound, pitch, moments, rate)

    if lifted:
        hertz = np.linspace(0, rate / 2, colour.shape[1])
        here, there = zip((0, 0), *LIFT, (rate / 2, rate / 2))
        away = np.interp(hertz, there, here) - hertz
        for _, start, end, what in sounds:
            if what == 'vowel':
                inside = np.minimum(moments - EDGE - start, end - moments + EDGE)
                for index in np.nonzero(inside > -SOFTLY)[0]:
                    from_where = hertz + away * min(1, 1 + inside[index] / SOFTLY)
                    colour[index] = np.interp(from_where, hertz, colour[index])

    # Which moment of the old is heard at which moment of the new.
    old, new, starts = [0.0, EDGE], [0.0, EDGE], []
    for (_, start, end, what), last in zip(sounds, lasts):
        length = end - start
        longer = 0 if what == 'stop' else max(0, min(last, AT_MOST * length) - length)
        starts.append(new[-1] - EDGE)
        for part, extra in ((0.2, 0), (0.55, longer), (0.25, 0)):
            old.append(old[-1] + part * length)
            new.append(new[-1] + part * length + extra)
    rest = len(sound) / rate - old[-1]
    old.append(old[-1] + rest)
    new.append(new[-1] + rest)

    step = moments[1] - moments[0]
    at = np.interp(np.arange(0, new[-1], step), new, old) / step
    before = np.minimum(at.astype(int), len(moments) - 2)
    part = np.clip(at - before, 0, 1)
    # Between two moments that both have a pitch, the pitch is between theirs; otherwise it is the nearer one's.
    first, second = pitch[before], pitch[before + 1]
    between = np.where((first > 0) & (second > 0), first + (second - first) * part, np.where(part < 0.5, first, second))
    part = part[:, None]
    slower = pyworld.synthesize(
        between,
        np.exp(colour[before] * (1 - part) + colour[before + 1] * part),
        breath[before] * (1 - part) + breath[before + 1] * part,
        rate,
        step * 1000,
    )
    edge = int(rate * EDGE)
    return slower[edge : len(slower) - edge].astype(np.float32), starts


# ----------------------------------------------------------------------------------------------------------------------
# Making clips.
# ----------------------------------------------------------------------------------------------------------------------


class Studio:
    """The voice, the one that measures it, and the recogniser, loaded once."""

    def __init__(self, voice, speaker, measure, listener):
        import ptts
        from faster_whisper import WhisperModel

        ptts.set_num_threads(1)
        self.voice = ptts.TTS(str(voice), lang='en', quant='q8')
        self.voice.add_voice('speaker', str(speaker))
        self.rate = self.voice.sample_rate
        self.measure = Measure(str(measure))
        self.listener = WhisperModel(str(listener), device='cpu', compute_type='int8', cpu_threads=1)

    def say(self, text, pace, take):
        self.voice.set_conditions({'duration_delta': str(pace)})
        return self.voice.synth(text, voice='speaker', seed=take, temperature=LIVELINESS)

    def listened_to(self, audio, **how):
        """What the recogniser makes of a recording, with some silence put round it: it hears the ends better so."""
        step = gcd(HEARD_AT, self.rate)
        sound = resample_poly(audio, HEARD_AT // step, self.rate // step).astype(np.float32)
        silence = np.zeros(int(HEARD_AT * PAD), dtype=np.float32)
        segments, _ = self.listener.transcribe(
            np.concatenate([silence, sound, silence]),
            language='en',
            beam_size=5,
            condition_on_previous_text=False,
            **how,
        )
        return list(segments)

    def heard(self, audio):
        """What the recogniser hears."""
        return plain(' '.join(segment.text for segment in self.listened_to(audio, without_timestamps=True)))

    def heard_at(self, audio):
        """When the recogniser hears each word begin, in seconds: a rough opinion, a tenth or two out."""
        segments = self.listened_to(audio, word_timestamps=True)
        return [word.start - PAD for segment in segments for word in segment.words]

    @staticmethod
    def same_word(heard, word):
        target = plain(word)
        return heard == target or heard in SOUND_ALIKE.get(target, set())

    def levelled(self, cut):
        """At one loudness for every clip: the level of its loudest tenth of a second, brought to the same mark."""
        cut = cut.astype(np.float32).copy()
        window = max(1, int(self.rate * 0.1))
        power = np.convolve(cut**2, np.ones(window) / window, mode='valid') if len(cut) > window else cut**2
        loudest = float(np.sqrt(power.max())) if len(cut) else 0.0
        if loudest > 0:
            cut *= 0.2 / loudest
        peak = float(np.abs(cut).max()) if len(cut) else 0.0
        if peak > 0.97:
            cut *= 0.97 / peak
        return cut

    def faded(self, cut, rise=0.005, fall=0.04):
        """With its two ends brought to nothing, so that a cut makes no click."""
        cut = cut.astype(np.float32).copy()
        up, down = min(len(cut), int(self.rate * rise)), min(len(cut), int(self.rate * fall))
        cut[:up] *= np.linspace(0, 1, up, dtype=np.float32)
        cut[len(cut) - down :] *= np.linspace(1, 0, down, dtype=np.float32)
        return cut

    def ends(self, audio, lead=0.02, tail=0.08):
        """Where the sound in a recording begins and ends, with a little room either side: (begin, end), in samples."""
        spells = spells_of(audio, self.rate)
        if not spells:
            return 0, len(audio)
        return max(0, spells[0][0] - int(self.rate * lead)), min(len(audio), spells[-1][1] + int(self.rate * tail))

    def finished(self, audio):
        """Without the silence at either end, faded in and out, and at one loudness for every clip."""
        begin, end = self.ends(audio)
        return self.levelled(self.faded(audio[begin:end]))

    def silences(self, audio):
        """Where nothing is said between the first sound and the last: (begin, end), in samples."""
        spells = spells_of(audio, self.rate)
        return [(before[1], after[0]) for before, after in zip(spells, spells[1:])]

    def rested(self, audio):
        """With every silence inside it that is longer than a rest cut down to one, out of its middle."""
        rest = int(self.rate * REST)
        pieces, at = [], 0
        for begin, end in self.silences(audio):
            if end - begin > rest:
                pieces.append(audio[at : begin + rest // 2])
                at = end - (rest - rest // 2)
        return np.concatenate([*pieces, audio[at:]])

    def sentence(self, text, takes):
        """The first of a few takes that is heard right; failing that, the last one."""
        for take in takes:
            clip = self.finished(self.rested(self.say(for_the_voice(text), LINE_PACE, take)))
            heard = self.heard(clip)
            check = 'matches' if same_words(heard, plain(text)) else 'differs'
            if check == 'matches':
                break
        return clip, heard, check, take

    def read(self, text, takes):
        """A sentence read aloud, and where in it each of its words begins.

        Two things have an opinion of when a word begins: the voice that measures, and the recogniser. They come by it
        in different ways, and where they are far apart one of them is wrong. So every take is made, and of those that
        are heard right and do not stop half way the one is kept in which the two are nearest each other.
        """
        known, starts = self.measure.words(text)
        best, least = None, None
        for take in takes:
            clip = self.finished(self.say(for_the_voice(text), LINE_PACE, take))
            if any(end - begin > HALT * self.rate for begin, end in self.silences(clip)):
                continue
            heard = self.heard(clip)
            check = 'matches' if same_words(heard, plain(text)) else 'differs'
            there = laid_against(known, self.measure.rate, clip, self.rate)
            marks, times = [there(start) for start in starts], self.heard_at(clip)
            # Of the first word the recogniser says only that it is the first; how soon it comes is known without it.
            apart = [marks[0], *(abs(mark - time) for mark, time in zip(marks[1:], times[1:]))]
            fault = (check != 'matches', max(apart) if len(times) == len(marks) else 9.0)
            if best is None or fault < least:
                best = clip, heard or '(nothing)', check, take, [round(mark, 2) for mark in marks]
                least = fault
        if best is None:
            raise NotMade('it was never read without a stop in the middle of it.')
        return best

    def alone(self, word, take):
        """A word said at the end of the carrier: (the word, cut out; the sounds in it; all that was said).

        The sounds are as `Measure.word` has them, but where they are in this saying: (as written, start, end, what it
        is). The word begins where the silence before it ends, which for a soft s or f is well before a synthesiser
        would say it does. `None` when there is no silence there to cut it at.
        """
        audio = self.say(CARRIERS.get(word, CARRIER).format(word=for_the_voice(word)), LINE_PACE, take)
        known, sounds = self.measure.word(word)
        there = laid_against(known, self.measure.rate, audio, self.rate)
        starts = [there(start) for _, start, _ in sounds]
        spells = spells_of(audio, self.rate)
        silences = [
            (abs(after[0] / self.rate - starts[0]), after[0])
            for before, after in zip(spells, spells[1:])
            if after[0] - before[1] >= PAUSE * self.rate
        ]
        away, begin = min(silences, default=(NEAR, 0))
        if away >= NEAR:
            return None
        end = spells[-1][1]
        starts = [0.0, *(start - begin / self.rate for start in starts[1:])]
        ends = [*starts[1:], (end - begin) / self.rate]
        found = [(name, start, stop, what) for (name, _, what), start, stop in zip(sounds, starts, ends)]
        if any(stop - start < 0.01 for _, start, stop, _ in found):
            return None
        return audio[begin : end + int(self.rate * 0.08)], found, audio

    def best_of(self, word, takes, make):
        """Say a word again and again until what is made of it is heard right; failing that, the best there was.

        `make` is given the word and its sounds and says what the clip is, what of it to listen to (the clip, unless
        something is put into it that a recogniser cannot follow), and the marks that go with it, if any.
        """
        best, least = None, 3
        for take in takes:
            said = self.alone(word, take)
            if said is None:
                continue
            cut, sounds, whole = said
            clip, to_hear, *marks = make(cut, sounds)
            heard = self.heard(to_hear)
            if self.same_word(heard, word):
                return clip, heard, 'matches', take, *marks
            # Not from the clip. From the word before anything was done to it, then? Or from the word in its place?
            if self.same_word(self.heard(cut), word):
                doubt = 1
            elif self.same_word(' '.join(self.heard(whole).split()[-1:]), word):
                doubt = 2
            else:
                doubt = 3
            if best is None or doubt < least:
                best = (clip, heard or '(nothing)', 'differs' if doubt == 3 else 'in-sentence', take, *marks)
                least = doubt
        if best is None:
            raise NotMade('it was never said with a silence before it to cut it at.')
        return best

    def word(self, text, takes):
        def make(cut, sounds):
            if text in LIFTED:
                cut, _ = drawn_out(cut, self.rate, sounds, [0] * len(sounds), lifted=True)
            clip = self.levelled(self.faded(cut))
            return clip, clip

        return self.best_of(text, takes, make)

    def onset(self, text, takes):
        """A word with its first sound drawn out."""

        def make(cut, sounds):
            if sounds[0][3] == 'stop':
                raise NotMade(f'"{text}" begins with a stop, which cannot be drawn out.')
            clip, _ = drawn_out(cut, self.rate, sounds, [ONSET_LASTS, *[0] * (len(sounds) - 1)])
            clip = self.levelled(self.faded(clip))
            return clip, clip

        return self.best_of(text, takes, make)

    def slow(self, text, takes):
        """A word said slowly, written "m-a-p", and where in it each of its sounds begins."""
        word = text.replace('-', '')

        def make(cut, sounds):
            if len(sounds) != text.count('-') + 1:
                said = ' '.join(sound[0] for sound in sounds)
                raise NotMade(f'"{text}" is written as {text.count("-") + 1} sounds; the measuring voice says: {said}')
            lasts = [SLOW_LASTS.get(sound[3], 0) for sound in sounds]
            clip, starts = drawn_out(cut, self.rate, sounds, lasts, lifted=word in LIFTED)
            clip = self.levelled(self.faded(clip))
            return clip, clip, [round(start, 2) for start in starts]

        return self.best_of(word, takes, make)

    def beats(self, text, takes):
        """A word said in its beats, written "el-e-phant": the word as it is said, with a breath where each ends.

        Each run of vowels is the middle of a beat. Of the consonants between two of them one goes with the beat
        that follows, and of more than one the first stays behind: "um | brel | la".
        """

        def make(cut, sounds):
            middles = [index for index, sound in enumerate(sounds) if sound[3] == 'vowel']
            if len(middles) != text.count('-') + 1:
                said = ' '.join(sound[0] for sound in sounds)
                raise NotMade(f'"{text}" is written in {text.count("-") + 1} beats; the measuring voice says: {said}')
            firsts = [0]
            for here, there in zip(middles, middles[1:]):
                between = there - here - 1
                firsts.append(there if between == 0 else here + 1 if between == 1 else here + 2)
            edges = [*(int(sounds[first][1] * self.rate) for first in firsts), len(cut)]
            breath = np.zeros(int(self.rate * BREATH), dtype=np.float32)
            pieces, marks, at = [], [], 0
            for index, (start, end) in enumerate(zip(edges, edges[1:])):
                last = index == len(firsts) - 1
                piece = self.faded(cut[start:end], fall=0.04 if last else 0.012)
                marks.append(round(at / self.rate, 2))
                pieces += [piece] if last else [piece, breath]
                at += len(piece) + len(breath)
            # Listened to before the breaths go in: with them a recogniser hears three short words, or none.
            return self.levelled(np.concatenate(pieces)), self.levelled(self.faded(cut)), marks

        return self.best_of(text.replace('-', ''), takes, make)

    def sound(self, text, takes):
        """A sound that is not speech, from its recipe."""
        recipe = RECIPES.get(text)
        if recipe is None:
            raise NotMade(f'There is no recipe for a sound called "{text}".')
        return self.finished(recipe(np, self.rate).astype(np.float32)), '', 'made', 1

    def write(self, audio, path):
        path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.TemporaryDirectory() as scratch:
            source = Path(scratch) / 'clip.wav'
            with wave.open(str(source), 'wb') as file:
                file.setnchannels(1)
                file.setsampwidth(2)
                file.setframerate(self.rate)
                file.writeframes((np.clip(audio, -1, 1) * 32767).astype(np.int16).tobytes())
            subprocess.run(
                ['ffmpeg', '-v', 'error', '-y', '-i', str(source), '-ac', '1', '-ar', str(self.rate),
                 '-codec:a', 'libmp3lame', '-b:a', BITRATE, '-write_xing', '0', '-id3v2_version', '0',
                 '-map_metadata', '-1', '-fflags', '+bitexact', '-flags:a', '+bitexact', str(path)],
                check=True,
            )  # fmt: skip
        return len(audio) / self.rate

    def make(self, group, key, kind, text, first):
        """One clip, made and written down: what goes into the manifest for it."""
        making = getattr(self, 'sentence' if kind == 'line' else kind)
        clip, heard, check, take, *marks = making(text, range(first, first + TAKES))
        path = clip_path(group, key)
        seconds = self.write(clip, path)
        entry = {
            'group': group,
            'kind': kind,
            'text': text,
            'file': str(path.relative_to(ROOT)),
            'bytes': path.stat().st_size,
            'seconds': round(seconds, 2),
            'sha256': sha256(path),
            'heard': heard,
            'check': check,
            # Which take it is: the same number is the same saying of it.
            'take': take,
            # Whether a person has listened to this clip and passed it: null until one has.
            'reviewed': None,
        }
        if marks:
            # When each word, beat or sound of the clip begins: seconds from its start.
            entry['marks'] = marks[0]
        return entry


# One studio for each of the processes that make clips.
_studio = None


def open_studio(*models):
    global _studio
    _studio = Studio(*models)


def make_in_studio(*clip):
    return _studio.make(*clip)


def save(manifest, clips):
    manifest['clips'] = {key: manifest['clips'][key] for key in sorted(manifest['clips'])}
    MANIFEST.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + '\n')
    TIMINGS.mkdir(parents=True, exist_ok=True)
    groups = {}
    for key, (group, _, _) in clips.items():
        entry = manifest['clips'].get(key)
        if entry:
            groups.setdefault(group, {})[key] = entry['seconds']
    for group, timings in groups.items():
        path = TIMINGS / f'{group}.json'
        path.write_text(json.dumps({key: timings[key] for key in sorted(timings)}, indent=2) + '\n')
    # Where each beat or sound of a clip begins, for the clips that have them to follow.
    marked = {}
    for key, (group, _, _) in clips.items():
        entry = manifest['clips'].get(key)
        if entry and entry.get('marks') is not None:
            marked.setdefault(group, {})[key] = entry['marks']
    MARKS.mkdir(parents=True, exist_ok=True)
    for path in MARKS.glob('*.json'):
        if path.stem not in marked:
            path.unlink()
    for group, marks in marked.items():
        (MARKS / f'{group}.json').write_text(json.dumps({key: marks[key] for key in sorted(marks)}) + '\n')


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--voice', help=f'the voice: a folder with {", ".join(MODEL_FILES)}')
    parser.add_argument('--speaker', help='who is speaking: one of the .safetensors files published for that voice')
    parser.add_argument('--measure', help='the voice that knows where its sounds are (.onnx, beside its .onnx.json)')
    parser.add_argument('--listener', help='the speech recogniser (a faster-whisper model directory)')
    parser.add_argument('--only', nargs='*', default=None, help='make only these clips, if they need making')
    parser.add_argument('--again', nargs='*', default=[], help='make these clips afresh, from the take after the last')
    parser.add_argument('--prune', action='store_true', help='delete clips nothing asks for')
    parser.add_argument('--check', action='store_true', help='make nothing; fail if anything is out of date')
    parser.add_argument('--at-once', type=int, default=1, help='how many to make at a time (each needs a processor)')
    args = parser.parse_args()

    clips = wanted()
    manifest = load_manifest()
    todo, leftover, strays = stale(clips, manifest)

    if args.check:
        for key in todo:
            print(f'needs making: {key}')
        for key in leftover:
            print(f'in the manifest but not asked for: {key}')
        for path in strays:
            print(f'a clip nothing asks for: {path.relative_to(ROOT)}')
        if todo or leftover or strays:
            raise SystemExit(1)
        print(f'{len(clips)} clips, all present and as the manifest says.')
        return

    if args.prune:
        for key in leftover:
            del manifest['clips'][key]
        for path in strays:
            path.unlink()
            print(f'deleted {path.relative_to(ROOT)}')

    todo = sorted(set(todo) | set(args.again))
    if args.only is not None:
        todo = [key for key in todo if key in args.only]
    unknown = [key for key in todo if key not in clips]
    if unknown:
        raise SystemExit(f'Not asked for by anything: {", ".join(unknown)}')
    if not todo:
        save(manifest, clips)
        print(f'{len(clips)} clips, nothing to make.')
        return
    if not (args.voice and args.speaker and args.measure and args.listener):
        raise SystemExit(f'{len(todo)} clips need making: give --voice, --speaker, --measure and --listener.')
    if np is None:
        raise SystemExit('To make clips, install what is in scripts/voice/requirements.txt first.')

    speaker, measure = Path(args.speaker), Path(args.measure)
    before = manifest.get('voice', {}).get('speaker', speaker.stem)
    if before != speaker.stem:
        raise SystemExit(f'The clips there are were said by {before}. For a new voice, delete the manifest first.')
    manifest['voice'] = {
        'speaker': speaker.stem,
        'madeWith': f'ptts {version("ptts")}, run ahead of time; nothing is synthesised in the game',
        'model': MODEL_FILES[0],
        'modelSha256': sha256(Path(args.voice) / MODEL_FILES[0]),
        'modelFrom': 'gradium/phonon-31m-en on Hugging Face (Apache-2.0)',
        'speakerSha256': sha256(speaker),
        'speakerFrom': 'gradium/phonon-voices on Hugging Face (Apache-2.0); no recording of a real person, it says',
        'settings': {
            'linePace': LINE_PACE, 'liveliness': LIVELINESS, 'carrier': CARRIER,
        },  # fmt: skip
        'format': f'MP3, mono, {BITRATE}',
        'measuredWith': f'piper-tts {version("piper-tts")}, voice {measure.name}: when a sound begins; it is not heard',
        'checkedWith': f'faster-whisper {version("faster-whisper")}, model {Path(args.listener).name}',
    }
    differs, not_made = 0, []
    models = (args.voice, speaker, measure, args.listener)
    with ProcessPoolExecutor(args.at_once, initializer=open_studio, initargs=models) as pool:
        making = {}
        for key in todo:
            group, kind, text = clips[key]
            # Asked for again, a clip begins from the take after the one it has: the same take is the same saying.
            first = manifest['clips'][key]['take'] + 1 if key in args.again and key in manifest['clips'] else 1
            making[pool.submit(make_in_studio, group, key, kind, text, first)] = key
        for index, made in enumerate(as_completed(making), start=1):
            key = making[made]
            try:
                entry = manifest['clips'][key] = made.result()
            except NotMade as reason:
                not_made.append(f'{key}: {reason}')
                continue
            check = entry['check']
            differs += check == 'differs'
            how = f'{check:11} {key:36} {entry["seconds"]:4.1f}s  take {entry["take"]:2}  "{entry["text"]}"'
            told = '' if check == 'matches' else f'  heard: "{entry["heard"]}"'
            print(f'[{index}/{len(todo)}] {how}{told}', flush=True)
            if index % 20 == 0:
                save(manifest, clips)
    save(manifest, clips)
    size = sum(entry['bytes'] for entry in manifest['clips'].values()) / 1024
    print(f'{len(todo) - len(not_made)} made; {differs} heard differently.')
    print(f'{len(manifest["clips"])} clips in all, {size:.0f} kB.')
    if not_made:
        raise SystemExit('Not made:\n  ' + '\n  '.join(not_made))


# ----------------------------------------------------------------------------------------------------------------------
# Sounds that are not speech. Each recipe is a few lines of arithmetic: there is no recording behind any of them.
# They are instruments of the game's own — the drum in the picture makes this sound because the game says so — and
# not imitations to be recognised from life.
# ----------------------------------------------------------------------------------------------------------------------


def _envelope(np, length, rate, attack=0.004, decay=6.0):
    t = np.arange(length) / rate
    return np.minimum(1, t / attack) * np.exp(-decay * t)


def _noise(np, length, seed):
    return np.random.default_rng(seed).standard_normal(length)


def _band(np, signal, rate, low, high):
    """Keep what lies between two frequencies, by zeroing the rest of the spectrum."""
    spectrum = np.fft.rfft(signal)
    freqs = np.fft.rfftfreq(len(signal), 1 / rate)
    spectrum[(freqs < low) | (freqs > high)] = 0
    return np.fft.irfft(spectrum, len(signal))


def drum(np, rate):
    """One low thump: a note that falls as it dies away, with the tap of the stick at the front."""
    length = int(rate * 0.5)
    t = np.arange(length) / rate
    pitch = 62 + 90 * np.exp(-18 * t)
    body = np.sin(2 * np.pi * np.cumsum(pitch) / rate) * _envelope(np, length, rate, decay=9)
    tap = _band(np, _noise(np, length, 1), rate, 900, 5000) * _envelope(np, length, rate, attack=0.001, decay=120)
    return body + 0.35 * tap


def bell(np, rate):
    """One clear ring: a few notes that do not quite agree, the high ones dying first."""
    length = int(rate * 1.1)
    t = np.arange(length) / rate
    partials = [(1, 1.0, 3.5), (2.76, 0.5, 5), (5.4, 0.28, 8), (8.93, 0.14, 12)]
    return sum(level * np.sin(2 * np.pi * 880 * ratio * t) * _envelope(np, length, rate, decay=decay)
               for ratio, level, decay in partials)


def shaker(np, rate):
    """Two short rustles: there and back."""
    length = int(rate * 0.55)
    out = np.zeros(length)
    for start, level in ((0.0, 1.0), (0.2, 0.85)):
        burst = int(rate * 0.16)
        grain = _band(np, _noise(np, burst, 7 + int(start * 100)), rate, 3500, 9500)
        t = np.arange(burst) / rate
        shape = np.minimum(1, t / 0.03) * np.exp(-22 * np.maximum(0, t - 0.03))
        at = int(rate * start)
        out[at : at + burst] += level * grain * shape
    return out


def whistle(np, rate):
    """One breathy toot that lifts a little at the end."""
    length = int(rate * 0.55)
    t = np.arange(length) / rate
    pitch = 1750 + 120 * np.clip((t - 0.3) / 0.25, 0, 1) + 14 * np.sin(2 * np.pi * 6 * t)
    tone = np.sin(2 * np.pi * np.cumsum(pitch) / rate)
    breath = 0.12 * _band(np, _noise(np, length, 3), rate, 1500, 6000)
    shape = np.minimum(1, t / 0.03) * np.minimum(1, (0.55 - t) / 0.08)
    return (tone + breath) * shape


def bird(np, rate):
    """Three quick chirps, each sliding upwards."""
    length = int(rate * 0.75)
    out = np.zeros(length)
    for start in (0.0, 0.22, 0.44):
        chirp = int(rate * 0.13)
        t = np.arange(chirp) / rate
        pitch = 2600 + 1700 * (t / 0.13) ** 0.7
        shape = np.sin(np.pi * t / 0.13) ** 2
        at = int(rate * start)
        out[at : at + chirp] += np.sin(2 * np.pi * np.cumsum(pitch) / rate) * shape
    return out


def clock(np, rate):
    """Tick, tock, tick, tock: two small knocks, one a little lower than the other."""
    length = int(rate * 1.15)
    out = np.zeros(length)
    for index, start in enumerate((0.0, 0.3, 0.6, 0.9)):
        knock = int(rate * 0.06)
        centre = 2300 if index % 2 == 0 else 1500
        grain = _band(np, _noise(np, knock, 20 + index), rate, centre - 500, centre + 500)
        t = np.arange(knock) / rate
        at = int(rate * start)
        out[at : at + knock] += grain * np.exp(-90 * t)
    return out


RECIPES = {'drum': drum, 'bell': bell, 'shaker': shaker, 'whistle': whistle, 'bird': bird, 'clock': clock}


if __name__ == '__main__':
    sys.exit(main())
