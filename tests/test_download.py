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
