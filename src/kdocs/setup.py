"""Install the ready-made search index and the embedding model.

    uv run python -m kdocs.setup                # download from the GitHub release, check the SHA-256, install
    uv run python -m kdocs.setup --file x.zip   # the same from a file that is already here
    uv run python -m kdocs.setup --pack x.zip   # make that file from data/index, and write data/release.json
"""

import argparse
import hashlib
import json
import os
import shutil
import sys
import tempfile
import urllib.request
import zipfile
from pathlib import Path

from kdocs import dense
from kdocs.ingest import DB, MANIFEST, ROOT, read_blobs

RELEASE = ROOT / "data/release.json"
URL = "https://github.com/Jashan-1/kubernetes-grounded-assistant/releases/download/index-v1/kdocs-index.zip"
FILES = {p.name: p for p in (DB, dense.VECTORS)}
REBUILD = "To build the index yourself instead (about 30 minutes): uv run python -m kdocs.ingest && uv run python -m kdocs.dense"

NOTICE = """This index contains text from the Kubernetes documentation.

Kubernetes documentation (c) The Kubernetes Authors, https://kubernetes.io/docs/
Licensed under Creative Commons Attribution 4.0 International (CC BY 4.0), https://creativecommons.org/licenses/by/4.0/
The full licence text is in LICENSE-kubernetes-docs.txt.

Source: https://github.com/kubernetes/website at these commits:
{commits}
Changes: the source files are stored unchanged. They were also split into pieces, cleaned for search and turned into vectors.
This project is not made or endorsed by The Kubernetes Authors.

The vectors were made with Qwen/Qwen3-Embedding-0.6B. The model itself is not in this file.
"""


def sha256(path):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def pack(path):
    pins = json.loads(MANIFEST.read_text())
    commit = list(pins.values())[-1]["commit"]
    texts = {"NOTICE.txt": NOTICE.format(commits="".join(f"  {v}: {p['commit']}\n" for v, p in pins.items())).encode(),
             "LICENSE-kubernetes-docs.txt": read_blobs({f"{commit}:LICENSE"})[f"{commit}:LICENSE"]}
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        for name, text in texts.items():
            z.writestr(name, text)
        for name, source in FILES.items():
            z.write(source, name)
    RELEASE.write_text(json.dumps({"url": URL, "sha256": sha256(path), "bytes": path.stat().st_size,
                                   "files": {name: sha256(source) for name, source in FILES.items()}}, indent=2) + "\n")


def download(url, path):
    with urllib.request.urlopen(url, timeout=60) as reply, open(path, "wb") as f:
        shutil.copyfileobj(reply, f, 1 << 20)


def install(release, file=None):
    """Put the index in place. Nothing is changed unless the checksum is right."""
    there = {name: path for name, path in FILES.items() if path.exists()}
    if there:
        if there == FILES and all(sha256(p) == release["files"][n] for n, p in there.items()):
            return "the index is already installed"
        sys.exit(f"{DB.parent} already holds another index: {', '.join(there)}. Move those files away first. Nothing was changed.")
    DB.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=DB.parent) as tmp:  # the same disk, so moving the files is instant
        if not file:
            file = Path(tmp) / "download.zip"
            print(f"downloading the index, {release['bytes'] / 1e6:.0f} MB", file=sys.stderr)
            try:
                download(release["url"], file)
            except OSError as e:  # includes a missing release and no internet
                sys.exit(f"The index could not be downloaded: {e}. Nothing was changed.\n{REBUILD}")
        if sha256(file) != release["sha256"]:
            sys.exit(f"The SHA-256 of the index file is wrong, so it was not installed. Expected {release['sha256']}.\n{REBUILD}")
        with zipfile.ZipFile(file) as z:
            for name in z.namelist():
                z.extract(name, tmp)
        for name in ("NOTICE.txt", "LICENSE-kubernetes-docs.txt", *FILES):
            os.replace(Path(tmp) / name, DB.parent / name)
    return "the index is installed, and its SHA-256 is right"


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--file", type=Path)
    p.add_argument("--pack", type=Path)
    a = p.parse_args()
    if a.pack:
        pack(a.pack)
    else:
        print(install(json.loads(RELEASE.read_text()), a.file), file=sys.stderr)
        dense.encoder()  # downloads the embedding model now, so the first question is not slow
        print('ready. Try: ./ask "How do readiness probes work in 1.36?"', file=sys.stderr)
