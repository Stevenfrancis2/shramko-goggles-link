"""simcaps: the goggles' 100 fps cap is set only while the app runs, and the pilot's value comes back."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eyepiece-pc'))
import simcaps  # noqa: E402


def _fake(tmp_path, monkeypatch, value):
    ini = tmp_path / 'Uncrashed' / 'Saved' / 'Config' / 'WindowsNoEditor' / 'GameUserSettings.ini'
    ini.parent.mkdir(parents=True)
    ini.write_text('[/Script/Engine.GameUserSettings]\nbUseVSync=False\nFrameRateLimit=%s\nResolutionSizeX=1920\n'
                   % value, encoding='utf-8')
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setattr(simcaps, 'running', lambda p: False)
    return ini


def test_cap_then_restore(tmp_path, monkeypatch):
    ini = _fake(tmp_path, monkeypatch, '0.000000')
    assert simcaps.apply(log=lambda *_: None) == ['Uncrashed']
    assert 'FrameRateLimit=100.000000' in ini.read_text()
    simcaps.restore(log=lambda *_: None)
    text = ini.read_text()
    assert 'FrameRateLimit=0.000000' in text and 'ResolutionSizeX=1920' in text
    assert not simcaps._state_file().exists()


def test_already_100_untouched(tmp_path, monkeypatch):
    _fake(tmp_path, monkeypatch, '100.000000')
    assert simcaps.apply(log=lambda *_: None) == []
    assert not simcaps._state_file().exists()


def test_crash_leftover_is_restored_first(tmp_path, monkeypatch):
    ini = _fake(tmp_path, monkeypatch, '240.000000')
    simcaps.apply(log=lambda *_: None)            # app "crashes" here: no restore
    simcaps.apply(log=lambda *_: None)            # next start
    simcaps.restore(log=lambda *_: None)
    assert 'FrameRateLimit=240.000000' in ini.read_text()
