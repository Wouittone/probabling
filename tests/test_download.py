"""Resumable range assembly without any live network requests."""

import hashlib
import runpy
import sys

import pytest


@pytest.mark.parametrize("corrupted", [True, False])
def test_cached_ranges_only_publish_verified_pbf(tmp_path, monkeypatch, corrupted):
    downloader = runpy.run_path("scripts/continent/download.py")
    content = b"cached input"
    digest = hashlib.md5(content, usedforsecurity=False).hexdigest()
    downloader["SOURCES"]["fixture"] = ("fixture", len(content), digest)
    (tmp_path / "0000").write_bytes(content[::-1] if corrupted else content)
    target = tmp_path / "result.osm.pbf"
    monkeypatch.setattr(
        sys,
        "argv",
        ["download.py", "fixture", str(tmp_path), "--assemble", str(target)],
    )
    if corrupted:
        with pytest.raises(RuntimeError, match="checksum mismatch"):
            downloader["main"]()
        assert not target.exists() and not (tmp_path / "verified").exists()
    else:
        downloader["main"]()
        assert target.read_bytes() == content
        assert (tmp_path / "verified").read_text().strip() == digest
        with pytest.raises(SystemExit):
            downloader["main"]()


def test_compact_resumes_after_partial_write(tmp_path, monkeypatch):
    script = runpy.run_path("scripts/continent/download.py")
    content = b"abcdefghijklmn"
    digest = hashlib.md5(content, usedforsecurity=False).hexdigest()
    script["SOURCES"]["fixture"] = ("fixture", len(content), digest)
    target = tmp_path / "continent.pbf"
    target.with_suffix(".assembling").write_bytes(b"abcdefghXX")
    seen = []

    def fixture(source, folder, i):
        seen.append(i)
        assert folder.parent == tmp_path
        chunk = folder / str(i)
        chunk.write_bytes(content[i * 4 : (i + 1) * 4])
        return chunk

    namespace = script["main"].__globals__
    monkeypatch.setitem(namespace, "CHUNK", 4)
    monkeypatch.setitem(namespace, "fetch", fixture)
    monkeypatch.setattr(
        sys,
        "argv",
        [
            "download.py",
            "fixture",
            str(tmp_path),
            "--assemble",
            str(target),
            "--compact",
        ],
    )
    script["main"]()
    assert sorted(seen) == [2, 3]
    assert target.read_bytes() == content
    assert set(tmp_path.iterdir()) == {target, tmp_path / "verified"}


def test_range_window_is_bounded():
    script = runpy.run_path("scripts/continent/download.py")
    from concurrent.futures import ThreadPoolExecutor

    with ThreadPoolExecutor(max_workers=2) as pool:
        out = list(script["ranges"](pool, lambda i: i * 2, range(5, 10), 2))
    assert out == [(i, i * 2) for i in range(5, 10)]


def test_reject_unverified_observation_file(tmp_path, monkeypatch):
    from types import SimpleNamespace

    code = runpy.run_path("scripts/continent/observations.py")
    path = tmp_path / "etopo.tif"

    def pretend(cmd, **kwargs):
        cmd[cmd.index("-o") + 1].write_bytes(b"raster")
        return SimpleNamespace(returncode=0, stdout="200")

    monkeypatch.setattr(code["subprocess"], "run", pretend)
    with pytest.raises(ValueError, match="differs"):
        code["download"](path, "fixture", "unexpected")
    assert not path.exists()
    digest = hashlib.sha256(b"raster").hexdigest()
    code["download"](path, "fixture", digest)
    assert path.read_bytes() == b"raster"
    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="differs"):
        code["download"](path, "fixture", digest)
