"""Voice, without a microphone, speech models or Codex: those are replaced by fakes."""

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

np = pytest.importorskip("numpy", reason="needs the voice extra")

from live_screen.voice import brain  # noqa: E402
from live_screen.voice.brain import Codex, CodexError  # noqa: E402
from live_screen.voice.ears import CHUNK, Ended, Endpointer, Started  # noqa: E402
from live_screen.voice.echo import EchoCanceller, find  # noqa: E402
from live_screen.voice.mouth import Mouth, Sentences  # noqa: E402
from live_screen.voice.talk import COMMAND, Conversation, codex_config  # noqa: E402

FAKE = Path(__file__).with_name("fake_codex.py")


def until(condition, seconds=3):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if condition():
            return True
        time.sleep(0.005)
    return False


# Noticing when you start and stop talking


def feed(endpointer, *parts):
    """parts are (probability, milliseconds). Returns events with when they fired, in ms."""
    events, now = [], 0
    for probability, length in parts:
        for _ in range(length // 32):
            now += 32
            chunk = np.full(CHUNK, probability, dtype=np.float32)
            if event := endpointer.feed(chunk, probability):
                events.append((now, event))
    return events


def test_speech_starts_quickly_and_ends_after_a_silence():
    (began, start), (ended, end) = feed(Endpointer(), (0, 960), (0.9, 1600), (0, 1600))
    assert isinstance(start, Started) and 960 < began <= 960 + 250
    assert isinstance(end, Ended) and 2560 + 500 <= ended <= 2560 + 750


def test_utterance_keeps_the_moment_before_speech_was_noticed():
    _, (_, end) = feed(Endpointer(), (0, 960), (0.9, 1600), (0, 1600))
    speech = np.count_nonzero(end.audio > 0.5)
    assert speech == 1600 // 32 * CHUNK  # nothing cut from the first word
    assert end.audio[0] == 0  # and a little quiet before it


def test_a_click_or_cough_is_not_speech():
    assert feed(Endpointer(), (0, 320), (0.9, 96), (0, 960)) == []


def test_a_short_pause_does_not_split_a_sentence():
    events = feed(Endpointer(), (0.9, 960), (0, 320), (0.9, 960), (0, 1600))
    assert [type(e) for _, e in events] == [Started, Ended]


def test_endless_noise_is_cut_off():
    events = feed(Endpointer(longest=5), (0.9, 6400))
    assert isinstance(events[1][1], Ended) and events[1][0] <= 5400


# Speaking


def test_text_is_spoken_sentence_by_sentence_as_it_arrives():
    sentences = Sentences()
    assert sentences.add("I'll check the win") == []
    assert sentences.add("dow. It shows version 3.5 of") == ["I'll check the window."]
    assert sentences.add(" the app! ") == ["It shows version 3.5 of the app!"]
    assert sentences.add("Done") == []
    assert sentences.flush() == ["Done"]
    assert sentences.flush() == []


def test_closing_quotes_stay_with_their_sentence():
    assert Sentences().add('It says “Send.” Then “Go!” ') == ["It says “Send.”", "Then “Go!”"]


def test_a_long_sentence_starts_before_it_is_finished():
    sentences = Sentences()
    text = "When the storm broke her mast and drove her toward the reef, she opened the letter he "
    spoken = sentences.add(text + "had slipped into her coat")
    assert spoken == ["When the storm broke her mast and drove her toward the reef,"]
    assert sentences.add(". ") == ["she opened the letter he had slipped into her coat."]


def test_markdown_is_not_read_out():
    sentences = Sentences()
    assert sentences.add("Run `uv sync` in **the** [guide](https://x.y/z). ") == [
        "Run uv sync in the guide."
    ]


class Player:
    """Plays instantly unless told to block, like a long sentence."""

    def __init__(self, block=False):
        self.played, self.block, self.stopped = [], block, threading.Event()

    def start(self, clip):
        self.played.append(clip)
        self.stopped.clear()

    def wait(self):
        if self.block:
            self.stopped.wait(5)

    def stop(self):
        self.stopped.set()


def test_mouth_speaks_in_order():
    player = Player()
    mouth = Mouth(lambda text: text.upper(), player)
    for text in ("one", "two", "three"):
        mouth.say(text)
    assert until(lambda: player.played == ["ONE", "TWO", "THREE"])
    assert until(lambda: not mouth.speaking)


def test_stop_silences_now_and_forgets_the_rest():
    player = Player(block=True)
    mouth = Mouth(lambda text: text, player)
    mouth.say("one")
    mouth.say("two")
    assert until(lambda: player.played == ["one"])
    mouth.stop()
    assert until(lambda: not mouth.speaking, 0.5)
    time.sleep(0.05)
    assert player.played == ["one"]
    mouth.say("three")
    assert until(lambda: player.played == ["one", "three"])
    mouth.stop()


def test_stop_drops_a_sentence_still_being_prepared():
    ready, player = threading.Event(), Player()

    def synthesize(text):
        ready.wait(2)
        return text

    mouth = Mouth(synthesize, player)
    mouth.say("old")
    time.sleep(0.05)
    mouth.stop()
    ready.set()
    mouth.say("new")
    assert until(lambda: player.played)
    assert player.played == ["new"]


def test_held_mouth_waits():
    player = Player()
    mouth = Mouth(lambda text: text, player)
    mouth.hold()
    mouth.say("later")
    time.sleep(0.1)
    assert player.played == []
    mouth.release()
    assert until(lambda: player.played == ["later"])


# Not hearing itself


@pytest.fixture
def pactl(tmp_path, monkeypatch):
    """A pactl that writes down what it is asked. Returns what it was asked so far."""
    log = tmp_path / "pactl.log"
    log.touch()
    script = tmp_path / "pactl"
    script.write_text(f'#!/bin/sh\necho "$@" >> {log}\n[ "$1" = load-module ] && echo 42\nexit 0\n')
    script.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")

    def asked():
        return log.read_text().splitlines()

    asked.script = script
    return asked


def test_echo_canceller_sits_between_us_and_the_devices(pactl):
    echo = EchoCanceller("my_mic", "my_speaker")
    [load] = pactl()
    assert load.startswith("load-module module-echo-cancel aec_method=webrtc ")
    words = load.split()
    assert "source_master=my_mic" in words and "sink_master=my_speaker" in words
    assert f"source_name={echo.microphone}" in words and f"sink_name={echo.speaker}" in words
    echo.close()
    assert pactl()[1:] == ["unload-module 42"]


def test_echo_canceller_follows_the_default_devices(pactl):
    EchoCanceller(None, None)
    assert "master" not in pactl()[0]


@pytest.mark.parametrize("script", ["#!/bin/sh\necho 'Failure: No such entity' >&2\nexit 1\n", None])
def test_no_echo_canceller_is_reported(pactl, monkeypatch, script):
    if script:
        pactl.script.write_text(script)
    else:
        monkeypatch.setenv("PATH", "")
    with pytest.raises(RuntimeError):
        EchoCanceller(None, None)


def test_an_unknown_device_is_refused(pactl):
    # the echo canceller would quietly use the default microphone instead
    pactl.script.write_text("#!/bin/sh\nprintf '7\\tdesk_mic\\tPipeWire\\n'\n")
    assert find("sources", "desk_mic") == find("sources", "7") == "desk_mic"
    assert find("sources", None) is None
    with pytest.raises(RuntimeError, match="desk_mik"):
        find("sources", "desk_mik")


# Codex


@pytest.fixture
def codex(tmp_path):
    log = tmp_path / "log"
    client = Codex([sys.executable, str(FAKE), str(log)], config={"x": 1})
    client.log = lambda: [json.loads(line) for line in log.read_text().splitlines()]
    yield client
    client.close()


def test_question_is_sent_with_the_screen(codex):
    heard = []
    assert codex.ask("What is this?", heard.append) == "completed"
    assert "".join(heard).split() == ["Hello", "there."]
    start = next(m for m in codex.log() if m["method"] == "turn/start")
    texts = [i["text"] for i in start["params"]["input"] if i["type"] == "text"]
    images = [i["url"] for i in start["params"]["input"] if i["type"] == "image"]
    assert texts == ["What is this?", "Screen version 1"]
    assert images == ["data:image/jpeg;base64,QUJD"]


def test_only_live_screen_is_reachable(tmp_path, monkeypatch):
    (tmp_path / "config.toml").write_text(
        '[mcp_servers.mail]\ncommand = "mail"\n[mcp_servers.live-screen]\ncommand = "x"\n'
    )
    monkeypatch.setenv("CODEX_HOME", str(tmp_path))
    config = codex_config(control=False)
    assert config["mcp_servers.mail.enabled"] is False
    assert config["mcp_servers.live-screen.enabled"] is True
    assert config["mcp_servers.live-screen.env"]["LIVE_SCREEN_CONTROL"] == "0"
    assert config["web_search"] == "disabled" and config["agents.enabled"] is False
    assert config[f"permissions.{config['default_permissions']}.filesystem"] == {":minimal": "read"}
    off = {COMMAND[i + 1] for i, word in enumerate(COMMAND) if word == "--disable"}
    assert {"shell_tool", "unified_exec", "view_image", "apps", "plugins"} <= off


@pytest.mark.parametrize("problem", ["refuse", "hang"])
def test_failed_start_leaves_no_process(tmp_path, monkeypatch, problem):
    started = []
    real = subprocess.Popen
    monkeypatch.setattr(
        subprocess, "Popen", lambda *a, **k: started.append(real(*a, **k)) or started[-1]
    )
    monkeypatch.setattr(brain, "PATIENCE", 0.5)
    with pytest.raises(CodexError):
        Codex([sys.executable, str(FAKE), str(tmp_path / "log"), problem], config={})
    assert started[0].poll() is not None


def test_ctrl_c_in_the_terminal_does_not_reach_codex(codex):
    # or it dies before we do, and that is announced as a failure
    assert os.getpgid(codex._process.pid) != os.getpgid(0)


def test_requests_for_permission_are_refused(codex):
    start = next(m for m in codex.log() if m["method"] == "thread/start")["params"]
    assert start["approvalPolicy"] == "never" and "sandbox" not in start
    heard = []
    codex.ask("approve this", heard.append)
    assert "".join(heard).split() == ["refused"]


def test_interrupt_ends_the_turn_and_the_next_question_works(codex):
    heard, result, cancel = [], [], threading.Event()
    turn = threading.Thread(
        target=lambda: result.append(codex.ask("a long job", heard.append, cancel))
    )
    turn.start()
    assert until(lambda: heard)
    cancel.set()
    turn.join(3)
    assert result == ["interrupted"]
    assert codex.ask("hello", heard.append) == "completed"


def test_interrupt_before_the_turn_has_started_is_not_lost(codex):
    real, result, cancel = codex.call, [], threading.Event()

    def call(method, params):
        if method == "turn/start":
            cancel.set()
        return real(method, params)

    codex.call = call
    turn = threading.Thread(target=lambda: result.append(codex.ask("a long job", print, cancel)))
    turn.start()
    turn.join(3)
    assert result == ["interrupted"]


def test_failures_are_reported(codex):
    with pytest.raises(CodexError, match="usage limit reached"):
        codex.ask("fail please", print)
    with pytest.raises(CodexError, match="stopped"):
        codex.ask("crash please", print)


# The conversation


class Brain:
    def __init__(self):
        self.asked, self.interrupts = [], 0
        self.finish = threading.Event()

    def ask(self, text, on_text, cancel):
        self.asked.append(text)
        on_text("Looking now. ")
        while "wait" in text and not cancel.is_set():
            if self.finish.wait(0.01):
                on_text("All done. ")
                break
        self.interrupts += cancel.is_set()
        return "interrupted" if cancel.is_set() else "completed"


@pytest.fixture
def talk():
    player, brain = Player(), Brain()
    mouth = Mouth(lambda text: text, player)
    conversation = Conversation(lambda audio: audio, brain, mouth, show=lambda *a: None)
    conversation.player, conversation.brain = player, brain
    yield conversation
    brain.finish.set()
    conversation.close()


def hear(conversation, text):
    conversation.on(Started())
    conversation.on(Ended(text))


def test_reply_is_spoken(talk):
    hear(talk, "hello")
    assert until(lambda: talk.player.played == ["Looking now."])


def test_talking_over_it_silences_it_at_once_and_asks_the_new_question(talk):
    talk.player.block = True
    hear(talk, "please wait")
    assert until(lambda: talk.player.played)
    talk.on(Started())
    assert talk.player.stopped.is_set()  # before anything has been transcribed
    talk.on(Ended("hello"))
    assert until(lambda: talk.brain.asked == ["please wait", "hello"])
    assert talk.brain.interrupts == 1


def test_a_noise_does_not_cancel_the_work(talk):
    hear(talk, "please wait")
    assert until(lambda: talk.player.played)
    hear(talk, "")
    time.sleep(0.05)
    assert talk.brain.interrupts == 0
    talk.brain.finish.set()
    assert until(lambda: talk.player.played[-1] == "All done.")


@pytest.mark.parametrize("words", ["Stop.", "stop stop", "Okay, stop!", "Cancel that.", "Never mind"])
def test_stop_words_only_stop(talk, words):
    hear(talk, "please wait")
    assert until(lambda: talk.brain.asked)
    hear(talk, words)
    assert until(lambda: talk.brain.interrupts == 1)
    time.sleep(0.05)
    assert talk.brain.asked == ["please wait"]


def test_a_sentence_that_contains_stop_is_still_asked(talk):
    hear(talk, "Stop the music player")
    assert until(lambda: talk.brain.asked == ["Stop the music player"])


def test_a_failed_turn_is_said_and_does_not_end_the_conversation(talk):
    real = talk.brain.ask

    def broken(text, on_text, cancel):
        raise CodexError("usage limit reached")

    talk.brain.ask = broken
    hear(talk, "hello")
    assert until(lambda: any("usage limit reached" in p for p in talk.player.played))
    talk.brain.ask = real
    hear(talk, "again")
    assert until(lambda: talk.brain.asked == ["again"])


def test_after_closing_nothing_more_is_asked_or_said(talk):
    heard = threading.Event()
    talk._transcribe = lambda audio: heard.wait(2) and audio
    hear(talk, "hello")
    talk.close()
    heard.set()
    time.sleep(0.1)
    assert talk.brain.asked == [] and talk.player.played == []


def test_codex_ending_as_we_close_is_not_a_failure(talk):
    asked = threading.Event()

    def ends(text, on_text, cancel):
        asked.set()
        cancel.wait(2)
        raise CodexError("Codex has stopped.")

    talk.brain.ask = ends
    hear(talk, "hello")
    assert asked.wait(2)
    talk.close()
    time.sleep(0.1)
    assert talk.player.played == []


# Quitting


@pytest.mark.parametrize(
    "ending, code, error",
    [
        ("raise KeyboardInterrupt", 0, ""),
        ("raise RuntimeError('The microphone stopped.')", 1, "The microphone stopped.\n"),
        ("os.kill(os.getpid(), signal.SIGTERM); time.sleep(5)", 0, ""),
        ("os.kill(os.getpid(), signal.SIGHUP); time.sleep(5)", 0, ""),  # the terminal was closed
    ],
)
def test_quitting_cleans_up_and_does_not_wait_for_speech_models(ending, code, error):
    program = f"""
import atexit, os, signal, sys, time
from live_screen.voice import talk
atexit.register(print, "Python shut down under a running model")  # which makes it abort
def converse(args):
    try:
        {ending}
    finally:
        print("cleaned up")
talk.converse = converse
sys.argv = ["live-screen-talk"]
talk.main()
"""
    done = subprocess.run([sys.executable, "-c", program], capture_output=True, text=True, timeout=20)
    assert (done.returncode, done.stdout.strip(), done.stderr) == (code, "cleaned up", error)
