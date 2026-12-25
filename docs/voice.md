# Voice: what it's built from, and how fast it is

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

## What a spoken question should cost

Adding the medians: noticing you stopped talking (assumed 0.5, not measured) + hearing
0.9 + thinking 2.1 + first spoken sentence 0.8 = **about 4 seconds**, against about 9
if Codex has to ask for the screen. A task with several clicks takes longer
([benchmarks](benchmarks.md): 16 s for four tool calls).

## What this means for #9

- Send a screenshot with each question. It must be the same picture `see_screen` gives,
  with private windows blacked out and the badge showing.
- Speak Codex's first short message ("I'll check the window") while it works.
- Use `gpt-6.2-sol` at low effort. `gpt-6-luna` was no faster with the picture attached.
- Test with real speech early.

## Run it yourself

    uv run --group voice python bench/voice.py                  # downloads about 1 GB once
    uv run python bench/run.py --agent codex --ask              # uses your Codex plan
    uv run python bench/run.py --agent codex --ask --attach
