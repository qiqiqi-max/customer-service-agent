"""Install the pinned FAQ encoder once, outside the request path."""

import argparse
import shutil
import subprocess
import tempfile
import urllib.request
from http.client import HTTPException
from pathlib import Path

from backend.app.knowledge.embedding import DEFAULT_DIR, FILES, MODEL, REVISION, verify


def download(url: str, staging: Path, checksum: str):
    curl = shutil.which("curl")
    for attempt in range(3):
        try:
            if curl and attempt < 2:
                subprocess.run([curl, "-q", "-fsSL", "--max-time", "180", "--output", str(staging), url],
                               check=True)
            else:
                with urllib.request.urlopen(url, timeout=120) as response, staging.open("wb") as out:
                    shutil.copyfileobj(response, out)
            verify(staging, checksum)
            return
        except (OSError, HTTPException, subprocess.CalledProcessError, ValueError):
            if attempt == 2:
                raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    folder = parser.parse_args().dir
    folder.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        for name, checksum in FILES.items():
            target = folder / Path(name).name
            if target.is_file():
                try:
                    verify(target, checksum)
                    continue
                except ValueError:
                    pass
            url = f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{name}"
            staging = Path(tmp) / target.name
            download(url, staging, checksum)
            staging.replace(target)
    print(f"Verified {MODEL} in {folder}")


if __name__ == "__main__":
    main()
