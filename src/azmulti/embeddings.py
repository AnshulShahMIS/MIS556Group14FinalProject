"""Method 1 - dense vector embeddings.

all-MiniLM-L6-v2 (Sentence-Transformers, CPU) turns every place's text and every traveler
request into a 384-d unit vector; cosine similarity = dot product. A TF-IDF + SVD fallback
(AZ_EMBEDDER=tfidf) keeps everything runnable offline and serves as an evaluation baseline.
"""
from __future__ import annotations

import json
import pickle

import numpy as np

from .config import EMBED_MODEL, EMBEDDER, EMBEDDER_INFO_PATH, EMBEDDINGS_PATH, PROCESSED_DIR


class MiniLMEmbedder:
    name = "minilm"

    def __init__(self):
        from sentence_transformers import SentenceTransformer
        self.model = SentenceTransformer(EMBED_MODEL, device="cpu")

    def fit(self, docs: list[str]) -> np.ndarray:
        return self.encode(docs, batch_size=128, show_progress_bar=True)

    def encode(self, texts: list[str], **kw) -> np.ndarray:
        v = self.model.encode(texts, normalize_embeddings=True, convert_to_numpy=True, **kw)
        return v.astype(np.float32)


class OnnxMiniLMEmbedder:
    """The same all-MiniLM-L6-v2 model, run with ONNX Runtime instead of PyTorch, for the running app.

    PyTorch + sentence-transformers take ~550 MB of RAM, which pushed the app over Streamlit Community Cloud's memory
    limit; ONNX Runtime needs ~60 MB. It reads the official ONNX export from the model's Hugging Face repo and does the
    same steps as sentence-transformers (WordPiece tokens, max 256, mean pooling, unit length), so its vectors match the
    stored place embeddings (cosine > 0.999, see tests/test_embeddings_onnx.py). The catalog is still built with
    sentence-transformers (python -m azmulti.build)."""
    name = "minilm"
    max_len = 256

    def __init__(self):
        import onnxruntime as ort
        from huggingface_hub import hf_hub_download
        from tokenizers import Tokenizer
        self.tok = Tokenizer.from_file(hf_hub_download(EMBED_MODEL, "tokenizer.json"))
        self.tok.enable_truncation(self.max_len)
        self.tok.enable_padding(pad_id=0, pad_token="[PAD]")
        so = ort.SessionOptions()
        so.intra_op_num_threads, so.inter_op_num_threads = 1, 1  # small queries; keeps memory and threads low
        so.enable_cpu_mem_arena = False
        self.sess = ort.InferenceSession(hf_hub_download(EMBED_MODEL, "onnx/model.onnx"), so, providers=["CPUExecutionProvider"])
        self.inputs = {i.name for i in self.sess.get_inputs()}

    def fit(self, docs: list[str]) -> np.ndarray:
        return self.encode(docs)

    def encode(self, texts: list[str], batch_size: int = 32, **_) -> np.ndarray:
        out = []
        for i in range(0, len(texts), batch_size):
            enc = self.tok.encode_batch(list(texts[i:i + batch_size]))
            ids = np.array([e.ids for e in enc], dtype=np.int64)
            mask = np.array([e.attention_mask for e in enc], dtype=np.int64)
            feed = {"input_ids": ids, "attention_mask": mask, "token_type_ids": np.zeros_like(ids)}
            hidden = self.sess.run(None, {k: v for k, v in feed.items() if k in self.inputs})[0]
            m = mask[..., None].astype(np.float32)
            v = (hidden * m).sum(1) / np.clip(m.sum(1), 1e-9, None)  # mean pooling over real tokens
            out.append(v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-12))
        return np.vstack(out).astype(np.float32) if out else np.zeros((0, 384), np.float32)


class TfidfEmbedder:
    name = "tfidf"
    path = PROCESSED_DIR / "tfidf.pkl"

    def __init__(self):
        self.vec = self.svd = None
        if self.path.exists():
            self.vec, self.svd = pickle.loads(self.path.read_bytes())

    def fit(self, docs: list[str]) -> np.ndarray:
        from sklearn.decomposition import TruncatedSVD
        from sklearn.feature_extraction.text import TfidfVectorizer
        self.vec = TfidfVectorizer(ngram_range=(1, 2), min_df=2, sublinear_tf=True, stop_words="english")
        x = self.vec.fit_transform(docs)
        self.svd = TruncatedSVD(256, random_state=0).fit(x)
        self.path.write_bytes(pickle.dumps((self.vec, self.svd)))
        return self._norm(self.svd.transform(x))

    def encode(self, texts: list[str], **_) -> np.ndarray:
        return self._norm(self.svd.transform(self.vec.transform(texts)))

    @staticmethod
    def _norm(v: np.ndarray) -> np.ndarray:
        v = v / (np.linalg.norm(v, axis=1, keepdims=True) + 1e-9)
        return v.astype(np.float32)


def get_embedder(name: str | None = None):
    name = name or (json.loads(EMBEDDER_INFO_PATH.read_text())["name"] if EMBEDDER_INFO_PATH.exists() else EMBEDDER)
    if name != "minilm":
        return TfidfEmbedder()
    try:  # the app: ONNX Runtime (~60 MB) rather than PyTorch (~550 MB)
        return OnnxMiniLMEmbedder()
    except ImportError:  # onnxruntime not installed: the PyTorch version
        return MiniLMEmbedder()


def build_embeddings(docs: list[str], name: str = EMBEDDER) -> np.ndarray:
    emb = MiniLMEmbedder() if name == "minilm" else TfidfEmbedder()
    vecs = emb.fit(docs)
    np.save(EMBEDDINGS_PATH, vecs)
    EMBEDDER_INFO_PATH.write_text(json.dumps({"name": emb.name, "dim": int(vecs.shape[1]), "n": len(docs)}))
    return vecs
