"""Local MiniLM encoder. Loading or running the model never requires a network call."""
import hashlib
import json
import math
from functools import lru_cache
from pathlib import Path

from django.conf import settings

MODEL = "sentence-transformers/all-MiniLM-L6-v2"
REVISION = "1110a243fdf4706b3f48f1d95db1a4f5529b4d41"
PROFILE = f"{MODEL}@{REVISION}/onnx-mean-normalized-v1"
DIMENSIONS = 384
MAX_TOKENS = 256


class EncoderUnavailable(Exception):
    pass


def sha256_file(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


@lru_cache(maxsize=2)
def _assets(directory):
    root = Path(directory)
    try:
        manifest = json.loads((root / "manifest.json").read_text(encoding="utf-8"))
        if manifest["revision"] != REVISION or manifest["profile"] != PROFILE:
            raise ValueError("unsupported encoder profile")
        for name in ("tokenizer.json", "model.onnx"):
            if sha256_file(root / name) != manifest["sha256"][name]:
                raise ValueError("encoder content digest mismatch")
        from tokenizers import Tokenizer
        tokenizer = Tokenizer.from_file(str(root / "tokenizer.json"))
        tokenizer.no_truncation()
        tokenizer.no_padding()
        return tokenizer, root
    except (ImportError, OSError, KeyError, ValueError) as exc:
        raise EncoderUnavailable("pinned encoder assets or tokenizer unavailable") from exc


@lru_cache(maxsize=2)
def _session(directory):
    _, root = _assets(directory)
    try:
        import onnxruntime as ort
        options = ort.SessionOptions()
        options.intra_op_num_threads = 1
        return ort.InferenceSession(str(root / "model.onnx"), options, providers=["CPUExecutionProvider"])
    except Exception as exc:
        raise EncoderUnavailable("ONNX runtime unavailable") from exc


def validate_length(text):
    tokenizer, _ = _assets(settings.LESSON_ENCODER_DIR)
    if len(tokenizer.encode(text).ids) > MAX_TOKENS:
        raise ValueError("lesson exceeds the 256-wordpiece encoder budget")


def encode(text):
    tokenizer, _ = _assets(settings.LESSON_ENCODER_DIR)
    tokens = tokenizer.encode(text)
    if len(tokens.ids) > MAX_TOKENS:
        raise ValueError("encoder input exceeds its token budget")
    session = _session(settings.LESSON_ENCODER_DIR)
    try:
        import numpy as np
        values = {"input_ids": tokens.ids, "attention_mask": tokens.attention_mask,
                  "token_type_ids": tokens.type_ids}
        inputs = {key.name: np.asarray([values[key.name]], dtype=np.int64) for key in session.get_inputs()}
        hidden = session.run(None, inputs)[0][0]
        pooled = hidden[np.asarray(tokens.attention_mask, dtype=bool)].mean(axis=0)
        length = float(np.linalg.norm(pooled))
        if not math.isfinite(length) or length <= 0 or pooled.shape != (DIMENSIONS,):
            raise ValueError("invalid encoder output")
        return (pooled / length).tolist()
    except Exception as exc:
        raise EncoderUnavailable("embedding inference failed") from exc
