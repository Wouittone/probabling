"""Build the optional Linux graph compiler and Python query extension."""

import argparse
import os
import subprocess
import sysconfig
import tempfile
from pathlib import Path

import pybind11

OUT = Path("artifacts/native")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--target", choices=["all", "compiler", "engine"], default="all"
    )
    args = parser.parse_args()
    OUT.mkdir(exist_ok=True, parents=True)
    flags = [
        os.environ.get("CXX", "g++"),
        "-std=c++20",
        "-O3",
        "-DNDEBUG",
        "-Wall",
        "-Wextra",
        "-pthread",
    ]
    if args.target != "engine":
        subprocess.run(
            [*flags, "native/compile.cpp", "-lz", "-o", OUT / "compile"], check=True
        )
    if args.target != "compiler":
        name = "_evroads" + sysconfig.get_config_var("EXT_SUFFIX")
        # Do not truncate a library already mapped by an active planner.
        with tempfile.TemporaryDirectory(dir=OUT) as directory:
            library = Path(directory) / name
            subprocess.run(
                [
                    *flags,
                    "-fPIC",
                    "-shared",
                    "-fvisibility=hidden",
                    "-fno-strict-aliasing",
                    "-I" + pybind11.get_include(),
                    "-I" + sysconfig.get_paths()["include"],
                    "native/engine.cpp",
                    "-o",
                    library,
                ],
                check=True,
            )
            library.replace(OUT / name)


if __name__ == "__main__":
    main()
