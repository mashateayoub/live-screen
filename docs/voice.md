# Voice

Talk with Codex about what is on your screen. In the project folder:

    uv run --extra voice live-screen-talk --hear-only   # check it understands you first
    uv run --extra voice live-screen-talk               # it can look, but not touch
    uv run --extra voice live-screen-talk --control     # it can use the mouse and keyboard

You need Codex signed in, and `parec` and `pacat` (package `pulseaudio-utils`). The
first start downloads about 500 MB of speech models. Just speak; press Ctrl+C to quit.

- **Interrupt it** by talking. It goes quiet at once, and answers what you say next.
- **Stop it** with "stop", "cancel", "never mind" or "enough". That also halts an action
  part-way through, within a second or two: the words have to be recognised first. For
  an instant stop, move the mouse ([stopping the agent](guide.md#stopping-the-agent)).
- **On speakers** it takes its own voice out of what the microphone hears, so it doesn't
  answer itself and you can still talk over it. If the speakers are loud, it may miss
  your first word: turn them down a little, or say it again. Sound from other programs
  is not removed. While it runs, sound settings show an extra microphone and speaker.
- **With headphones** you can add `--headphones` to skip that.
- **If it still answers itself**, add `--no-interrupt`. You then can't talk over it.
- **If it mishears you**, try `--whisper small.en`: about 2 s slower. For other languages
  `--whisper small` may work, but it still speaks with an English voice.

While it runs, **everything said near the microphone is turned into text on your computer
and sent to Codex** with a picture of your screen. Private apps stay hidden as usual
(`LIVE_SCREEN_HIDE`). Of the tools that reach your computer, it gets only live-screen:
Codex's shell, file, web and helper-agent tools, and your other MCP servers, are turned
off, and it is not allowed to read your files. With `--control` there are no permission
prompts; it is told to ask you before sending, buying or deleting, but that is an instruction, not a lock.

# How it's built

## Decision (#8)

Open-source speech on your computer, with Codex doing the thinking.

- **Hearing:** [faster-whisper](https://github.com/SYSTRAN/faster-whisper) with the
  `base.en` model.
- **Thinking and acting:** Codex, using the live-screen tools.
- **Speaking:** [Kokoro](https://github.com/thewh1teagle/kokoro-onnx), the full model.
  It uses espeak-ng, which is GPL-licensed, to work out pronunciation.

Why not a hosted live voice model (Gemini Live, OpenAI Realtime or GPT-Live): the
project wants open-source parts, and this route needs no API key. They were compared on
their documentation only, in the comments on #8; none was measured.

Why not fully local: the test machine has no NVIDIA GPU.

Your voice is processed on your computer. The words and screenshots go to OpenAI, as
they do when you use Codex today. Codex's model is not open source.

## Measurements

2026-12-25, Intel i7-1355U, no GPU. Seconds.

### Speaking (Kokoro)

| model | median per sentence | slowest | work per second of speech |
| --- | --- | --- | --- |
| full (`kokoro-v1.0.onnx`) | 0.81 | 1.06 | 0.30 |
| int8 | 1.50 | 3.10 | 0.61 |

The smaller int8 model is slower here.

### Hearing (Whisper, int8)

| model | median per sentence | slowest | words wrong, clean | with noise |
| --- | --- | --- | --- | --- |
| tiny.en | 0.55 | 0.58 | 0% | 1% |
| base.en | 0.89 | 0.96 | 0% | 0% |
| small.en | 2.96 | 3.59 | 0% | 0% |

The test audio is Kokoro's own voice, which is far easier to understand than a person on
a real microphone. **Accuracy with your voice is not yet known.**

### Thinking (Codex, low effort, one question about the screen, 5 runs each)

| model | Codex looks with `see_screen` | screenshot sent with the question |
| --- | --- | --- |
| `gpt-6.2-sol` | 7.30 | 2.09 |
| `gpt-6.1-terra` | 6.78 | not run |
| `gpt-6-luna` | 5.50, but 2 of 5 answered without looking | 2.02 |

Times are medians for the whole turn. Each run started a new `codex exec`. The question
is trivial and the screen nearly empty; one answer of each kind was read and was correct.

## A whole spoken conversation

Measured by listening, 2026-12-25: a synthetic voice asks through a virtual microphone,
and the reply is timed when it is heard. Two runs, `gpt-6.2-sol`, nearly empty screen.

| | |
| --- | --- |
| You stop talking, then hear a reply (5 questions a run) | median 4.2 s and 4.8 s, slowest 7.5 s |
| You start talking, then it is silent (6 times) | 0.34 to 0.52 s |
| "Click the field, type hello, click send" | done, after it asked and was told yes |

This includes the 0.6 s of silence it waits for before deciding you have finished.
**Not yet tested with a real person or microphone.**

It slows down when the computer is busy, because speech is handled on the processor: a
third run beside another project's tests had a median of 9.5 s.

## On speakers

Measured 2026-12-26 in a simulated room (virtual speaker, 5 ms delay, reverb, virtual
microphone) with synthetic voices. **Not yet measured on real speakers.**

| | without echo cancelling | with it (WebRTC, through PipeWire) |
| --- | --- | --- |
| Its own speech, picked up as yours | every word | none |
| You talk over it, speakers at normal volume | mixed with its own words | noticed 8 of 8 times, in 0.33 to 0.62 s |
| You talk over it, its voice as loud as yours | mixed with its own words | noticed 7 of 8 times, first word sometimes lost |

## The estimate before it was built

Adding the medians: noticing you stopped talking (assumed 0.5, not measured) + hearing
0.9 + thinking 2.1 + first spoken sentence 0.8 = **about 4 seconds**, against about 9
if Codex has to ask for the screen. A task with several clicks takes longer
([benchmarks](benchmarks.md): 16 s for four tool calls).

## Run it yourself

    uv run --extra voice python bench/voice.py                  # downloads about 1 GB once
    uv run python bench/run.py --agent codex --ask              # uses your Codex plan
    uv run python bench/run.py --agent codex --ask --attach
    uv run --extra voice python bench/talk.py                   # a whole conversation
