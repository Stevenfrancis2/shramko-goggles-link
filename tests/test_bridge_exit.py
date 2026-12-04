"""The goggles get their own screen back (DJI UI, Real View) when the PC app is gone: the bridge
is started with an idle exit, and the app stops it on exit."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'orchestrator'))
import deploy_goggles3 as deploy  # noqa: E402


def test_bridge_started_with_idle_exit():
    cmd = deploy.bridge_command()
    assert ' -X %d ' % deploy.IDLE_EXIT in cmd and 10 <= deploy.IDLE_EXIT <= 60
    assert ' -X ' in deploy.bridge_command('-M', 'zero')


def test_stop_bridge_asks_politely_and_never_raises():
    sent = []

    class FakeAdb:
        def shell(self, c):
            sent.append(c)
            raise OSError('goggles gone')

    deploy.stop_bridge(FakeAdb())
    assert sent and 'pkill eyepiece_bridge' in sent[0] and '-9' not in sent[0]


def test_bridge_source_has_idle_exit():
    src = (Path(__file__).resolve().parent.parent / 'goggles-mods/bridge/eyepiece_bridge.c').read_text()
    assert 'opt_idle_exit' in src and 'b1X:' in src
