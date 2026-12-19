"""Wallpaper experiment assignment and persistence payload."""
import json
from pathlib import Path
import runpy

import pytest

module = runpy.run_path(str(Path(__file__).parents[1]/"scripts/wallpaper"))


def test_assignment_records_conditional_probability():
    for coin, desired, probability in [(.6, .7, .8), (.9, -.7, .2)]:
        target, raw = module["assign"](lambda **kw: {"p_plus": .8}, .1, .2, lambda x: x, 20, .7, coin)
        row = json.loads(raw)
        assert target == desired == row["targets"][row["chosen"]]
        assert row["probability"] == pytest.approx(probability)
        assert row["candidates"] == pytest.approx([-.04, .24])
    with pytest.raises(ValueError):
        module["assign"](lambda **kw: {"p_plus": 1.}, 0, 1, lambda x: x, 20, .7, .1)


def test_policy_outage_preserves_randomization(capsys):
    t, raw = module["next_target"](object(), module["SETTINGS"], "blue", "3h", 90, {}, 1.)
    assert -1 <= t <= 1
    assert json.loads(raw)["probability"] == .5
    assert "unavailable" in capsys.readouterr().err
