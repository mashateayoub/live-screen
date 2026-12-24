# Latency

How long a small task takes: look at a window, click a text field, type `ping 123`,
click Send. Four tool calls. A run counts as successful only if the window received
exactly that text.

## Results

Ten runs each, on 2026-12-24, on an Intel i7-1355U, 1280x800 virtual display.
All times are seconds.

### With a real agent: Codex, `gpt-6.2-sol`, low reasoning effort

10 of 10 runs succeeded.

| | total | model | capture | action | settle |
| --- | --- | --- | --- | --- | --- |
| median | 15.98 | 13.92 | 0.90 | 0.42 | 0.68 |
| fastest | 15.62 | 13.64 | 0.74 | 0.41 | 0.52 |
| slowest | 17.46 | 15.45 | 1.02 | 0.43 | 0.80 |

### The tools alone, scripted, no model

10 of 10 runs succeeded.

| | total | capture | action | settle |
| --- | --- | --- | --- | --- |
| median | 1.98 | 0.90 | 0.42 | 0.60 |
| fastest | 1.88 | 0.89 | 0.41 | 0.50 |
| slowest | 2.08 | 0.92 | 0.43 | 0.70 |

Each column's fastest and slowest is taken on its own, so rows need not add up.

## What the columns mean

- **total:** the agent's turn, without the program's start-up. For the scripted run,
  first tool call to last reply.
- **model:** total minus the time inside the tools. It includes the model thinking,
  the network and the agent's own overhead.
- **capture:** waiting for a fresh frame and encoding it as JPEG.
- **action:** moving the pointer, clicking and typing. The pointer glides on purpose,
  so you can follow it.
- **settle:** waiting after an action for the screen to react (at most about 1.15 s).

## What this says

The model is about 87% of the time. All of live-screen's work is about 2 s for four
calls, so making capture faster would barely be noticed. Fewer round trips to the
model (for example `click_control` instead of looking again to aim) matters more;
that has not been measured here.

## Limits

- One machine, one model, one tiny task, on a virtual display with no window manager.
  A large or busy screen makes bigger images, which changes both capture and model time.
- The Codex runs used about 175k input tokens each (about 156k cached).

## Run it yourself

Needs Xvfb and the system Python with GTK. It never touches your real screen.

    uv run python bench/run.py                  # tools only, free
    uv run python bench/run.py --agent codex    # uses your Codex plan
    uv run python bench/run.py --agent claude   # uses your Claude plan (not yet tried)
