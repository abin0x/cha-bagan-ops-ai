"""Fetch and verify the two MiniLM assets from an immutable upstream Git revision."""
import argparse
import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import Request, urlopen

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
PROFILE = f"{MODEL}@{REVISION}/onnx-mean-normalized-v1"


def get(url):
    return urlopen(Request(url, headers={"User-Agent": "cha-bagan-lesson-setup/1"}), timeout=120)


def install(root):
    root.mkdir(parents=True, exist_ok=True)
    manifest = {"revision": REVISION, "profile": PROFILE, "sha256": {}}
    with TemporaryDirectory(dir=root) as tmp:
        stage = Path(tmp)
        for parent, remote, name in (("", "tokenizer.json", "tokenizer.json"), ("/onnx", "onnx/model.onnx", "model.onnx")):
            with get(f"https://huggingface.co/api/models/{MODEL}/tree/{REVISION}{parent}") as response:
                record = next(item for item in json.load(response) if item["path"] == remote)
            size = record["size"]
            if type(size) is not int or not 0 < size < 150_000_000:
                raise ValueError("unexpected asset size")
            sha256 = hashlib.sha256()
            git_blob = hashlib.sha1(f"blob {size}\0".encode())
            path = stage / name
            with get(f"https://huggingface.co/{MODEL}/resolve/{REVISION}/{remote}") as response, path.open("wb") as out:
                while chunk := response.read(1024 * 1024):
                    out.write(chunk)
                    if out.tell() > size:
                        raise ValueError("asset exceeds declared size")
                    sha256.update(chunk)
                    git_blob.update(chunk)
            actual = sha256.hexdigest()
            valid = (actual == record["lfs"]["oid"]) if "lfs" in record else (git_blob.hexdigest() == record["oid"])
            if not valid or path.stat().st_size != size:
                raise ValueError(f"{name} does not match the pinned repository")
            manifest["sha256"][name] = actual
        (stage / "manifest.json").write_text(json.dumps(manifest, sort_keys=True), encoding="utf-8")
        for name in ("tokenizer.json", "model.onnx", "manifest.json"):
            (stage / name).replace(root / name)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    install(parser.parse_args().directory)
