def test_ci_goes_red() -> None:
    assert 1 == 2, "deliberate failure to prove CI blocks bad PRs (reverted)"
