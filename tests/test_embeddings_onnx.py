"""The app's ONNX MiniLM gives the same vectors as the stored (sentence-transformers) place embeddings."""
import os
import sys
from pathlib import Path

os.environ["AZ_OFFLINE"] = "1"
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import numpy as np  # noqa: E402
import pytest  # noqa: E402

pytest.importorskip("onnxruntime")

from azmulti.catalog import get_catalog  # noqa: E402
from azmulti.embeddings import OnnxMiniLMEmbedder, get_embedder  # noqa: E402


def test_onnx_matches_the_stored_place_vectors():
    cat = get_catalog()
    if cat.vecs.shape[1] != 384:
        pytest.skip("catalog built with the TF-IDF fallback")
    idx = np.linspace(0, len(cat.df) - 1, 40).astype(int)
    v = OnnxMiniLMEmbedder().encode(cat.df["doc"].iloc[idx].tolist())
    cos = (v * cat.vecs[idx]).sum(1)
    assert cos.min() > 0.999, cos.min()


def test_app_uses_onnx_not_torch():
    assert isinstance(get_embedder("minilm"), OnnxMiniLMEmbedder)
