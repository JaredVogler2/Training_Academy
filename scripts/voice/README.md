# Making the voice

Every line a child hears is a small sound file made ahead of time and kept in the repository. The game plays those
files; it never synthesises speech itself, and never fetches a sound from anywhere else.

`make_voice.py` makes the files. It needs things the game does not ship and CI does not install, so it is run by
hand, by whoever changes a line.

## Setting up (once)

```bash
python3 -m venv ~/voice-venv
```

```bash
~/voice-venv/bin/pip install -r scripts/voice/requirements.txt
```

It also needs `ffmpeg` with the MP3 encoder (`libmp3lame`), and three models that are downloaded once and kept
outside the repository:

- **the voice**: Phonon, a small open model. `model.q8.gguf`, `config.json` and `tokenizer.json` from
  `gradium/phonon-31m-en` on Hugging Face, together in one folder, and the speaker, `en/Harper.safetensors`, from
  `gradium/phonon-voices`. The copies the committed clips were made with have SHA-256
  `a7d9aad2cd6dc66473f24a08bc6d2939030ef4d751ef82349361fbef3272dbae` (the model) and
  `6b3da6e2d796a20c51af892c482bd6509fb88267a221aff83c870843dee2a123` (Harper); `src/voice/manifest.json` records
  them. (Take no other Phonon model without reading its terms: the rest are for non-commercial use only.)
- **the measure**: `en_US-kristin-medium.onnx` and `en_US-kristin-medium.onnx.json`, from `rhasspy/piper-voices`
  (`en/en_US/kristin/medium/`). This is the plainer synthesiser that was the game's voice before. It is not heard
  any more. It is asked where the sounds of a word are, which it knows and the voice does not.
- **the listener**: the `small.en` model for faster-whisper (`Systran/faster-whisper-small.en`), as a directory.

## Making clips

```bash
~/voice-venv/bin/python -I scripts/voice/make_voice.py --voice <path>/phonon --speaker <path>/Harper.safetensors --measure <path>/en_US-kristin-medium.onnx --listener <path>/small.en
```

```bash
npx prettier --write src/voice
```

Only clips that are missing, or whose words have changed, are made: a clip that someone has listened to and passed
stays byte for byte what it was. `--again KEY …` makes named clips afresh, from the take after the one they have;
`--prune` deletes clips nothing asks for any more; `--check` makes nothing and fails if anything is out of date (it
needs none of the models). `--at-once 4` makes four at a time, on a computer with four processors to spare. A clip
takes a few seconds, most of them spent listening to it.

**For another voice**, give another speaker, and delete `src/voice/manifest.json` first: every clip is then made
again. The game has one voice, so the script will not mix two.

What is said comes from the content packs (`src/content/packs/*.json`, every line of `strings.en`), from
`src/voice/lines.json` (what every world shares, and single words) and from `src/voice/lines/<world>.json`
(what a world needs besides, written by its generator). Nothing else is ever said.

## Clips that are followed on the screen

Three kinds of clip have several things in them, one after another, and the screen shows each as it comes: a
word said slowly, written with its sounds apart (`"m-a-p"`); a word said in its beats (`"el-e-phant"`); and a
sentence read aloud. Each is made with **marks**: the moment, in seconds from the start of the clip, that each
sound, beat or word begins. They are written into the manifest and, group by group, into
`src/voice/marks/<group>.json`, which the game reads.

The marks are not guessed and not listened for. The voice cannot say where in a word its sounds are, so a second
synthesiser is asked to say the same thing: it knows exactly which of its own samples belong to which sound (it needs
the `onnx` package for that, which is in `requirements.txt`). The two sayings are laid against each other, matching
what is alike in them moment by moment, and what the second knows of its own is carried across to the first. Tried on
two voices that both know the answer, this put the beginning of a sound about 20 milliseconds from the truth in the
middle of the range, and within 60 nine times in ten. Four things about that are worth knowing before changing the
script:

- **A word is cut in the silence before it, not where the second voice says it begins.** A sound that starts
  softly (s, f, sh) is under way up to a tenth of a second earlier than that. "Ship" cut at the given moment was
  heard as "chip".
- **A word is said at the end of a sentence, not alone and not as a sentence of its own.** Quite alone, "mop" came
  out as "Mopsin"; after a full stop, "Sun." was heard as "Sunday". After "The next word is that, …"
  nearly every word is right at the first go. A take with no silence before the word is thrown away. ("Man" has a
  beginning of its own, `CARRIERS`: after a comma it is said as if to somebody, "that, man", with no silence at all.)
- **A sound is drawn out by a vocoder** (WORLD, through `pyworld`): the word is taken apart into pitch, colour and
  breath, and put together again with the middle of the sound gone through more slowly. Laying short pieces of the
  sound down several times over is simpler, and turned the creak at the end of a vowel into a rattle.
- **A sentence read aloud is said twelve times, and the best timed is kept.** The recogniser has an opinion of its own
  of when each word begins: a rough one, a tenth or two of a second out. Where it is far from the marks, the marks are
  wrong: at a slower pace Harper drew out the first "A" of "A hat on a cat.", and the finger would have been under the
  hat half a second before she was. So the take is kept in which the two are nearest each other, and one that stops
  half way is thrown away.

A word in its beats is the word as it is said, cut between its beats, with a breath put in. The recogniser hears
it before the breaths go in (with them it hears three short words, or none), so `matches` says the right word
was cut up and nothing about where the cuts fall. **Nobody has listened to where they fall.**

## What is checked, and what is not

Each clip is played back to a speech recogniser, and what it heard is written into the manifest beside what was
meant. A thing is said up to twelve times and the first take that is heard right is kept. `npm test`
fails if a clip is missing, stale, left over, changed since it was made, or heard differently without being listed
by name in `tests/config/voice.test.ts`.

A word the voice says wrongly as it is written can be given to it in another spelling (`SAID_AS`, near the top of
the script). Only the voice sees that spelling: what is shown is the word, and what is heard is still held to the
word as written. Harper has needed it twice: "Paused." is given to her with an exclamation mark, and "Yum, yum, yum!"
with hyphens (the recogniser counted four). She needed another kind of help as well: before an n her short i is a
little open, and "tin", "pin" and "chin" were heard as "ten", "pen" and "chen", so in those three words (`LIFTED`)
the vowel is moved a little way. Reach for either only when the same word is heard wrongly in take after take; a
line that is heard wrongly once is better reworded. Both are for one voice, and go when it does.

The recogniser writes down words and not the time between them. Between two sentences Harper leaves half a second to
seven tenths; in about one line of thirty it was a second or more, and a child would have taken the line for finished.
A silence longer than seven tenths is cut down to that (`REST`).

That catches a wrong word, a cut-off ending, noise. It does not say whether a clip sounds clear, natural or kind to
a small child, and nothing here can. **A person has to listen.** The grown-ups' area has a section for it — "The
voice: listen to every recording" — where each clip can be played and marked. When a clip has been listened to and
passed, set its `reviewed` in `src/voice/manifest.json` to the date (`"2026-11-30"`); the page shows it. Until then
it reads `null`, and the game's documents say the voice has not been reviewed.

## Licences

- The files in `src/assets/voice` are this project's own.
- The voice, Phonon, and its speakers are published by Gradium under the Apache License 2.0. Of the speakers they
  say that they were designed, and that none is a recording of a real person. `docs/ASSETS.md` has the details.
- The program that runs it, `ptts`, is MIT or Apache-2.0.
- `piper-tts` is GPL-3.0 software, and the voice it measures with comes from the `rhasspy/piper-voices` repository
  (MIT). They are used here as tools; none of what they say is in the game.
- `pyworld` is MIT, and `onnx` Apache-2.0, used the same way.
