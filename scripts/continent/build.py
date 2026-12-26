"""Build the optional Linux graph compiler and Python query extension."""

import argparse
import os
import subprocess
import sysconfig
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
        suffix = sysconfig.get_config_var("EXT_SUFFIX")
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
                OUT / ("_evroads" + suffix),
            ],
            check=True,
        )


if __name__ == "__main__":
    main()
