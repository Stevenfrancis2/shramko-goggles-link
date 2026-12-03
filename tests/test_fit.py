"""Any monitor fits the goggles' 1920x1080 picture: aspect kept, centred, even sizes."""
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'eyepiece-pc'))
from ddacap import fit_rect  # noqa: E402


def test_16_9_fills():
    assert fit_rect(3840, 2160, 1920, 1080) == (0, 0, 1920, 1080)
    assert fit_rect(2560, 1440, 1920, 1080) == (0, 0, 1920, 1080)


def test_ultrawide_bars_top_bottom():
    l, t, r, b = fit_rect(3440, 1440, 1920, 1080)
    assert (l, r) == (0, 1920) and t > 0 and b - t == 1920 * 1440 // 3440 // 2 * 2 and t + b <= 1080 + 1


def test_16_10_bars_left_right():
    l, t, r, b = fit_rect(1920, 1200, 1920, 1080)
    assert (t, b) == (0, 1080) and l > 0 and r - l == 1728
