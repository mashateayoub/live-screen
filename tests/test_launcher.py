import pytest

from live_screen import launcher
from live_screen.control import Control
from live_screen.privacy import Privacy


def allow():
    pass


def entry(folder, name, body):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("[Desktop Entry]\nType=Application\n" + body)


@pytest.fixture(autouse=True)
def pretend_programs_exist(monkeypatch):
    real = launcher.shutil.which
    fake = {"brave", "gedit", "beta", "toy", "ex"}
    monkeypatch.setattr(launcher.shutil, "which", lambda c: c if c in fake else real(c))


@pytest.fixture
def apps(tmp_path, monkeypatch):
    mine = tmp_path / "home"
    monkeypatch.setenv("XDG_DATA_HOME", str(mine))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "system"))
    folder = mine / "applications"
    entry(folder, "brave-browser.desktop", "Name=Brave\nGenericName=Web Browser\nExec=brave %U\n")
    entry(folder, "gedit.desktop", "Name=Text Editor\nExec=gedit %F\n")
    entry(folder, "hidden.desktop", "Name=Hidden Thing\nNoDisplay=true\nExec=x\n")
    entry(folder, "term.desktop", "Name=Terminal Thing\nTerminal=true\nExec=x\n")
    entry(folder, "other.desktop", "Name=Brave Beta\nExec=beta\n")
    (folder / "broken.desktop").write_text("not a desktop file")
    return launcher.installed()


def test_reads_only_launchable_apps(apps):
    assert sorted(a.name for a in apps) == ["Brave", "Brave Beta", "Text Editor"]
    assert next(a for a in apps if a.name == "Brave").command == ("brave",)  # %U removed


def test_find_prefers_exact_and_explains(apps):
    assert launcher.find(apps, "brave").name == "Brave"
    assert launcher.find(apps, "web browser").name == "Brave"
    assert launcher.find(apps, "text").name == "Text Editor"
    with pytest.raises(ValueError, match="No installed app"):
        launcher.find(apps, "chrome")
    with pytest.raises(ValueError, match="More than one"):
        launcher.find(apps, "bra") 
    with pytest.raises(ValueError):
        launcher.find(apps, "")


def test_opens_the_app_and_never_runs_anything_else(x11, tmp_path, monkeypatch):
    mark = tmp_path / "started"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    entry(tmp_path / "home" / "applications", "mark.desktop", f"Name=Marker\nExec=touch {mark}\n")
    control = Control((0, 0, 1280, 800))
    try:
        control.open_app("marker", allow, wait=0.3)
        with pytest.raises(ValueError):
            control.open_app("touch /tmp/evil", allow, wait=0.3)
    finally:
        control.close()
    import time

    time.sleep(0.3)
    assert mark.exists()


def test_paused_means_nothing_starts(x11, tmp_path, monkeypatch):
    from live_screen.guard import Paused

    mark = tmp_path / "started"
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home"))
    entry(tmp_path / "home" / "applications", "mark.desktop", f"Name=Marker\nExec=touch {mark}\n")

    def paused():
        raise Paused

    control = Control((0, 0, 1280, 800))
    try:
        with pytest.raises(Paused):
            control.open_app("marker", paused, wait=0.1)
    finally:
        control.close()
    assert not mark.exists()


def test_a_hidden_user_entry_hides_the_system_one(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "system"))
    (tmp_path / "home" / "applications").mkdir(parents=True)
    (tmp_path / "home" / "applications" / "toy.desktop").write_text("[Desktop Entry]\nHidden=true\n")
    entry(tmp_path / "system" / "applications", "toy.desktop", "Name=Toy\nExec=toy\n")
    assert launcher.installed() == []


def test_field_codes_are_filled_in_not_deleted(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    entry(
        tmp_path / "applications", "x.desktop",
        "Name=Example\nIcon=exicon\nExec=ex --title %c --desktop %k %i %U 100%% %f\n",
    )  # fmt: skip
    (app,) = launcher.installed()
    assert app.command == (
        "ex", "--title", "Example", "--desktop", str(tmp_path / "applications/x.desktop"),
        "--icon", "exicon", "100%",
    )  # fmt: skip


def test_working_directory_is_kept(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    work = tmp_path / "work"
    work.mkdir()
    entry(tmp_path / "applications", "x.desktop", f"Name=X\nPath={work}\nExec=pwd\n")
    entry(tmp_path / "applications", "y.desktop", "Name=Y\nPath=/does/not/exist\nExec=pwd\n")
    cwds = {a.name: a.cwd for a in launcher.installed()}
    assert cwds == {"X": str(work), "Y": None}


def test_an_app_that_was_removed_but_left_its_entry_is_skipped(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    folder = tmp_path / "applications"
    entry(folder, "gone.desktop", "Name=Gone Files\nGenericName=File Manager\nExec=no-such-program %F\n")
    entry(folder, "tried.desktop", "Name=Tried Files\nTryExec=/no/such/file\nExec=pwd\n")
    entry(folder, "nemo.desktop", "Name=Files\nExec=pwd\n")
    assert [a.name for a in launcher.installed()] == ["Files"]
    with pytest.raises(ValueError, match="There is: Files."):
        launcher.find(launcher.installed(), "file manager")


def test_an_app_can_start_from_its_own_folder(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    game = tmp_path / "game"
    game.mkdir()
    (game / "start.sh").write_text("#!/bin/sh\n")
    (game / "start.sh").chmod(0o755)
    entry(tmp_path / "applications", "game.desktop", f"Name=Game\nPath={game}\nExec=./start.sh\n")
    assert [a.name for a in launcher.installed()] == ["Game"]


def test_apps_for_another_desktop_are_skipped(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "none"))
    folder = tmp_path / "applications"
    entry(folder, "update.desktop", "Name=Updates\nNotShowIn=KDE;\nExec=pwd\n")
    entry(folder, "update-kde.desktop", "Name=Updates\nOnlyShowIn=KDE;\nExec=pwd\n")
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "ubuntu:XFCE")
    assert [a.id for a in launcher.installed()] == ["update"]
    monkeypatch.setenv("XDG_CURRENT_DESKTOP", "KDE")
    assert [a.id for a in launcher.installed()] == ["update-kde"]
    monkeypatch.delenv("XDG_CURRENT_DESKTOP")  # unknown: show both, and how to choose
    with pytest.raises(ValueError, match=r"Updates \(update\), Updates \(update-kde\)"):
        launcher.find(launcher.installed(), "updates")
    with pytest.raises(ValueError, match=r"There is: Updates \(update\), Updates \(update-kde\)"):
        launcher.find(launcher.installed(), "chrome")
    assert launcher.find(launcher.installed(), "update-kde").id == "update-kde"


def test_apps_are_not_listed_when_some_are_private(x11, apps):
    """The words may match a window's title only, so we can't tell which app to leave out."""
    control = Control((0, 0, 1280, 800), privacy=Privacy(["mots de passe"]))
    try:
        with pytest.raises(ValueError) as error:
            control.open_app("nothing like it", allow, wait=0.1)
    finally:
        control.close()
    assert "No installed app" in str(error.value) and "Brave" not in str(error.value)
