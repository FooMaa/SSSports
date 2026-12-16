"""Stage Pillow for both macOS architectures without changing the build environment."""
from importlib.metadata import version
from pathlib import Path
import shutil
import subprocess
import sys

import charset_normalizer


def prepare(work):
    # ReportLab imports Pillow. Its macOS wheels are distributed per architecture.
    for arch in ("arm64", "x86_64"):
        subprocess.run([sys.executable, "-m", "pip", "install", "--no-deps", "--only-binary=:all:",
                        "--platform", f"macosx_11_0_{arch}", "--target", str(work / arch),
                        "pillow==" + version("pillow")], check=True)
    stage = work / "universal"
    shutil.copytree(work / "arm64" / "PIL", stage / "PIL")
    for item in (stage / "PIL").rglob("*"):
        if item.suffix in (".so", ".dylib"):
            relative = item.relative_to(stage)
            subprocess.run(["lipo", "-create", work / "arm64" / relative,
                            work / "x86_64" / relative, "-output", item], check=True)
    # Use the portable implementation instead of optional single-arch accelerators.
    shutil.copytree(Path(charset_normalizer.__file__).parent, stage / "charset_normalizer",
                    ignore=shutil.ignore_patterns("*.so", "__pycache__"))


if __name__ == "__main__":
    prepare(Path(sys.argv[1]))
