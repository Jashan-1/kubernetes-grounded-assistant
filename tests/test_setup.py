"""Installing the ready-made index: only the right file is accepted, and nothing that is there is overwritten."""

import pytest

from kdocs import setup


@pytest.fixture
def made(monkeypatch, tmp_path):
    """A small packed index, and an empty folder to install it in."""
    for name in setup.FILES:
        (tmp_path / name).write_bytes(name.encode() * 100)
    monkeypatch.setattr(setup, "FILES", {n: tmp_path / n for n in setup.FILES})
    monkeypatch.setattr(setup, "RELEASE", tmp_path / "release.json")
    setup.pack(tmp_path / "x.zip")
    new = tmp_path / "new"
    monkeypatch.setattr(setup, "DB", new / "kdocs.db")
    monkeypatch.setattr(setup, "FILES", {n: new / n for n in setup.FILES})
    return setup.json.loads(setup.RELEASE.read_text()), tmp_path / "x.zip", new


def test_install_and_install_again(made):
    release, file, new = made
    assert "SHA-256 is right" in setup.install(release, file)
    assert (new / "kdocs.db").read_bytes() == b"kdocs.db" * 100
    assert "The Kubernetes Authors" in (new / "NOTICE.txt").read_text()
    assert "Attribution 4.0" in (new / "LICENSE-kubernetes-docs.txt").read_text()
    assert len(list(new.iterdir())) == 4 and "already" in setup.install(release, file)


def test_a_changed_file_is_refused(made):
    release, file, new = made
    file.write_bytes(file.read_bytes() + b"x")
    with pytest.raises(SystemExit, match="SHA-256"):
        setup.install(release, file)
    assert not list(new.iterdir())


def test_another_index_is_not_overwritten(made):
    release, file, new = made
    new.mkdir()
    (new / "kdocs.db").write_text("mine")
    with pytest.raises(SystemExit, match="Nothing was changed"):
        setup.install(release, file)
    assert (new / "kdocs.db").read_text() == "mine"


def test_a_failed_download_says_how_to_rebuild(made, monkeypatch):
    def fail(*a):
        raise OSError("HTTP Error 404: Not Found")
    monkeypatch.setattr(setup, "download", fail)
    with pytest.raises(SystemExit, match="kdocs.ingest && uv run python -m kdocs.dense"):
        setup.install(made[0])
