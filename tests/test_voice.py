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
from live_screen.voice.ears import CHUNK, RATE, Ended, Endpointer, Started, Transcriber  # noqa: E402
from live_screen.voice.echo import Room, find, is_echo, remove_echo  # noqa: E402
from live_screen.voice.mouth import Mouth, Sentences, Speaker, Voice  # noqa: E402
from live_screen.voice.talk import COMMAND, Conversation, codex_config, unfinished  # noqa: E402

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
        return self.played[-1] + " (rest)" if self.block and self.played else None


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
    assert not mouth.speaking  # or you would not be heard while you are talking
    mouth.release()
    assert until(lambda: player.played == ["later"])


def test_one_failure_to_play_does_not_end_all_speech():
    player = Player()
    start = player.start

    def fails(clip):
        player.start = start
        raise OSError("out of memory")

    player.start = fails
    mouth = Mouth(lambda text: text, player)
    mouth.say("one")
    mouth.say("two")
    assert until(lambda: player.played == ["two"])
    assert until(lambda: not mouth.speaking)


def test_a_pause_in_the_middle_of_a_sentence_picks_up_where_it_was():
    player = Player(block=True)
    mouth = Mouth(lambda text: text, player)
    mouth.say("one")
    mouth.say("two")
    assert until(lambda: player.played == ["one"])
    mouth.hold()
    assert player.stopped.is_set()
    time.sleep(0.05)
    assert player.played == ["one"]
    mouth.release()
    assert until(lambda: player.played == ["one", "one (rest)"])
    player.stopped.set()  # it finished
    assert until(lambda: player.played[-1] == "two")
    player.stopped.set()
    assert until(lambda: not mouth.speaking)


def test_mouth_remembers_what_could_still_be_heard():
    player = Player(block=True)
    mouth = Mouth(lambda text: text, player)
    mouth.say("one")
    assert until(lambda: player.played == ["one"])
    assert mouth.lately(0) == ["one"]
    player.stopped.set()
    assert until(lambda: not mouth.speaking)
    assert mouth.lately(2) == ["one"]
    time.sleep(0.06)
    assert mouth.lately(0.05) == []


def test_speaker_gives_back_what_was_not_played(monkeypatch):
    monkeypatch.setattr(subprocess, "Popen", lambda *a, **k: subprocess_stub())
    speaker = Speaker(rate=1000)
    clip = np.arange(1000, dtype=np.float32)
    speaker.start(clip)
    speaker._began -= 0.8
    rest = speaker.stop()
    assert 380 <= rest[0] <= 520  # a little is repeated, so no word is lost
    speaker.start(clip)
    speaker._began -= 2
    assert speaker.stop() is None


class subprocess_stub:
    def kill(self):
        pass


# Keeping up on a busy computer


def test_unclear_words_are_not_tried_again(monkeypatch):
    """Six tries at "no, no, no, no" took a minute, and all you said next had to wait."""
    asked = []

    class Model:
        def __init__(self, *args, **kwargs):
            pass

        def transcribe(self, audio, **options):
            asked.append(options)
            return [], None

    monkeypatch.setattr("faster_whisper.WhisperModel", Model)
    Transcriber()(np.zeros(RATE, dtype=np.float32), "a hint")
    assert asked[-1]["temperature"] == 0 and asked[-1]["hotwords"] == "a hint"


def test_preparing_speech_leaves_room_for_hearing(monkeypatch):
    """By default it keeps every core busy, even just waiting: hearing took 7 s, not 1."""
    made = []

    class Kokoro:
        @classmethod
        def from_session(cls, session, voices):
            return cls()

        def create(self, text, voice):
            return np.zeros(1), 24000

    monkeypatch.setattr("kokoro_onnx.Kokoro", Kokoro)
    monkeypatch.setattr(
        "onnxruntime.InferenceSession", lambda model, options, **_: made.append(options)
    )
    Voice("model", "voices")
    [options] = made
    assert options.intra_op_num_threads == 4
    assert options.get_session_config_entry("session.intra_op.allow_spinning") == "0"


# Not hearing itself


@pytest.fixture
def audio(tmp_path, monkeypatch):
    """A made-up PipeWire. Devices are in `audio.ports`, defaults in `audio.default`."""

    class Audio:
        ports = ["desk:capture_FL", "desk:capture_FR", "laptop:playback_FL", "laptop:monitor_FL",
                 "laptop:monitor_FR", "tv:monitor_FL"]  # fmt: skip
        default = {"source": "desk", "sink": "laptop"}

        def write(self):
            (tmp_path / "ports").write_text("\n".join(self.ports) + "\n")
            for kind, name in self.default.items():
                (tmp_path / kind).write_text(name + "\n")

        def links(self):
            log = tmp_path / "links"
            lines = log.read_text().splitlines() if log.exists() else []
            log.write_text("")
            return [line.replace(f"live-screen-{os.getpid()}", "us") for line in lines]

    scripts = {
        "pw-link": f'[ "$1" = -o ] && exec cat {tmp_path}/ports\n'
        f'[ "$1" = -i ] && echo live-screen-{os.getpid()}:input_FR && exit\necho "$@" >> {tmp_path}/links',
        "pactl": f'case $1 in get-default-*) cat {tmp_path}/${{1#get-default-}};; esac',
        "pw-record": "exec sleep 5",
    }
    for name, body in scripts.items():
        (tmp_path / name).write_text(f"#!/bin/sh\n{body}\n")
        (tmp_path / name).chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
    audio = Audio()
    audio.write()
    return audio


def test_microphone_and_speakers_share_one_recording(audio):
    room = Room(None, None)
    try:
        assert audio.links() == [
            "desk:capture_FL us:input_FL",
            "desk:capture_FR us:input_FL",
            "laptop:monitor_FL us:input_FR",
            "laptop:monitor_FR us:input_FR",
        ]
        audio.default = {"source": "desk", "sink": "tv"}  # sound now comes from the monitor
        audio.write()
        room.connect()
        links = audio.links()
        assert "-d laptop:monitor_FL us:input_FR" in links and "tv:monitor_FL us:input_FR" in links
        assert not any(line.startswith("-d desk") for line in links)
    finally:
        room.close()


def test_chosen_devices_are_used_even_if_they_are_not_the_default(audio):
    room = Room("laptop.monitor", "tv")
    room.close()
    assert audio.links() == [
        "laptop:monitor_FL us:input_FL",
        "laptop:monitor_FR us:input_FL",
        "tv:monitor_FL us:input_FR",
        "laptop:monitor_FL us:input_FR",  # where other programs play
        "laptop:monitor_FR us:input_FR",
    ]


def test_a_failed_link_is_not_ignored(audio, tmp_path):
    """It would be deaf without saying so. Being linked already is fine."""
    script = (tmp_path / "pw-link").read_text()
    (tmp_path / "pw-link").write_text(script + "echo 'failed to link ports: File exists' >&2; exit 1")
    Room(None, None).close()
    (tmp_path / "pw-link").write_text(script + "echo 'failed to link ports: Not allowed' >&2; exit 1")
    with pytest.raises(RuntimeError, match="Not allowed"):
        Room(None, None)


def test_a_missing_microphone_does_not_stop_it_following_the_speakers(audio):
    room = Room(None, None)
    try:
        audio.links()
        audio.ports = ["tv:monitor_FL"]
        audio.default = {"source": "desk", "sink": "tv"}
        audio.write()
        with pytest.raises(RuntimeError, match="desk"):
            room.connect()
        assert "tv:monitor_FL us:input_FR" in audio.links()
    finally:
        room.close()


def test_a_recorder_that_does_not_react_cannot_block_quitting(audio, tmp_path):
    """pw-record can't when nobody reads what it writes any more."""
    (tmp_path / "pw-record").write_text("#!/bin/sh\ntrap '' TERM\nexec sleep 5\n")
    room = Room(None, None)
    time.sleep(0.2)
    began = time.monotonic()
    room.close()
    assert time.monotonic() - began < 1


def test_without_a_microphone_or_pipewire_it_says_so(audio, monkeypatch):
    audio.ports = ["laptop:monitor_FL"]
    audio.write()
    with pytest.raises(RuntimeError, match="desk"):
        Room(None, None)
    monkeypatch.setenv("PATH", "")
    with pytest.raises(RuntimeError):
        Room(None, None)


def noise(seconds, seed=0):
    return np.random.default_rng(seed).normal(size=int(RATE * seconds)).astype(np.float32) * 0.1


@pytest.mark.parametrize("delay", [0.005, 0.15, 0.4])  # laptop speakers, then a slow HDMI monitor
def test_what_is_played_is_removed_however_late_it_arrives(delay):
    played = noise(12)
    late = np.concatenate([np.zeros(int(RATE * delay), dtype=np.float32), played])[: len(played)] / 2
    starts = range(0, len(late) - CHUNK + 1, CHUNK)
    cleaned = list(remove_echo((late[i : i + CHUNK], played[i : i + CHUNK]) for i in starts))
    assert all(len(c) == CHUNK for c in cleaned) and len(cleaned) >= len(starts) - 1
    end = np.concatenate(cleaned)[-RATE * 4 :]
    assert np.mean(end**2) < np.mean(late[-RATE * 4 :] ** 2) / 100  # 20 dB


SPOKEN = ["If you upload the video or point me to a local copy, I can play it."]


@pytest.mark.parametrize(
    "heard, spoken",
    [
        ("I can play.", SPOKEN),
        ("Play a local cop.", ["I can play a local copy if you provide one."]),
        ("Where is your local?", ["Where is your local copy of “Per La Vita” saved?"]),
        ("keep looking for.", ["Did you want me to keep looking for a local copy of “Per La Vita”?"]),
        ("yes", ["Should I send it? Say yes to go ahead."]),
        ("if you upload a video or point me", SPOKEN),
        ("Non-blocking.", ["The call is non-blocking."]),  # not the French no
        ("non-empty list", ["It returns a non-empty list."]),
    ],
)
def test_its_own_words_are_recognised(heard, spoken):
    assert is_echo(heard, spoken)


@pytest.mark.parametrize(
    "heard, spoken",
    [
        ("I can play.", []),  # it was silent
        ("It's not copyrighted.", ["You can watch it for free on YouTube."]),
        ("We can play it, don't worry about the copyrights.", SPOKEN),
        ("Forget it, go to Spotify and play Per La Vita.", ["You can click “Per La Vita” to play it."]),
        ("No", ["Should I send it, yes or no?"]),  # never lose a refusal
        ("Stop.", ["Move the mouse to stop."]),
        ("Non.", ["The call is non-blocking."]),
        ("Non, pas ça.", ["Non, pas ça."]),
        ("Don't send it", ["I don't send it until you agree."]),
        ("Play the first video.", ["Do you want me to play the third video?"]),
        ("You can't play it here.", ["You can play it here."]),
    ],
)
def test_the_users_words_are_not_taken_for_its_own(heard, spoken):
    assert not is_echo(heard, spoken)


def test_an_unknown_device_is_refused(tmp_path, monkeypatch):
    (tmp_path / "pactl").write_text("#!/bin/sh\nprintf '7\\tdesk_mic\\tPipeWire\\n'\n")
    (tmp_path / "pactl").chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:{os.environ['PATH']}")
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


def test_it_is_told_whether_it_can_click(codex, tmp_path):
    def told(client):
        [start] = [m for m in client.log() if m["method"] == "thread/start"]
        return start["params"]["developerInstructions"]

    assert "press play" not in told(codex) and "--control" in told(codex)
    log = tmp_path / "log2"
    other = Codex([sys.executable, str(FAKE), str(log)], config={}, control=True)
    other.log = lambda: [json.loads(line) for line in log.read_text().splitlines()]
    try:
        assert "press play" in told(other) and "--control" not in told(other)
    finally:
        other.close()


def test_a_question_cancelled_before_it_was_sent_is_reported(codex):
    cancel = threading.Event()
    cancel.set()
    assert codex.ask("What is this?", print, cancel) == "unsent"
    assert not [m for m in codex.log() if m["method"] == "turn/start"]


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
    player, brain, shown = Player(), Brain(), []
    mouth = Mouth(lambda text: text, player)
    conversation = Conversation(lambda audio, hint: audio, brain, mouth, show=lambda *a: shown.append(a))
    conversation.shown = shown
    conversation.player, conversation.brain = player, brain
    yield conversation
    brain.finish.set()
    conversation.close()


def hear(conversation, text):
    conversation.on(Started(None))
    conversation.on(Ended(text))


def test_reply_is_spoken(talk):
    hear(talk, "hello")
    assert until(lambda: talk.player.played == ["Looking now."])


def test_talking_over_it_silences_it_at_once_and_asks_the_new_question(talk):
    talk.player.block = True
    hear(talk, "please wait")
    assert until(lambda: talk.player.played)
    talk.on(Started(None))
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


def test_a_noise_only_pauses_what_it_is_saying(talk):
    talk.player.block = True
    hear(talk, "hello.")
    assert until(lambda: talk.player.played == ["Looking now."])
    hear(talk, "")
    assert until(lambda: talk.player.played == ["Looking now.", "Looking now. (rest)"])


def test_its_own_voice_neither_cancels_nor_asks(talk):
    talk.player.block = True
    hear(talk, "please wait.")
    assert until(lambda: talk.player.played == ["Looking now."])
    hear(talk, "looking now")
    assert until(lambda: len(talk.player.played) == 2)  # it went on talking
    assert talk.brain.asked == ["please wait."] and talk.brain.interrupts == 0


def test_a_prompt_answer_is_not_taken_for_its_own_voice(talk):
    talk.brain.ask = lambda text, on_text, cancel: talk.brain.asked.append(text) or on_text(
        "Do you want the first one or the second one? "
    )
    hear(talk, "hello.")
    assert until(lambda: talk.player.played and not talk._mouth.speaking)
    time.sleep(1)
    hear(talk, "The second one.")
    assert until(lambda: talk.brain.asked == ["hello.", "The second one."])


def test_with_headphones_nothing_is_taken_for_its_own_voice(talk):
    talk._echo = False
    talk.player.block = True
    hear(talk, "hello.")
    assert until(lambda: talk.player.played == ["Looking now."])
    hear(talk, "Looking now.")
    assert until(lambda: talk.brain.asked == ["hello.", "Looking now."])


def test_what_codex_did_not_get_yet_is_sent_with_what_follows(talk):
    real, begun = talk.brain.ask, threading.Event()

    def slow_to_look(text, on_text, cancel):
        begun.set()
        cancel.wait(2)
        return "unsent"

    talk.brain.ask = slow_to_look
    hear(talk, "Open the settings.")
    assert begun.wait(2)
    talk.brain.ask = real
    hear(talk, "And make the text bigger.")
    assert until(lambda: talk.brain.asked == ["Open the settings. And make the text bigger."])


def test_a_sentence_cut_in_two_is_asked_as_one(talk):
    hear(talk, "Go to Spotify and")
    talk.on(Started(None))
    time.sleep(0.05)
    assert talk.brain.asked == []
    talk.on(Ended("play the first song."))
    assert until(lambda: talk.brain.asked == ["Go to Spotify and play the first song."])


def test_an_unfinished_sentence_is_given_a_moment(talk):
    hear(talk, "I just wanted you to...")
    time.sleep(0.2)
    assert talk.brain.asked == []
    hear(talk, "open the homepage.")
    assert until(lambda: talk.brain.asked == ["I just wanted you to... open the homepage."])
    hear(talk, "What about")
    assert until(lambda: talk.brain.asked[1:] == ["What about"], 2)  # nothing followed


def test_words_followed_by_a_noise_are_still_asked(talk):
    talk.on(Started(None))
    talk.on(Ended("hello."))
    talk.on(Started(None))
    talk.on(Ended(""))
    assert until(lambda: talk.brain.asked == ["hello."])


def test_stop_also_drops_what_was_not_asked_yet(talk):
    hear(talk, "Delete the")
    hear(talk, "stop")
    time.sleep(1)
    assert talk.brain.asked == []


def test_the_last_reply_helps_recognise_names(talk):
    hints = []
    talk._transcribe = lambda audio, hint: hints.append(hint) or audio
    hear(talk, "hello.")
    assert until(lambda: talk.player.played == ["Looking now."])
    hear(talk, "again.")
    assert until(lambda: len(hints) == 2)
    assert hints == ["", "Looking now."]


@pytest.mark.parametrize("text, more", [("Open it.", False), ("Why?", False), ("so I", True), ("to...", True)])
def test_unfinished_sentences(text, more):
    assert unfinished(text) == more


def test_after_closing_nothing_more_is_asked_or_said(talk):
    heard = threading.Event()
    talk._transcribe = lambda audio, hint: heard.wait(2) and audio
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
    assert not [text for _, text in talk.shown if "went wrong" in text]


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
