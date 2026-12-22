import pytest

from live_screen import launcher
from live_screen.control import Control


def allow():
    pass


def entry(folder, name, body):
    folder.mkdir(parents=True, exist_ok=True)
    (folder / name).write_text("[Desktop Entry]\nType=Application\n" + body)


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
