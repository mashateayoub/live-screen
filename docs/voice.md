# Voice

To talk with a session you are already working in, use the
[`talk` tool](guide.md#talking-with-the-agent-in-your-own-session) instead. What follows is
`live-screen-talk`, a separate voice conversation about your screen.

Talk with Codex about what is on your screen. In the project folder:

    uv run --extra voice live-screen-talk --hear-only   # check it understands you first
    uv run --extra voice live-screen-talk               # it can look, but not touch
    uv run --extra voice live-screen-talk --control     # it can use the mouse and keyboard

You need Codex signed in, and `parec` and `pacat` (package `pulseaudio-utils`). To
talk over it on speakers you also need PipeWire's `pw-record` and `pw-link` (package
`pipewire-bin`); without them it doesn't listen while it speaks, and takes what a video
says for your words. The first start downloads about 500 MB of speech models. Just speak;
press Ctrl+C to quit.

- **Interrupt it** by talking. It goes quiet at once, and answers what you say next.
  A cough or a slammed door only pauses it.
- **Stop it** with "stop", "cancel", "never mind" or "enough". That also halts an action
  part-way through, within a second or two: the words have to be recognised first. For
  an instant stop, move the mouse ([stopping the agent](guide.md#stopping-the-agent)).
- **On speakers** it takes out of what the microphone hears everything your computer
  plays through its default speakers: its own voice, but also a video or music. So it
  doesn't answer those, and you can still talk over them. If they reach the microphone as
  loud as you do, it misses much of what you say: turn them down or pause them.
- **`(its own voice: ...)`** means it heard a bit of itself and ignored it. If that was
  you, say it again.
- **With headphones** you can add `--headphones` to skip both.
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

### On a busy computer

Speech is handled on the processor, so other heavy work slows it down. In the first long
session it fell far behind. Two causes, both fixed 2026-12-26:

- Kokoro used every core and kept them busy while waiting. On a busy computer it took
  1.4 s to make 1 s of speech, and recognising a sentence meanwhile took 7.3 s instead of
  1.0. It now uses 4 threads that don't: about 0.6 s, and 1.2 s to recognise a sentence.
- Whisper tried unclear words up to six times. "No, no, no, no" took 66 s, and whatever
  was said next waited. The retries never changed the text in 35 test clips, so they are off.

The whole program beside another project's tests, with a stand-in for Codex that answers
at once: 8 sentences, one every 14 s or so, one of them "no, no, no...". One run each.

| | before | after |
| --- | --- | --- |
| You stop talking, then your words are shown | 1.2 to 4.3 s, "no, no, no" 19.8 s | 1.2 to 1.3 s, "no, no, no" 2.4 s |
| You stop talking, then hear a reply | 3.4 to 8.3 s, "no, no, no" 25 s | 3.0 to 4.9 s |

With a new sentence every 5 s on an even busier computer, words were up to 32 s late
before, and up to 11 s after.

## On speakers

The microphone and what the speakers play are recorded together, and WebRTC's echo
canceller (from the `livekit` package) takes one out of the other. PipeWire's own
canceller was tried first. It removed only 2 to 5 dB once sound took 60 ms or more to
reach the microphone, as with a monitor's speakers, and it didn't know about other programs.

Measured 2026-12-26 on made-up recordings: a simulated room with reverb and synthetic
voices. On real speakers it has only been tried, not measured: 20 minutes with videos
playing, and it didn't answer itself.

A video plays and nobody speaks, in 12 cases: delays of 5, 60, 150 and 300 ms, each at
normal volume, loud and distorted, and in a noisy room. It was reduced by 21 to 49 dB,
and never taken for you.

You speak while the video plays, 8 sentences each:

| at the microphone you are | delay | noticed | every word right |
| --- | --- | --- | --- |
| twice as strong as the video (6 dB) | 5 ms | 8 | 4 |
| | 150 ms | 7 | 5 |
| as loud as the video | 5 ms | 1 | 0 |
| | 150 ms | 4 | 2 |

Without removing the video, it understood none of them.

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
