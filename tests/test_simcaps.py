"""simcaps: the goggles' 100 fps cap is set only while the app runs, and the pilot's value comes back."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eyepiece-pc'))
import simcaps  # noqa: E402
import pytest  # noqa: E402


@pytest.fixture(autouse=True)
def fake_nvidia(monkeypatch):
    """Never touch the real driver in tests: a fake global Max Frame Rate."""
    import nvcap
    state = {'v': nvcap.NOT_SET}
    monkeypatch.setattr(nvcap, 'get_limit', lambda: state['v'])
    monkeypatch.setattr(nvcap, 'set_limit', lambda v: state.update(v=v))
    return state


def _fake(tmp_path, monkeypatch, value):
    ini = tmp_path / 'Uncrashed' / 'Saved' / 'Config' / 'WindowsNoEditor' / 'GameUserSettings.ini'
    ini.parent.mkdir(parents=True)
    ini.write_text('[/Script/Engine.GameUserSettings]\nbUseVSync=False\nFrameRateLimit=%s\nResolutionSizeX=1920\n'
                   % value, encoding='utf-8')
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'Roaming'))
    monkeypatch.setattr(simcaps, 'running', lambda p: False)
    return ini


def test_cap_then_restore(tmp_path, monkeypatch):
    ini = _fake(tmp_path, monkeypatch, '0.000000')
    assert simcaps.apply(log=lambda *_: None) == ['NVIDIA (all games)', 'Uncrashed']
    assert 'FrameRateLimit=100.000000' in ini.read_text()
    simcaps.restore(log=lambda *_: None)
    text = ini.read_text()
    assert 'FrameRateLimit=0.000000' in text and 'ResolutionSizeX=1920' in text
    assert not simcaps._state_file().exists()


def test_already_100_untouched(tmp_path, monkeypatch, fake_nvidia):
    fake_nvidia['v'] = 100
    _fake(tmp_path, monkeypatch, '100.000000')
    assert simcaps.apply(log=lambda *_: None) == []
    assert not simcaps._state_file().exists()


def test_crash_leftover_is_restored_first(tmp_path, monkeypatch):
    ini = _fake(tmp_path, monkeypatch, '240.000000')
    simcaps.apply(log=lambda *_: None)            # app "crashes" here: no restore
    simcaps.apply(log=lambda *_: None)            # next start
    simcaps.restore(log=lambda *_: None)
    assert 'FrameRateLimit=240.000000' in ini.read_text()


def test_all_sims_capped_and_restored(tmp_path, monkeypatch):
    local, roaming = tmp_path / 'Local', tmp_path / 'Roaming'
    tryp = local / 'TrypFPV' / 'Saved' / 'Config' / 'Windows' / 'GameUserSettings.ini'
    zone = roaming / 'Godot' / 'app_userdata' / 'The Zone' / 'settings.cfg'
    lift = tmp_path / 'LocalLow' / 'LuGus Studios' / 'Liftoff' / 'Config' / 'System.xml'
    for p in (tryp, zone, lift):
        p.parent.mkdir(parents=True)
    tryp.write_text('_frameRateLimitInMenu=144.000000\nFrameRateLimit=0.000000\n', encoding='utf-8')
    zone.write_text('[general]\nfps_limit="unlimited"\nPHYSICS_FPS=500\n', encoding='utf-8')
    lift.write_text('<Config>\n\t<LimitFramerate>False</LimitFramerate>\n</Config>\n', encoding='utf-8')
    monkeypatch.setenv('LOCALAPPDATA', str(local))
    monkeypatch.setenv('APPDATA', str(roaming))
    monkeypatch.setattr(simcaps, 'running', lambda p: False)
    assert sorted(simcaps.apply(log=lambda *_: None)) == ['NVIDIA (all games)', 'TRYP FPV', 'The Zone']
    assert 'FrameRateLimit=100.000000' in tryp.read_text() and '_frameRateLimitInMenu=144' in tryp.read_text()
    assert 'fps_limit="100"' in zone.read_text()
    assert '<LimitFramerate>False</LimitFramerate>' in lift.read_text()      # Liftoff: driver only
    simcaps.restore(log=lambda *_: None)
    assert 'FrameRateLimit=0.000000' in tryp.read_text()
    assert 'fps_limit="unlimited"' in zone.read_text()
    assert '<LimitFramerate>False</LimitFramerate>' in lift.read_text()


def test_nvidia_limit_restored(tmp_path, monkeypatch, fake_nvidia):
    monkeypatch.setenv('LOCALAPPDATA', str(tmp_path))
    monkeypatch.setenv('APPDATA', str(tmp_path / 'Roaming'))
    fake_nvidia['v'] = 0                          # pilot's own: limiter off
    simcaps.apply(log=lambda *_: None)
    assert fake_nvidia['v'] == 100
    simcaps.apply(log=lambda *_: None)            # crash + restart: own value first, then 100 again
    simcaps.restore(log=lambda *_: None)
    assert fake_nvidia['v'] == 0
