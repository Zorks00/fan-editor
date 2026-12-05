from conftest import write

from faneditor.conflicts import detect


def test_nothing_running(tmp_path):
    write(tmp_path / "proc/1/comm", "systemd")
    assert detect(tmp_path) == []


def test_asusd_with_charger_profile_switching(tmp_path):
    write(tmp_path / "proc/5/comm", "asusd")
    write(tmp_path / "etc/asusd/asusd.ron", "(\n    change_platform_profile_on_ac: true,\n)")
    [found] = detect(tmp_path)
    assert found["service"] == "asusd"
    assert "charger" in found["message"]
    assert "Stop asusd" in found["message"]


def test_asusd_without_charger_switching(tmp_path):
    write(tmp_path / "proc/5/comm", "asusd")
    write(tmp_path / "etc/asusd/asusd.ron", "(change_platform_profile_on_ac: false,)")
    [found] = detect(tmp_path)
    assert "charger" not in found["message"]


def test_nbfc_and_tlp(tmp_path):
    write(tmp_path / "proc/7/comm", "nbfc_service")
    (tmp_path / "run/tlp").mkdir(parents=True)
    levels = {f["service"]: f["level"] for f in detect(tmp_path)}
    assert levels == {"nbfc": "error", "tlp": "warning"}
