from bench import pileup


def test_phase_stats():
    probes = [(0.5, 0.1), (0.75, 0.2), (1.5, 3.0), (2.0, 4.0), (6.0, 0.1)]
    s = pileup.phase_stats(probes, b_start=1.0, a_end=5.0)
    assert s["before_B"] == {"n": 2, "median_s": 0.15000000000000002, "max_s": 0.2}
    assert s["queued_behind_B"]["median_s"] == 3.5 and s["after_A_ends"]["n"] == 1


def test_render():
    res = {
        "image": "i",
        "hold_s": 5,
        "idle_probe_s": 0.1,
        "phases": {"before_B": {"n": 1, "median_s": 0.1, "max_s": 0.1}},
    }
    assert "| before_B | 1 | 0.100 | 0.100 |" in pileup.render_markdown(res)
