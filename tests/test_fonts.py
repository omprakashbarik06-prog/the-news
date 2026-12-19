

def test_every_face_comes_from_the_package_not_the_machine():
    """The edition must render the same on a laptop and on a CI runner.

    The body face used to be read from /usr/share/fonts/truetype/liberation. On a
    machine without it - a GitHub runner, a fresh container - the same code set the
    same copy in a different face, measured it differently and laid the page out
    differently. That is how a test passed locally and failed on CI with "body stops
    665pt short": the layout, not just the test, depended on the host.
    """
    from paperd.render.fonts import register_all

    resolved = register_all()
    outside = {role: r.file for role, r in resolved.items()
               if r.file and "/usr/share/fonts" in r.file}
    assert not outside, f"these roles read the host's fonts: {outside}"


def test_the_body_face_is_shipped_with_the_package():
    from pathlib import Path

    from paperd.render.fonts import VENDORED

    # the faces the pages were tuned against, not whichever the host happens to have
    for name in ("NotoSerif-Regular.ttf", "NotoSerif-Bold.ttf", "NotoSerif-Italic.ttf",
                 "NotoSans-Regular.ttf", "NotoSans-Bold.ttf"):
        assert (Path(VENDORED) / name).is_file(), f"{name} is not bundled"


def test_the_licence_travels_with_the_fonts():
    """The SIL OFL requires the notice to ship alongside the files."""
    from pathlib import Path

    from paperd.render.fonts import VENDORED

    assert (Path(VENDORED) / "LICENCE.md").is_file()
