"""Reproduce the accepted dev1 wheel twice, then test the installed distribution."""
import argparse
from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


PACKAGE_DIR = Path(__file__).resolve().parents[1]
PIN = json.loads((PACKAGE_DIR / "operator-manifest.example.json").read_text())["package"]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    env = {**os.environ, "SOURCE_DATE_EPOCH": "1798340000", "PYTHONHASHSEED": "0",
           "PYTHONDONTWRITEBYTECODE": "1", "PIP_NO_INDEX": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1"}
    with tempfile.TemporaryDirectory(prefix="onesell-merchant-") as directory:
        work = Path(directory)
        variants = []
        for iteration in ("first", "second"):
            root = work / iteration
            source = root / "merchant"
            source.mkdir(parents=True, mode=0o700)
            shutil.copyfile(PACKAGE_DIR / "pyproject.toml", source / "pyproject.toml")
            shutil.copytree(PACKAGE_DIR / "src", source / "src",
                            ignore=shutil.ignore_patterns("__pycache__", "*.egg-info", "build"))
            for path in source.rglob("*"):
                if path.is_file():
                    path.chmod(0o600)
            wheels = root / "wheels"
            subprocess.run([sys.executable, "-B", "-m", "pip", "wheel", "--no-build-isolation", "--no-index",
                            "--no-deps", "--no-cache-dir", "--wheel-dir", wheels, source], env=env, check=True)
            variants.append((wheels / PIN["filename"]).read_bytes())
        reference, rebuilt = variants
        if reference != rebuilt or sha256(reference).hexdigest() != PIN["sha256"]:
            raise ValueError("Rebuilt wheel does not match the installed 0.1.0.dev1 pin")
        site = work / "site"
        subprocess.run([sys.executable, "-B", "-m", "pip", "install", "--no-deps", "--no-index", "--no-compile",
                        "--target", site, work / "second" / "wheels" / PIN["filename"]], env=env, check=True)
        env["PYTHONPATH"] = str(site)
        subprocess.run([sys.executable, "-B", "-m", "pip", "check"], env=env, check=True)
        subprocess.run([sys.executable, "-B", "-m", "pytest", "-q", "--import-mode=importlib", "-p", "no:cacheprovider",
                        "--basetemp", work / "pytest", PACKAGE_DIR / "tests"], env=env, check=True)
    wheel = output / PIN["filename"]
    if wheel.exists():
        if wheel.read_bytes() != reference:
            raise ValueError("Refusing to overwrite an existing wheel with different bytes")
    else:
        wheel.write_bytes(reference)
        wheel.chmod(0o400)
    print(PIN["sha256"], wheel.name)


if __name__ == "__main__":
    os.umask(0o077)
    main()
