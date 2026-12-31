import subprocess
import sys
import time
from pathlib import Path

import pytest

from clipagent import cli, media

ROOT = Path(__file__).parent.parent


@pytest.fixture
def home(tmp_path, monkeypatch):
    monkeypatch.setenv("CLIPAGENT_HOME", str(tmp_path / "data"))
    monkeypatch.setenv("CLIPAGENT_SECRETS", str(tmp_path / "secrets"))
    monkeypatch.chdir(tmp_path)
    return tmp_path


def test_all_well(home, capsys):
    assert cli.main(["doctor"]) == 0
    out = capsys.readouterr().out
    assert "FFmpeg can make videos with captions" in out and "PROBLEM" not in out
    assert "DRY RUN" in out and "Everything needed is working" in out


def test_missing_ffmpeg(home, capsys, monkeypatch):
    monkeypatch.setattr(media.shutil, "which", lambda name: None)
    assert cli.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "FFmpeg, the video tool, is not installed" in out and "What to do: Run the setup script" in out


def test_ffmpeg_without_captions(home, capsys, monkeypatch):
    real = media.run
    monkeypatch.setattr(media, "run", lambda cmd, **kw: real([c.replace("ass=", "nofilter=") for c in cmd], **kw))
    assert cli.main(["doctor"]) == 1
    assert "cannot make a video with captions" in capsys.readouterr().out


def test_full_disk_and_missing_part(home, capsys, monkeypatch):
    from clipagent import doctor

    monkeypatch.setattr(doctor.shutil, "disk_usage", lambda p: type("U", (), {"free": 1e9})())
    monkeypatch.setitem(sys.modules, "yt_dlp", None)
    assert cli.main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "Only 1.0 GB" in out and "YouTube downloader does not work" in out and "2 problem(s)" in out


def test_broken_settings_file(home, capsys):
    (home / "config.toml").write_text("[render]\nlayout = 'round'")
    assert cli.main(["doctor"]) == 2
    err = capsys.readouterr().err
    assert "render.layout" in err and "Traceback" not in err


@pytest.mark.parametrize("crash", [False, True])
def test_start_opens_a_working_page_and_stops_cleanly(home, crash):
    import socket

    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    command = [sys.executable, "-m", "clipagent.cli", "start", "--port", str(port), "--no-browser"]
    process = subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
    try:
        for _ in range(120):
            if cli._port_open(port):
                break
            time.sleep(0.25)
        else:
            raise AssertionError("the dashboard never answered")
        second = subprocess.run(command, capture_output=True, text=True, timeout=60)
        assert second.returncode == 1 and "running already" in second.stdout
    finally:
        process.kill() if crash else process.terminate()
        process.communicate(timeout=30)
    for _ in range(40):  # nothing stays behind, not even after a crash
        if not cli._port_open(port):
            break
        time.sleep(0.25)
    assert not cli._port_open(port)


def test_scripts_are_well_formed():
    for name in ("setup-mac.command", "start-mac.command", "scripts/common-mac.sh"):
        data = (ROOT / name).read_bytes()
        assert b"\r" not in data and data.isascii()
        if sys.platform != "win32":  # there, "bash" is only a placeholder
            assert subprocess.run(["bash", "-n", str(ROOT / name)]).returncode == 0
    for name in ("setup-windows.bat", "start-windows.bat", "scripts/setup-windows.ps1", "scripts/start-windows.ps1", "scripts/common-windows.ps1", "update-windows.bat", "scripts/update-windows.ps1"):
        assert (ROOT / name).read_bytes().isascii()  # Windows PowerShell 5.1 misreads other characters
