"""Build-time model pre-downloader and SDK verification script.

Downloads ONNX CPU weights for embeddings, cross-encoder reranking, and
faster-whisper (small int8 + Silero VAD) into local container cache directories,
and verifies the installed google-genai SDK Interactions API surface.
"""

from __future__ import annotations

import importlib.metadata
import inspect
import os
from pathlib import Path


def verify_google_genai_sdk() -> None:
    """Verify google-genai >= 3.8.0 and Interactions API async streaming signature."""
    import google.genai as genai
    from google.genai._gaos.types.interactions.createmodelinteraction import (
        CreateModelInteraction,
    )

    version_str = importlib.metadata.version("google-genai")
    parts = tuple(int(p) for p in version_str.split(".")[:2])
    if parts < (3, 8):
        raise RuntimeError(f"google-genai >= 3.8.0 required, found {version_str}")

    client = genai.Client(api_key="build-time-signature-check")
    create_fn = client.aio.interactions.create
    if not inspect.iscoroutinefunction(create_fn):
        raise RuntimeError("client.aio.interactions.create must be an async coroutine function")

    model_fields = set(CreateModelInteraction.model_fields.keys())
    required_fields = {"model", "input", "stream", "system_instruction", "generation_config"}
    missing = required_fields - model_fields
    if missing:
        raise RuntimeError(
            f"CreateModelInteraction missing expected fields {sorted(missing)}; "
            f"available={sorted(model_fields)}"
        )
    print(
        f"[preload] Verified google-genai=={version_str} AsyncInteractions.create "
        f"(async=True, fields={sorted(required_fields)})"
    )


def preload_fastembed_models() -> None:
    """Download and smoke-test FastEmbed ONNX CPU models."""
    from fastembed import TextEmbedding
    from fastembed.common.model_description import ModelSource, PoolingType
    from fastembed.rerank.cross_encoder import TextCrossEncoder

    cache_dir = os.environ.get("FASTEMBED_CACHE_PATH", "/app/.cache/fastembed")
    Path(cache_dir).mkdir(parents=True, exist_ok=True)

    embed_model_name = "intfloat/multilingual-e5-small"
    supported_embed = {m["model"].lower() for m in TextEmbedding.list_supported_models()}
    if embed_model_name.lower() not in supported_embed:
        TextEmbedding.add_custom_model(
            model=embed_model_name,
            pooling=PoolingType.MEAN,
            normalization=True,
            sources=ModelSource(hf=embed_model_name),
            dim=384,
            model_file="onnx/model.onnx",
        )

    embedder = TextEmbedding(model_name=embed_model_name, cache_dir=cache_dir)
    vecs = list(embedder.embed(["passage: warmup multilingual verification"]))
    if len(vecs) != 1 or len(vecs[0]) != 384:
        raise RuntimeError(f"Unexpected embedding dimension: {len(vecs[0]) if vecs else None}")
    print(f"[preload] Cached {embed_model_name} (dim={len(vecs[0])}) in {cache_dir}")

    rerank_model_name = "jinaai/jina-reranker-v2-base-multilingual"
    reranker = TextCrossEncoder(model_name=rerank_model_name, cache_dir=cache_dir)
    scores = list(reranker.rerank_pairs([("warmup query", "warmup passage")]))
    if len(scores) != 1:
        raise RuntimeError(f"Unexpected reranker output length: {len(scores)}")
    print(f"[preload] Cached {rerank_model_name} (sample_score={scores[0]:.4f}) in {cache_dir}")


def preload_faster_whisper_assets() -> None:
    """Pre-download faster-whisper small (int8) + Silero VAD ONNX files to disk only."""
    from faster_whisper.utils import download_model
    from faster_whisper.vad import get_vad_model

    hf_home = os.environ.get("HF_HOME", "/app/.cache/huggingface")
    Path(hf_home).mkdir(parents=True, exist_ok=True)

    model_path = download_model("small", cache_dir=hf_home)
    vad = get_vad_model()
    if vad is None:
        raise RuntimeError("Failed to initialize Silero VAD ONNX model")
    print(f"[preload] Cached faster-whisper small at {model_path} and Silero VAD ONNX")


def preload_tiktoken_encoding() -> None:
    """Cache tiktoken cl100k_base BPE file on disk for offline chunking."""
    import tiktoken

    tiktoken_dir = os.environ.get("TIKTOKEN_CACHE_DIR", "/app/.cache/tiktoken")
    Path(tiktoken_dir).mkdir(parents=True, exist_ok=True)
    enc = tiktoken.get_encoding("cl100k_base")
    tokens = enc.encode("Pramana multilingual tokenization warmup")
    print(f"[preload] Cached tiktoken cl100k_base (sample_tokens={len(tokens)}) in {tiktoken_dir}")


if __name__ == "__main__":
    verify_google_genai_sdk()
    preload_tiktoken_encoding()
    preload_fastembed_models()
    preload_faster_whisper_assets()
