"""Update checks: version order, reading GitHub releases, the window's notice and fanedit update."""

from __future__ import annotations

import io
import json
import os
import subprocess
import urllib.error
from dataclasses import replace

import pytest

from faneditor import updates
from faneditor.extras import EXTRAS
from faneditor.updates import SELF, UpdateError, check, is_newer, latest, version_key

SHA = "a" * 64


def release(version="0.2.0", app="fan-editor", digest=f"sha256:{SHA}", **extra):
    return {
        "tag_name": f"v{version}",
        "assets": [{"name": f"{app}-{version}.tar.gz", "digest": digest}],
        **extra,
    }


# --------------------------------------------------------------------------- versions


@pytest.mark.parametrize(
    ("newer", "older"),
    [
        ("0.2.0", "0.1.9"),
        ("0.1.10", "0.1.9"),
        ("1.0", "0.9.9"),
        ("0.1.0", "0.1.0.dev0"),
        ("0.1.0", "0.1.0rc1"),
        ("0.1.0rc1", "0.1.0b2"),
        ("0.1.0.dev2", "0.1.0.dev1"),
        ("v0.1.3", "0.1.2"),
        ("0.0.1", "nonsense"),
    ],
)
def test_version_order(newer, older):
    assert version_key(newer) > version_key(older)
    assert is_newer(newer, older)
    assert not is_newer(older, newer)


def test_same_version_is_not_newer():
    assert not is_newer("0.1.0", "0.1")
    assert is_newer("0.1.0", None)  # not installed: anything counts
    assert version_key("1.0+local") == version_key("1.0")  # local build tag is ignored


# --------------------------------------------------------------------------- releases


def test_latest_uses_github_fingerprint():
    new = latest(SELF, lambda repo: release())
    assert new is not None
    assert (new.version, new.asset, new.sha256) == ("0.2.0", "fan-editor-0.2.0.tar.gz", SHA)
    assert new.installer == "scripts/install.sh"
    assert new.url.endswith("/v0.2.0/fan-editor-0.2.0.tar.gz")


@pytest.mark.parametrize(
    "data",
    [
        None,  # no releases yet
        release(digest=None),  # no fingerprint: never offered
        release(digest="md5:abc"),
        release(app="something-else"),
        release(draft=True),
        release(prerelease=True),
    ],
)
def test_latest_skips_unusable_releases(data):
    assert latest(SELF, lambda repo: data) is None


def test_check_compares_with_what_is_installed(tmp_path):
    ke = replace(EXTRAS["key-editor"], prefix=tmp_path)
    (tmp_path / "VERSION").write_text("0.1.3\n")
    feeds = {
        SELF.repo: release("99.0"),
        ke.repo: release("0.1.3", app="key-editor"),
    }
    found = check([SELF, ke], lambda repo: feeds[repo])
    assert [a.id for a in found] == ["fan-editor"]  # Key Editor is already current

    feeds[ke.repo] = release("0.1.4", app="key-editor")
    assert [a.version for a in check([SELF, ke], lambda repo: feeds[repo])] == ["99.0", "0.1.4"]


def test_watched_lists_installed_extras_only(monkeypatch, tmp_path):
    monkeypatch.setattr(updates, "EXTRAS", {"key-editor": replace(EXTRAS["key-editor"],
                                                                  prefix=tmp_path)})  # fmt: skip
    monkeypatch.setattr(updates, "self_updates", lambda: True)
    assert [a.id for a in updates.watched()] == ["fan-editor"]
    (tmp_path / "VERSION").write_text("0.1.3")
    assert [a.id for a in updates.watched()] == ["fan-editor", "key-editor"]
    monkeypatch.setattr(updates, "self_updates", lambda: False)  # dnf/pacman install
    assert [a.id for a in updates.watched()] == ["key-editor"]


def test_self_updates_only_for_own_installer():
    assert updates.self_updates("/opt/fan-editor/venv/lib/python3.13/site-packages/faneditor/x.py")
    assert not updates.self_updates("/usr/lib/python3.13/site-packages/faneditor/__init__.py")
    assert not updates.self_updates("/home/me/src/fan-editor/src/faneditor/__init__.py")


class FakeRun:
    def __init__(self, code=0, out="", err="") -> None:
        self.result = subprocess.CompletedProcess([], code, out, err)
        self.calls: list[list[str]] = []

    def __call__(self, cmd, **_kw):
        self.calls.append(cmd)
        return self.result


def test_fetch_prefers_gh_login(monkeypatch):
    run = FakeRun(0, json.dumps(release()))
    monkeypatch.setattr(updates.shutil, "which", lambda _: "/usr/bin/gh")
    monkeypatch.setattr(updates.subprocess, "run", run)
    assert updates.fetch_latest("o/r")["tag_name"] == "v0.2.0"
    assert run.calls == [["gh", "api", "repos/o/r/releases/latest"]]

    monkeypatch.setattr(updates.subprocess, "run", FakeRun(1, err="HTTP 404: Not Found"))
    assert updates.fetch_latest("o/r") is None


def test_fetch_without_gh(monkeypatch):
    monkeypatch.setattr(updates.shutil, "which", lambda _: None)

    class Resp(io.BytesIO):
        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    monkeypatch.setattr(updates.urllib.request, "urlopen",
                        lambda req, timeout: Resp(json.dumps(release()).encode()))  # fmt: skip
    assert updates.fetch_latest("o/r")["tag_name"] == "v0.2.0"

    def http(code):
        def fail(req, timeout):
            raise urllib.error.HTTPError(req.full_url, code, "x", None, None)  # type: ignore[arg-type]

        return fail

    monkeypatch.setattr(updates.urllib.request, "urlopen", http(404))
    assert updates.fetch_latest("o/r") is None
    monkeypatch.setattr(updates.urllib.request, "urlopen", http(500))
    with pytest.raises(UpdateError, match="500"):
        updates.fetch_latest("o/r")

    def offline(req, timeout):
        raise OSError("network is unreachable")

    monkeypatch.setattr(updates.urllib.request, "urlopen", offline)
    with pytest.raises(UpdateError, match="couldn't reach GitHub"):
        updates.fetch_latest("o/r")


# --------------------------------------------------------------------------- fanedit update


def test_cli_update(monkeypatch, capsys):
    from faneditor.cli import main as cli

    new = replace(SELF, version="9.9.9")
    monkeypatch.setattr(updates, "watched", lambda: [SELF])
    monkeypatch.setattr(updates, "self_updates", lambda: True)
    monkeypatch.setattr(updates, "check", lambda apps: [])
    assert cli.main(["--no-color", "update"]) == 0
    assert "up to date" in capsys.readouterr().out

    monkeypatch.setattr(updates, "check", lambda apps: [new])
    installed = []
    monkeypatch.setattr(cli, "_install_release", lambda app: installed.append(app) or 0)
    assert cli.main(["--no-color", "update", "--check"]) == 0
    out = capsys.readouterr().out
    assert "9.9.9" in out and not installed
    assert cli.main(["--no-color", "update"]) == 0
    assert installed == [new]

    def offline(apps):
        raise UpdateError("couldn't reach GitHub (offline)")

    monkeypatch.setattr(updates, "check", offline)
    assert cli.main(["--no-color", "update"]) == 1
    assert "couldn't reach GitHub" in capsys.readouterr().err


# --------------------------------------------------------------------------- window

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
QtWidgets = pytest.importorskip("PySide6.QtWidgets", exc_type=ImportError)


@pytest.fixture
def gui(tmp_path, monkeypatch):
    """A main window and compact window with settings in a temporary file."""
    from PySide6.QtCore import QSettings
    from PySide6.QtWidgets import QApplication, QMessageBox

    from faneditor.gui import dialogs
    from faneditor.gui import updates as gui_updates
    from faneditor.gui import window as gui_window
    from faneditor.gui.compact import CompactWindow
    from faneditor.gui.connection import DemoConnection
    from faneditor.gui.window import MainWindow

    QApplication.instance() or QApplication([])
    store = QSettings(str(tmp_path / "settings.ini"), QSettings.Format.IniFormat)
    for mod in (gui_updates, gui_window):
        monkeypatch.setattr(mod, "settings", lambda: store)
    shown: list[str] = []
    for name in ("warning", "information"):
        monkeypatch.setattr(QMessageBox, name, lambda *a, **k: shown.append(a[2]))
    monkeypatch.setattr(dialogs, "confirm", lambda *a, **k: True)
    conn = DemoConnection(tmp_path / "config.toml")
    conn.timer.stop()
    win = MainWindow(conn)
    compact = CompactWindow(conn, win)
    yield win, compact, shown
    compact.really_quit = win.really_quit = True
    compact.close()
    win.close()


def wait_for(condition, ms=3000):
    from PySide6.QtCore import QCoreApplication, QElapsedTimer

    t = QElapsedTimer()
    t.start()
    while not condition() and t.elapsed() < ms:
        QCoreApplication.processEvents()
    return condition()


def test_check_shows_update_and_notifies_once(gui):
    win, compact, _ = gui
    new = replace(SELF, version="9.9.9", sha256=SHA)
    win.updates._check = lambda: [new]
    notes = []

    class Notifier:
        def notify(self, body, **_kw):
            notes.append(body)

    win.notifier = Notifier()
    errors = []
    win.updates.checked.connect(errors.append)
    win.updates.check_now()
    assert wait_for(lambda: errors)
    assert errors == [""] and win.updates.available == {"fan-editor": new}
    assert compact.update_row.isVisibleTo(compact)
    assert "Fan Editor 9.9.9 is available" in compact.update_text.text()
    assert len(notes) == 1

    win.updates.available = {}
    win.updates.check_now()
    assert wait_for(lambda: len(errors) == 2)
    assert len(notes) == 1  # same version: no second popup

    win.updates.installed("fan-editor")
    assert not compact.update_row.isVisibleTo(compact)


def test_automatic_check_can_be_turned_off(gui):
    win, _, _ = gui
    calls = []
    win.updates._check = lambda: calls.append(1) or []
    win.updates.set_enabled(False)
    win.updates.check_now()
    assert not win.updates.busy and not calls
    win.updates.check_now(manual=True)  # "Check now" still works
    assert wait_for(lambda: not win.updates.busy) and calls == [1]


def test_settings_check_now_reports(gui):
    from faneditor.gui.pages import SettingsPage
    from faneditor.updates import UpdateError

    win, _, _ = gui
    page = next(p for p in win.pages if isinstance(p, SettingsPage))
    win.updates._check = lambda: []
    page._check_updates()
    assert wait_for(lambda: "up to date" in page.update_state.text())

    def offline():
        raise UpdateError("couldn't reach GitHub (offline)")

    win.updates._check = offline
    page._check_updates()
    assert wait_for(lambda: "Couldn't check" in page.update_state.text())
    assert page.check_btn.isEnabled()

    win.updates._check = lambda: [replace(SELF, version="9.9.9")]
    page._check_updates()
    assert wait_for(lambda: "Available: Fan Editor 9.9.9" in page.update_state.text())
    page.auto_update.setChecked(False)
    assert not win.updates.enabled()


def test_extras_card_offers_newer_release(gui, tmp_path):
    from faneditor.gui.pages import ExtraCard

    win, _, _ = gui
    extra = replace(EXTRAS["key-editor"], prefix=tmp_path / "ke")
    extra.prefix.mkdir()
    (extra.prefix / "VERSION").write_text(extra.version)
    card = ExtraCard(win, extra)
    assert card.state.text().startswith("Installed")
    win.updates.available = {extra.id: replace(extra, version="0.9.0")}
    card.refresh()
    assert card.install.text() == "Update to 0.9.0"
    assert card.target().version == "0.9.0"


def test_install_job_runs_command_and_reports(gui, tmp_path):
    from faneditor.gui.updates import InstallJob

    results = []
    ok = InstallJob(SELF)
    ok.finished.connect(lambda *r: results.append(r))
    ok.run_command(["true"], cleanup=tmp_path / "gone")
    assert wait_for(lambda: results)
    assert results[-1] == (True, "")

    bad = InstallJob(SELF)
    bad.finished.connect(lambda *r: results.append(r))
    bad.run_command(["sh", "-c", "echo nope >&2; exit 3"])
    assert wait_for(lambda: len(results) == 2)
    assert results[-1][0] is False and "code 3" in results[-1][1] and "nope" in results[-1][1]


def test_install_job_download_failure(gui, monkeypatch, tmp_path):
    from faneditor.extras import ExtraError
    from faneditor.gui import updates as gui_updates

    monkeypatch.setattr(gui_updates, "CACHE", tmp_path / "cache")

    def fail(app, dest):
        raise ExtraError("the download doesn't match its fingerprint")

    monkeypatch.setattr(gui_updates, "download", fail)
    results, steps = [], []
    job = gui_updates.InstallJob(SELF)
    job.progress.connect(steps.append)
    job.finished.connect(lambda *r: results.append(r))
    job.start()
    assert wait_for(lambda: results)
    assert results == [(False, "the download doesn't match its fingerprint")]
    assert "fingerprint" in steps[0]
    assert not any((tmp_path / "cache").iterdir())  # the work folder was removed


def test_compact_update_flow(gui, monkeypatch):
    from faneditor.gui import updates as gui_updates

    win, compact, shown = gui
    restarted = []
    monkeypatch.setattr(gui_updates, "restart_app", lambda quit_app: restarted.append(quit_app))
    ke = replace(EXTRAS["key-editor"], version="0.9.0")
    win.updates.available = {"key-editor": ke}
    win.updates.changed.emit()
    assert compact.update_text.text() == "Key Editor 0.9.0 is available."

    class Job:
        def __init__(self, app, parent) -> None:
            from PySide6.QtCore import QObject, Signal

            class S(QObject):
                progress = Signal(str)
                finished = Signal(bool, str)

            self.s = S()
            self.progress, self.finished = self.s.progress, self.s.finished

        def start(self):
            self.finished.emit(True, "")

    monkeypatch.setattr(gui_updates, "InstallJob", Job)
    compact._install_update()
    assert "Key Editor 0.9.0 is installed." in shown
    assert not compact.update_row.isVisibleTo(compact) and not restarted

    win.updates.available = {"fan-editor": replace(SELF, version="9.9.9")}
    win.updates.changed.emit()
    compact._install_update()
    assert restarted  # Fan Editor itself: offer a restart

    class FailingJob(Job):
        def start(self):
            self.finished.emit(False, "That didn't finish (code 126).")

    monkeypatch.setattr(gui_updates, "InstallJob", FailingJob)
    win.updates.available = {"key-editor": ke}
    win.updates.changed.emit()
    compact._install_update()
    assert shown[-1] == "That didn't finish (code 126)."
    assert compact.update_row.isVisibleTo(compact)  # still offered


@pytest.mark.parametrize("tag", ["v1.0/../../x", "v1.0; rm -rf ~", "vlatest", "v1.0 ", "v-1"])
def test_odd_version_tags_are_never_offered(tag):
    data = {"tag_name": tag, "assets": [{"name": f"fan-editor-{tag[1:]}.tar.gz",
                                         "digest": f"sha256:{SHA}"}]}  # fmt: skip
    assert latest(SELF, lambda repo: data) is None
