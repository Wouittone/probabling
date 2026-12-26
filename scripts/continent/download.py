"""Resumable, bounded PBF range reader for the two dated Geofabrik extracts."""

import argparse
import hashlib
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from functools import partial
from pathlib import Path

SOURCES = {
    "north": ("north-america", 19611634287, "b90751df8ffacf653ef1b066cac576a3"),
    "central": ("central-america", 798347793, "791d3bc82acadc88efd7c98fd67771a4"),
}
CHUNK = 16 * 1024**2


def fetch(source, folder, idx):
    name, size, _ = SOURCES[source]
    path = folder / f"{idx:04d}"
    lo = idx * CHUNK
    hi = min(lo + CHUNK, size) - 1
    if path.exists() and path.stat().st_size == hi - lo + 1:
        return path
    url = f"https://download.geofabrik.de/{name}/{name}-261225.osm.pbf"
    for attempt in range(8):
        if shutil.disk_usage(folder).free < hi - lo + 1:
            raise OSError(
                "Insufficient scratch space. Resume after freeing disk space."
            )
        temp = path.with_suffix(".part")
        headers = path.with_suffix(".headers")
        p = subprocess.run(
            [
                "curl",
                "--silent",
                "--show-error",
                "--location",
                "--max-time",
                "360",
                "--connect-timeout",
                "30",
                "--range",
                f"{lo}-{hi}",
                "--max-filesize",
                str(CHUNK),
                "-D",
                str(headers),
                "-o",
                str(temp),
                "-w",
                "%{http_code}",
                url,
            ],
            check=False,
            stdout=subprocess.PIPE,
            text=True,
        )
        if p.stdout == "403":
            raise RuntimeError(temp.read_text(errors="replace"))
        if (
            p.returncode == 0
            and p.stdout == "206"
            and temp.stat().st_size == hi - lo + 1
            and f"content-range: bytes {lo}-{hi}/{size}" in headers.read_text().lower()
        ):
            temp.replace(path)
            headers.unlink()
            return path
        print("Retry", idx, p.stdout, p.returncode, flush=True)
        time.sleep(2**attempt)
    raise RuntimeError(f"Unable to download {path}")


def ranges(pool, function, indices, workers):
    # Bound outstanding jobs even if a single slow range stalls assembly.
    jobs = {}
    for i in indices[:workers]:
        jobs[i] = pool.submit(function, i)
    for i in indices:
        result = jobs.pop(i).result()
        if i + workers < indices.stop:
            jobs[i + workers] = pool.submit(function, i + workers)
        yield i, result


def resume(stream, digest, size):
    """Reuse complete blocks. Any partial final write is fetched again."""
    stream.seek(0, 2)
    if stream.tell() > size:
        raise ValueError(f"Oversized partial download at {stream.name}")
    count = stream.tell() // CHUNK
    stream.seek(0)
    for _ in range(count):
        digest.update(stream.read(CHUNK))
    stream.truncate()
    return count


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("source", choices=SOURCES)
    parser.add_argument("folder", type=Path)
    parser.add_argument("--workers", type=int, choices=[1, 2], default=2)
    parser.add_argument(
        "--assemble", type=Path, help="join verified ranges into an OSM PBF file"
    )
    parser.add_argument(
        "--compact",
        action="store_true",
        help="resume in the assembled file and keep only a few temporary ranges",
    )
    a = parser.parse_args()
    if a.compact and not a.assemble:
        parser.error("--compact requires --assemble")
    a.folder.mkdir(parents=True, exist_ok=True)
    name, size, expected = SOURCES[a.source]
    digest = hashlib.md5(usedforsecurity=False)
    t0 = time.monotonic()
    parts = range((size + CHUNK - 1) // CHUNK)
    spool = nullcontext(a.folder)
    output = nullcontext()
    if a.assemble:
        if a.assemble.exists():
            parser.error(f"{a.assemble} already exists")
        a.assemble.parent.mkdir(parents=True, exist_ok=True)
        tmp = a.assemble.with_suffix(".assembling")
        if a.compact:
            spool = tempfile.TemporaryDirectory(dir=a.folder)
        output = tmp.open("r+b" if a.compact and tmp.exists() else "w+b")
    # Hash and assemble in the same pass. Only publish the final filename
    # after Geofabrik's checksum has matched and the output has closed.
    with (
        output as stream,
        spool as scratch,
        ThreadPoolExecutor(max_workers=a.workers) as pool,
    ):
        if a.compact:
            parts = parts[resume(stream, digest, size) :]
        fetch_range = partial(fetch, a.source, Path(scratch))
        for i, path in ranges(pool, fetch_range, parts, a.workers):
            block = path.read_bytes()
            digest.update(block)
            if stream is not None:
                stream.write(block)
                if a.compact:
                    path.unlink()
            print(
                name,
                i,
                round(time.monotonic() - t0, 1),
                round(min(size, (i + 1) * CHUNK) / size * 100, 2),
                flush=True,
            )
    if digest.hexdigest() != expected:
        hint = f". Discard {tmp} before restarting" if a.compact else ""
        raise RuntimeError(f"Source checksum mismatch {digest.hexdigest()}{hint}")
    if a.assemble:
        tmp.replace(a.assemble)
    (a.folder / "verified").write_text(expected + "\n")
    print("verified", name, expected)


if __name__ == "__main__":
    main()
