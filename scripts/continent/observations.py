"""Fetch the public, non-trip inputs for continental evaluation."""

import hashlib
import os
import subprocess
import tempfile
from pathlib import Path
from urllib.parse import urlencode

RAW = Path("data/raw")
VALIDATION = RAW / "validation"
PEMS = "4ab75ab69af354d6a0ab86aefa082d389b187127"
OCM = "8e3bedca48ca94807d96b2f5e7ee02cffe63ae54"
COUNTRIES = [
    "MX",
    "BZ",
    "GT",
    "HN",
    "NI",
    "PA",
    "CR",
    "SV",
    "CU",
    "JM",
    "DO",
    "HT",
    "BB",
    "BS",
    "GL",
    "KY",
    "TC",
    "AG",
    "AI",
    "AW",
    "BL",
    "BM",
    "BQ",
    "CW",
    "DM",
    "GD",
    "GP",
    "KN",
    "LC",
    "MF",
    "MQ",
    "MS",
    "SX",
    "TT",
    "VC",
    "VG",
    "PM",
]
FILES = {
    "2024.xlsx": (
        "https://www.epa.gov/system/files/documents/2025-05/24-testcar-2025-05.xlsx",
        "e3a5378fa5e6820861d705e36fd2f2046234be8d050026bcfde29f0b8e63a6f9",
    ),
    "nrc.csv": (
        "https://open.canada.ca/data/dataset/98f1a129-f628-4ce4-b24d-6f16bf24dd64/resource/026e45b4-eb63-451f-b34f-d9308ea3a3d9/download/my2012-2027-battery-electric-vehicles.csv",
        "f7d0843267250b7c119d115560252b8a8744de8b5ddad6e6e08aee947861f92f",
    ),
    "pems.zip": (
        f"https://raw.githubusercontent.com/VeritasYin/STGCN_IJCAI-18/{PEMS}/dataset/PeMSD7_Full.zip",
        "79e03f4b3054ceb19b6c6488b78b2bc8884e4bfaabd9d7266ad5933332fb1580",
    ),
    "pems_info.csv": (
        f"https://raw.githubusercontent.com/VeritasYin/STGCN_IJCAI-18/{PEMS}/dataset/PeMSD7_L_Station_Info_1026.csv",
        "1f3bd071a0a3e2d090b072f03b7863c6409f535423e0717967117bd29943a9d6",
    ),
}


def download(path, url, digest=None, *, timeout=900):
    """Check both fresh and cached files. Never publish a partial snapshot."""
    source = path
    if not path.exists():
        source = path.with_suffix(path.suffix + ".part")
        result = subprocess.run(
            [
                "curl",
                "--fail-with-body",
                "-LsS",
                "--compressed",
                "--max-time",
                str(timeout),
                "--connect-timeout",
                "30",
                "-o",
                source,
                "-w",
                "%{http_code}",
                url,
            ],
            check=False,
            capture_output=True,
            text=True,
        )
        if result.returncode:
            if result.stdout == "403" and source.exists():
                raise RuntimeError(source.read_text(errors="replace"))
            raise RuntimeError(
                f"Unable to fetch {path} (HTTP {result.stdout}): {result.stderr}"
            )
    with source.open("rb") as stream:
        actual = hashlib.file_digest(stream, "sha256").hexdigest()
    if digest and digest != actual:
        raise ValueError(f"{path} differs from calibration snapshot ({actual})")
    if path != source:
        source.replace(path)
    print(path, actual)


def open_charge_map():
    target = RAW / "ocm"
    if target.exists():
        return
    with tempfile.TemporaryDirectory(dir=RAW) as tmp:

        def git(*args):
            subprocess.run(["git", "-C", tmp, *args], check=True)

        git("init", "-q")
        git(
            "remote", "add", "origin", "https://github.com/openchargemap/ocm-export.git"
        )
        git("fetch", "--depth=1", "--filter=blob:none", "origin", OCM)
        git("sparse-checkout", "set", *(f"data/{c}" for c in COUNTRIES))
        git("checkout", "-q", "--detach", "FETCH_HEAD")
        (Path(tmp) / "data").rename(target)


def afdc(*, level2=False):
    RAW.mkdir(exist_ok=True, parents=True)
    params = urlencode(
        {
            "api_key": os.getenv("NLR_API_KEY", "DEMO_KEY"),
            "country": "all",
            "access": "public",
            "status": "E",
            "fuel_type": "ELEC",
            "ev_charging_level": "2" if level2 else "dc_fast",
            "limit": "all",
        }
    )
    download(
        RAW / ("afdc-l2.json" if level2 else "afdc.json"),
        "https://developer.nlr.gov/api/alt-fuel-stations/v1.json?" + params,
    )


if __name__ == "__main__":
    VALIDATION.mkdir(exist_ok=True, parents=True)
    for filename, (url, digest) in FILES.items():
        download(VALIDATION / filename, url, digest)
    afdc()
    open_charge_map()
