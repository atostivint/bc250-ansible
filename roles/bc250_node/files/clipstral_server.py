"""Minimal OpenAI-compatible /v1/embeddings server for Clipstral GGUF on CPU."""

from __future__ import annotations

import argparse
import base64
import io
import sys
import threading
from pathlib import Path
from typing import Any

import torch
import uvicorn
from fastapi import FastAPI, HTTPException
from PIL import Image
from pydantic import BaseModel
from transformers import AutoImageProcessor, AutoTokenizer

# FastAPI runs sync endpoints in a thread pool, so two concurrent requests would
# otherwise enter PyTorch CPU inference at the same time: torch would spawn its
# own intra-op threads on top of that (oversubscription) and blow past
# --threads. Serialize the inference section behind a single module-wide lock.
_INFERENCE_LOCK = threading.Lock()


class EmbedRequest(BaseModel):
    model: str = "Mistral-Multimodal-Embed-1B-Q8_0"
    input: str | list[Any]


def _decode_data_url(url: str) -> Image.Image:
    if not url.startswith("data:image/"):
        raise ValueError("Only data:image/* URLs are supported")
    _, _, b64 = url.partition(",")
    return Image.open(io.BytesIO(base64.b64decode(b64))).convert("RGB")


def create_app(model_dir: Path, gguf_name: str, threads: int) -> FastAPI:
    torch.set_num_threads(threads)
    sys.path.insert(0, str(model_dir))
    from load_clipstral import load_clipstral  # type: ignore

    model = load_clipstral(model_dir / gguf_name)
    tokenizer = AutoTokenizer.from_pretrained(
        str(model_dir), trust_remote_code=True, local_files_only=True
    )
    image_processor = AutoImageProcessor.from_pretrained(
        str(model_dir), trust_remote_code=True, local_files_only=True
    )

    app = FastAPI(title="clipstral-embeddings")

    @app.get("/health")
    def health() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/v1/embeddings")
    def embeddings(req: EmbedRequest) -> dict[str, Any]:
        raw_items = [req.input] if isinstance(req.input, str) else list(req.input)
        if not raw_items:
            raise HTTPException(status_code=400, detail="input must not be empty")

        text_indices: list[int] = []
        texts: list[str] = []
        image_indices: list[int] = []
        images: list[Image.Image] = []

        for idx, item in enumerate(raw_items):
            if isinstance(item, str):
                if item.startswith("data:image/"):
                    image_indices.append(idx)
                    images.append(_decode_data_url(item))
                else:
                    text_indices.append(idx)
                    texts.append(item)
            elif isinstance(item, dict):
                kind = item.get("type")
                if kind == "text" and isinstance(item.get("text"), str):
                    text_indices.append(idx)
                    texts.append(item["text"])
                elif kind == "image_url" and isinstance(item.get("image_url"), dict):
                    image_indices.append(idx)
                    images.append(_decode_data_url(item["image_url"].get("url", "")))
                else:
                    raise HTTPException(status_code=400, detail=f"Unsupported input item at index {idx}")
            else:
                raise HTTPException(status_code=400, detail=f"Unsupported input type at index {idx}")

        vectors: list[list[float] | None] = [None] * len(raw_items)
        prompt_tokens = 0

        with _INFERENCE_LOCK, torch.inference_mode():
            if texts:
                toks = tokenizer(
                    texts,
                    padding=True,
                    truncation=True,
                    return_tensors="pt",
                )
                prompt_tokens += int(toks["attention_mask"].sum().item())
                feats = model.get_text_features(toks.input_ids, toks.attention_mask)
                feats = feats / feats.norm(dim=-1, keepdim=True)
                for pos, vec in zip(text_indices, feats.tolist()):
                    vectors[pos] = vec
            if images:
                proc = image_processor(images)
                pixels = proc["pixel_values"]
                feats = model.get_image_features(pixels)
                feats = feats / feats.norm(dim=-1, keepdim=True)
                for pos, vec in zip(image_indices, feats.tolist()):
                    vectors[pos] = vec

        return {
            "object": "list",
            "data": [
                {"object": "embedding", "index": i, "embedding": vec}
                for i, vec in enumerate(vectors)
            ],
            "model": req.model,
            "usage": {"prompt_tokens": prompt_tokens, "total_tokens": prompt_tokens},
        }

    return app


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=18085)
    parser.add_argument("--model-dir", type=Path, required=True)
    parser.add_argument("--gguf", required=True)
    parser.add_argument("--threads", type=int, default=6)
    args = parser.parse_args()
    app = create_app(args.model_dir, args.gguf, args.threads)
    uvicorn.run(app, host=args.host, port=args.port, log_level="warning")


if __name__ == "__main__":
    main()
