"""Live text and the choice of speech model, with fakes for the models."""

import threading
import time

import pytest

np = pytest.importorskip("numpy", reason="needs the voice extra")

from live_screen.voice import ears, talk  # noqa: E402
from live_screen.voice.ears import CHUNK, RATE, Ended, Endpointer, Started  # noqa: E402
from live_screen.voice.live import LiveText, live_text  # noqa: E402

CHUNKS = np.ones(CHUNK, dtype=np.float32)


class Engine:
    """Its "words" are how many samples it was given, in which language."""

    def __init__(self, languages=("en",), really="en"):
        self.languages, self.really = list(languages), really
        self.open = 0
        self.gate = threading.Event()
        self.gate.set()

    def detect(self, audio):
        return self.really

    def start(self, language):
        engine, total = self, 0
        engine.open += 1

        class Session:
            def push(self, audio):
                nonlocal total
                engine.gate.wait(5)
                total += len(audio)
                return "", f"{language} {total}"

            def close(self):
                engine.open -= 1

        return Session()


@pytest.fixture
def shown():
    return []


def follow(shown, engine):
    return LiveText(engine, lambda sure, rest: shown.append((sure, rest)))


def wait_for(condition):
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "timed out"
        time.sleep(0.005)


def test_words_are_shown_from_the_first_one_on(shown):
    live = follow(shown, Engine())
    live.hear(CHUNKS, None)  # nobody is talking yet
    live.hear(CHUNKS, Started(np.ones(3 * CHUNK, dtype=np.float32)))
    live.hear(CHUNKS, None)
    wait_for(lambda: shown and shown[-1] == ("", f"en {4 * CHUNK}"))


def test_words_it_was_still_working_on_do_not_come_back_after_clearing(shown):
    engine = Engine()
    live = follow(shown, engine)
    engine.gate.clear()
    live.hear(CHUNKS, Started(CHUNKS))
    time.sleep(0.05)
    live.clear()
    engine.gate.set()
    time.sleep(0.1)
    assert shown == [("", "")]


def test_hearing_never_waits_for_it(shown):
    engine = Engine()
    live = follow(shown, engine)
    engine.gate.clear()
    began = time.monotonic()
    live.hear(CHUNKS, Started(CHUNKS))
    for _ in range(100):
        live.hear(CHUNKS, None)
    assert time.monotonic() - began < 0.5
    engine.gate.set()
    wait_for(lambda: shown and shown[-1] == ("", f"en {101 * CHUNK}"))


def test_each_utterance_starts_afresh(shown):
    engine = Engine()
    live = follow(shown, engine)
    for _ in range(3):
        live.hear(CHUNKS, Started(CHUNKS))
        wait_for(lambda: len(shown) > _)
        live.hear(CHUNKS, Ended(CHUNKS))
    assert shown == [("", f"en {CHUNK}")] * 3
    assert engine.open == 1


def test_the_language_is_corrected_once_it_is_clear_and_remembered(shown):
    live = follow(shown, Engine(["en", "fr"], really="fr"))
    live.hear(CHUNKS, Started(np.ones(RATE, dtype=np.float32)))
    wait_for(lambda: shown == [("", f"en {RATE}")])
    live.hear(np.ones(RATE, dtype=np.float32), None)
    wait_for(lambda: shown[-1] == ("", f"fr {2 * RATE}"))
    live.hear(CHUNKS, Ended(CHUNKS))
    live.hear(CHUNKS, Started(CHUNKS))
    wait_for(lambda: shown[-1] == ("", f"fr {CHUNK}"))


def test_a_failure_takes_the_words_away_and_nothing_else(shown, capsys):
    engine = Engine()
    live = follow(shown, engine)
    engine.start = lambda language: 1 / 0
    live.hear(CHUNKS, Started(CHUNKS))
    wait_for(lambda: shown == [("", "")])
    live.hear(CHUNKS, Started(CHUNKS))
    live.clear()
    assert live._waiting == []
    assert "No more live text" in capsys.readouterr().err


def test_live_text_is_optional(tmp_path, capsys):
    assert live_text(None, print, tmp_path) is None
    assert live_text(" ", print, tmp_path) is None
    assert capsys.readouterr() == ("", "")
    assert live_text("en", print, tmp_path) is None
    assert "scripts/build-live-text.sh" in capsys.readouterr().err
    assert live_text("en,xx", print, tmp_path) is None
    said = capsys.readouterr()
    assert "not xx" in said.err and not said.out


def test_the_first_word_comes_with_the_start():
    endpointer = Endpointer()
    chunks = [np.full(CHUNK, i, dtype=np.float32) for i in range(40)]
    for i, chunk in enumerate(chunks):
        event = endpointer.feed(chunk, 0.9 if i >= 10 else 0.0)
        if event:
            break
    assert isinstance(event, Started)
    assert event.audio[0] < 10 and event.audio[-1] == i


def test_which_speech_model(monkeypatch):
    assert talk.hearing({}) == "parakeet"
    assert talk.hearing({"LIVE_SCREEN_WHISPER": "small.en"}) == "small.en"
    assert talk.hearing({"LIVE_SCREEN_HEARING": "parakeet", "LIVE_SCREEN_WHISPER": "x"}) == "parakeet"
    monkeypatch.setattr(ears, "Parakeet", lambda folder: ("parakeet", folder))
    monkeypatch.setattr(ears, "Transcriber", lambda name, folder: (name, folder))
    assert ears.transcriber("parakeet", "here") == ("parakeet", "here")
    assert ears.transcriber("base.en", "here") == ("base.en", "here")


def test_parakeet_is_set_up_for_short_answers_on_a_busy_computer(monkeypatch):
    made = {}

    class Asr:
        _vocab = {0: " Stop", 1: " Стоп", 2: ".", 3: " é", 4: "<blk>"}
        _vocab_size = 5

        def _decode(self, tokens, states, frames):
            return np.array([[1.0, 5.0, 0.0, 0.5, 0.0]]), [1], ["state"]

    class Model:
        asr = Asr()
        heard = []

        def recognize(self, audio, sample_rate):
            self.heard.append(audio)
            return " Bonjour. "

    monkeypatch.setattr(ears, "download", lambda *a: made.setdefault("files", a) and "folder")
    monkeypatch.setattr("onnx_asr.load_model", lambda *a, **k: made.update(k) or Model())
    quiet = np.zeros(RATE, dtype=np.float32)
    quiet[100] = -0.07
    assert ears.Parakeet("here")(quiet, "a hint") == "Bonjour."
    loud = Model.heard[-1]
    assert loud.dtype == np.float32 and loud.min() == pytest.approx(-0.7)  # else "Stop" is "Yeah."
    assert not loud[:4000].any() and not loud[-4000:].any()
    scores, steps, states = Model.asr._decode([], [], None)
    assert scores.argmax() == 0 and scores[0, 3] == 0.5 and steps == [1]  # "Stop", not "Стоп"
    options = made["sess_options"]
    assert options.intra_op_num_threads == 4 and not options.enable_cpu_mem_arena
    assert options.get_session_config_entry("session.intra_op.allow_spinning") == "0"
    assert len(made["files"][1]) == 40  # a commit, not a branch that can change


def test_models_are_fetched_once_and_then_found_offline(monkeypatch, tmp_path, capsys):
    from huggingface_hub.errors import LocalEntryNotFoundError

    asked = []

    def snapshot(repository, revision, allow_patterns, cache_dir, local_files_only):
        asked.append(local_files_only)
        if local_files_only and not any(tmp_path.iterdir()):
            raise LocalEntryNotFoundError("nothing here")
        if not local_files_only:
            for name in allow_patterns:
                (tmp_path / name).touch()
        return str(tmp_path)

    monkeypatch.setattr("huggingface_hub.snapshot_download", snapshot)
    assert ears.download("a/model", "1", ["a", "b"], tmp_path) == tmp_path
    assert ears.download("a/model", "1", ["a", "b"], tmp_path) == tmp_path
    assert asked == [True, False, True]
    (tmp_path / "b").unlink()  # it stopped half-way
    ears.download("a/model", "1", ["a", "b"], tmp_path)
    assert asked[3:] == [True, False]
    said = capsys.readouterr()
    assert not said.out and "once" in said.err


@pytest.mark.parametrize(
    "text", ["Stop.", "Arrête !", "Non, arrête.", "Ça suffit.", "Stop, s'il te plaît.", "Laisse tomber."]
)
def test_stop_words_in_english_and_french(text):
    assert talk.means_stop(text)


@pytest.mark.parametrize("text", ["Arrête la vidéo.", "Stop the video.", "Annule ma commande.", "Non."])
def test_not_every_stop_is_for_it(text):
    assert not talk.means_stop(text)


def test_live_text_stays_out_of_a_file(capsys):
    talk.show_live("so", "far")
    talk.show("you", "hello")
    assert capsys.readouterr().out == "  you: hello\n"
