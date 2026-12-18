"""Offline BGE embeddings for Chinese FAQ questions."""

import hashlib
from collections import OrderedDict
from functools import lru_cache
from pathlib import Path
from threading import Lock

import numpy as np

from backend.app.knowledge.hybrid import normalize

MODEL = "Xenova/bge-small-zh-v1.5"
REVISION = "75c43b069aac4d136ba6bc1122f995fedcfd2781"
FILES = {
    "onnx/model.onnx": "69a0b846f4f116b5e6aabf9546ea6754d02264f3211a13a1bd69b31b8040749a",
    "tokenizer.json": "48cea5d44424912a6fd1ea647bf4fe50b55ab8b1e5879c3275f80e339e8fae26",
}
DEFAULT_DIR = Path(__file__).resolve().parents[3] / "output" / "bge-small-zh-v1.5"
MAX_DOCUMENTS = 2048


def verify(path: Path, expected: str):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    if digest.hexdigest() != expected:
        raise ValueError(f"Invalid checksum for {path.name}")


class Encoder:
    def __init__(self, folder: Path):
        import onnxruntime as ort
        from tokenizers import Tokenizer

        for name, checksum in FILES.items():
            verify(folder / Path(name).name, checksum)
        self.tokenizer = Tokenizer.from_file(str(folder / "tokenizer.json"))
        self.tokenizer.enable_truncation(max_length=128)
        self.tokenizer.enable_padding()
        options = ort.SessionOptions()
        options.intra_op_num_threads = 2
        self.session = ort.InferenceSession(str(folder / "model.onnx"), options,
                                            providers=["CPUExecutionProvider"])
        self.cache = OrderedDict()
        self.lock = Lock()

    def encode(self, texts):
        # This tokenizer maps uppercase SKU tokens like X1 and X2 to the same [UNK].
        batch = self.tokenizer.encode_batch([normalize(text) for text in texts])
        inputs = {key: np.asarray([getattr(item, attr) for item in batch], dtype=np.int64)
                  for key, attr in (("input_ids", "ids"), ("attention_mask", "attention_mask"),
                                    ("token_type_ids", "type_ids"))}
        cls = self.session.run(["last_hidden_state"], inputs)[0][:, 0, :]
        norms = np.linalg.norm(cls, axis=1, keepdims=True)
        if not np.isfinite(norms).all() or (norms == 0).any():
            raise ValueError("Invalid embedding")
        return cls / norms

    def documents(self, rows):
        # Only question vectors are cached. SQL determines eligibility on every call.
        keys = [row["question"][:1024] for row in rows]
        with self.lock:
            vectors = {key: self.cache[key] for key in keys if key in self.cache}
            missing = list(dict.fromkeys(key for key in keys if key not in vectors))
            for start in range(0, len(missing), 32):
                batch = missing[start:start + 32]
                vectors.update(zip(batch, self.encode(batch), strict=True))
            for key in keys:
                self.cache[key] = vectors[key]
                self.cache.move_to_end(key)
            while len(self.cache) > MAX_DOCUMENTS:
                self.cache.popitem(last=False)
        return np.stack([vectors[key] for key in keys])

    def scores(self, query, rows):
        if not rows:
            return {}
        matrix = self.documents(rows)
        vector = self.encode([query[:1024]])[0]
        return {doc["id"]: float(score) for doc, score in zip(rows, matrix @ vector, strict=True)}


_load_lock = Lock()


@lru_cache(maxsize=1)
def _load(folder: Path):
    return Encoder(folder)


def load(folder: Path):
    # Concurrent first requests should initialize only one ONNX session.
    with _load_lock:
        return _load(folder)
