from pathlib import Path


def test_isolated(isolated: Path) -> None:
    assert isolated.is_absolute()


def test_contributor() -> None:
    from orberad_home import contributor

    assert contributor.owner == "home"
