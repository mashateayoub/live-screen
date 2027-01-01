"""The talk tool, without a microphone or speech models: those are replaced by fakes."""

import contextlib
import threading

import pytest

np = pytest.importorskip("numpy", reason="needs the voice extra")

from live_screen.voice.chat import Chat  # noqa: E402
from live_screen.voice.ears import CHUNK, RATE  # noqa: E402

SECOND = RATE // CHUNK


def quiet(seconds):
    return [0.0] * round(seconds * SECOND)


def speech(seconds, mark=0.9):
    """Each utterance has its own loudness, so the fake knows which words it holds."""
    return [mark] * round(seconds * SECOND)


class Mouth:
    """Speaks for as many chunks of the recording as it is told to."""

    def __init__(self, chunks=0):
        self.said, self.left, self.total, self.held, self.stopped = [], 0, chunks, False, False
        self.played = 0  # chunks of speech that got out

    def say(self, text):
        self.said.append(text)
        self.left = self.total

    @property
    def speaking(self):
        return self.left > 0 and not self.held

    def tick(self):
        if self.speaking:
            self.left -= 1
            self.played += 1

    def hold(self):
        self.held = True

    def release(self):
        self.held = False

    def stop(self):
        self.left, self.stopped = 0, True

    def lately(self, seconds):
        return self.said  # still in the air for a moment after it ends


class Room:
    def __init__(self, mouth, levels):
        self.mouth, self.levels = mouth, levels
        self.opened = self.closed = 0
        self.read = 0

    @contextlib.contextmanager
    def listen(self):
        self.opened += 1
        try:
            yield self._chunks()
        finally:
            self.closed += 1

    def _chunks(self):
        for level in self.levels:
            self.read += 1
            yield np.full(CHUNK, level, dtype=np.float32)
            self.mouth.tick()
        while True:  # a microphone does not run out
            self.read += 1
            yield np.zeros(CHUNK, dtype=np.float32)
            self.mouth.tick()


def chat(levels, words, speaking=0, **options):
    """`words` maps an utterance's loudness to what it says."""
    mouth = Mouth(speaking)
    room = Room(mouth, levels)

    def transcribe(audio, hint=""):
        return words.get(round(float(audio.max()), 2), "")

    detect = lambda chunk: float(chunk.max())  # noqa: E731
    return Chat(transcribe, mouth, room.listen, detect, **options), mouth, room


def run(made, say="", wait=5, cancelled=None):
    return made.talk(say, wait, cancelled or threading.Event())


def test_speaks_then_returns_the_answer():
    made, mouth, room = chat([*quiet(2), *speech(1), *quiet(1)], {0.9: "Yes, it is."}, speaking=30)
    heard = run(made, "Is the page open? Tell me.")
    assert mouth.said == ["Is the page open?", "Tell me."]
    assert heard == 'The user said: "Yes, it is."'
    assert room.opened == room.closed == 1


def test_silence_is_reported_after_the_wait_that_starts_when_it_stops_speaking():
    made, _, room = chat([], {}, speaking=10 * SECOND)
    assert run(made, "Hello.", wait=3) == "The user said nothing."
    assert 13 * SECOND <= room.read <= 14 * SECOND
    assert room.closed == 1


def test_talking_over_it_silences_it_and_says_so():
    made, mouth, _ = chat(
        [*quiet(1), *speech(1), *quiet(1)], {0.9: "Stop, I see it."}, speaking=20 * SECOND
    )
    heard = run(made, "Let me describe the whole page to you.")
    assert heard == (
        'The user spoke over you and may not have heard all of it. They said: "Stop, I see it."'
    )
    assert mouth.stopped


def test_an_answer_just_after_it_finishes_is_not_talking_over_it():
    made, _, _ = chat([*quiet(2), *speech(1), *quiet(1)], {0.9: "The second one."}, speaking=50)
    assert run(made, "The first or the second?") == 'The user said: "The second one."'


def test_its_own_voice_does_not_cut_it_off():
    made, mouth, _ = chat(
        [*quiet(1), *speech(1), *quiet(4), *speech(1, 0.8), *quiet(1)],
        {0.9: "the whole page to you", 0.8: "Thanks."},
        speaking=4 * SECOND,
    )
    assert run(made, "Let me describe the whole page to you.") == 'The user said: "Thanks."'
    assert mouth.played == 4 * SECOND  # it went on to the end


def test_with_headphones_the_same_words_are_the_users():
    made, _, _ = chat(
        [*quiet(1), *speech(1), *quiet(1)], {0.9: "the whole page"}, speaking=4 * SECOND, echo=False
    )
    assert "the whole page" in run(made, "Let me describe the whole page.")


def test_a_noise_only_pauses_it():
    made, mouth, _ = chat([*quiet(1), *speech(1), *quiet(1)], {}, speaking=4 * SECOND)
    assert run(made, "Hello there.", wait=2) == "The user said nothing."
    assert not mouth.held


def test_a_sentence_split_by_a_pause_arrives_whole():
    made, _, _ = chat(
        [*speech(1), *quiet(0.8), *speech(1, 0.8), *quiet(1)],
        {0.9: "Can you click the", 0.8: "blue button?"},
    )
    assert run(made) == 'The user said: "Can you click the blue button?"'


def test_without_a_wait_it_only_speaks():
    made, mouth, room = chat([], {})
    assert run(made, "Done.", wait=0) == "Said."
    assert mouth.said == ["Done."] and room.opened == 0


def test_cancelling_silences_it_and_closes_the_microphone():
    made, mouth, room = chat([], {}, speaking=20 * SECOND)
    cancelled = threading.Event()
    say = mouth.say
    mouth.say = lambda text: (say(text), cancelled.set())
    run(made, "Hello.", cancelled=cancelled)
    assert mouth.stopped and room.closed == 1


def test_a_call_ends_in_time_even_if_the_talking_does_not():
    made, _, room = chat(speech(100), {0.9: "and another thing"})
    assert "and another thing" in run(made)
    assert room.read <= 46 * SECOND


def test_one_call_at_a_time():
    made, _, _ = chat([], {})
    with made.busy:
        with pytest.raises(RuntimeError, match="already"):
            run(made)


def test_a_missing_microphone_is_an_error_not_silence():
    made, _, _ = chat([], {})

    @contextlib.contextmanager
    def listen():
        def nothing():
            raise RuntimeError("The microphone stopped.")
            yield

        yield nothing()

    made.listen = listen
    with pytest.raises(RuntimeError, match="microphone"):
        run(made)


def test_it_records_before_it_speaks():
    made, mouth, room = chat([*quiet(2), *speech(1), *quiet(1)], {0.9: "Yes."})
    order = []
    original = room._chunks

    def chunks():
        for chunk in original():
            order.append("heard")
            yield chunk

    room._chunks = chunks
    say = mouth.say
    mouth.say = lambda text: (order.append("said"), say(text))
    run(made, "Ready?")
    assert order[:2] == ["heard", "said"]


def test_a_call_cancelled_before_it_began_touches_no_device():
    made, mouth, room = chat([], {})
    cancelled = threading.Event()
    cancelled.set()
    run(made, "Hello.", cancelled=cancelled)
    assert room.opened == 0 and mouth.said == []


def test_slow_recognition_does_not_stretch_the_call(monkeypatch):
    now = [0.0]
    monkeypatch.setattr("live_screen.voice.chat.time.monotonic", lambda: now[0])
    noises = [*speech(1), *quiet(1)] * 20
    made, _, room = chat(noises, {})
    calls = []

    def slow(audio, hint=""):
        calls.append(1)
        now[0] += 20
        return ""

    made._transcribe = slow
    assert run(made) == "The user said nothing."
    assert len(calls) == 3


class Live:
    def __init__(self):
        self.heard, self.cleared = [], 0

    def hear(self, chunk, event):
        self.heard.append(event)

    def clear(self):
        self.cleared += 1


def test_live_text_follows_and_is_gone_when_the_call_ends():
    live = Live()
    made, _, room = chat([*quiet(1), *speech(1), *quiet(1)], {0.9: "Yes."}, live=live)
    assert run(made, "Ready?") == 'The user said: "Yes."'
    assert [type(e).__name__ for e in live.heard if e] == ["Started", "Ended"]
    assert len(live.heard) == room.read
    assert live.cleared == 1


def test_live_text_of_a_noise_is_taken_away_at_once():
    live = Live()
    made, _, _ = chat([*speech(1, 0.8), *quiet(1), *speech(1), *quiet(1)], {0.9: "Yes."}, live=live)
    run(made)
    assert live.cleared == 2
