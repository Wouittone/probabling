"""Optional public-domain context for offline maps. No trip coordinates leave the device."""

import hashlib
import subprocess
from pathlib import Path

SNAPSHOT = "ca96624a56bd078437bca8184e78163e5039ad19"
FILES = {
    "50m_land": "e874b27a51d146452be360cafb3cc50c86001074a67d534113e6534682f9826b",
    "50m_admin_1_states_provinces_lines": "72cca93c850d412628a5da4bc5ebfe21ba4d376eb34611bde6b623ee73f0fdcf",
    "10m_populated_places_simple": "fd3fa867a320cbd5c5b6bb5bc550afeec2939fb2cef688e508007282a55ac42f",
    "50m_admin_0_boundary_lines_land": "2faac4f6b34386f3d21b6e018cf151f241f00e5c936d44dd17d7d9bfb147fa48",
    "50m_lakes": "d350b75978b26fe839b797c2c529b2fb8f47fb3983c03f4964e36d5df9378a52",
}


if __name__ == "__main__":
    folder = Path("data/raw/natural")
    folder.mkdir(exist_ok=True, parents=True)
    for name, digest in FILES.items():
        dest = folder / f"ne_{name}.geojson"
        url = f"https://raw.githubusercontent.com/nvkelso/natural-earth-vector/{SNAPSHOT}/geojson/{dest.name}"
        actual = dest
        if not dest.exists():
            actual = dest.with_suffix(".part")
            subprocess.run(
                ["curl", "-fLsS", "--max-time", "120", url, "-o", actual], check=True
            )
        if hashlib.sha256(actual.read_bytes()).hexdigest() != digest:
            raise ValueError(f"{name} checksum mismatch")
        if actual != dest:
            actual.replace(dest)
        print(dest, digest)
