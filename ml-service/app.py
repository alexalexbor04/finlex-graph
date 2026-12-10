import os
import logging
from threading import Lock
from typing import Literal
from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, field_validator
    
logger = logging.getLogger(__name__)

app = FastAPI(title="FinLex ML", version="0.1.0")
EMBED_MODEL = "intfloat/multilingual-e5-small"
RERANK_MODEL = "BAAI/bge-reranker-v2-m3"
DEVICE = os.getenv("MODEL_DEVICE", "cpu")
_lock = Lock()
_embed = None
_rerank = None

class EmbedRequest(BaseModel):
    kind: Literal["query", "passage"]
    texts: list[str] = Field(min_length=1, max_length=64)

    @field_validator("texts")
    @classmethod
    def validate_texts(cls, texts):
        if any(not t.strip() or len(t) > 16000 for t in texts):
            raise ValueError("Each text must be nonempty and at most 16000 characters")
        return texts

class RerankRequest(BaseModel):
    query: str = Field(min_length=1, max_length=4000)
    passages: list[str] = Field(min_length=1, max_length=32)

    @field_validator("passages")
    @classmethod
    def validate_passages(cls, texts):
        if any(not t.strip() or len(t) > 16000 for t in texts):
            raise ValueError("Each passage must be nonempty and at most 16000 characters")
        return texts

@app.get("/healthz")
def health():
    return {"status": "ok", "embedding_model": EMBED_MODEL,
            "rerank_model": RERANK_MODEL, "models_loaded": {"embedding": _embed is not None, "rerank": _rerank is not None}}

@app.post("/embed")
def embed(req: EmbedRequest):
    global _embed
    with _lock:
        try:
            if _embed is None:
                from sentence_transformers import SentenceTransformer
                _embed = SentenceTransformer(EMBED_MODEL, device=DEVICE)
            inputs = [f"{req.kind}: {text}" for text in req.texts]
            vectors = _embed.encode(inputs, normalize_embeddings=True, convert_to_numpy=True, show_progress_bar=False)
            if vectors.shape[1] != 384:
                raise RuntimeError("Unexpected embedding dimension")
            return {"model": EMBED_MODEL, "dimension": 384, "vectors": vectors.tolist()}
        except Exception as exc:
            logger.exception("Embedding inference failed")
            raise HTTPException(status_code=503, detail="Embedding inference unavailable; inspect ML service logs") from exc

@app.post("/rerank")
def rerank(req: RerankRequest):
    global _rerank
    with _lock:
        try:
            if _rerank is None:
                from sentence_transformers import CrossEncoder
                _rerank = CrossEncoder(RERANK_MODEL, device=DEVICE, max_length=512)
            scores = _rerank.predict([(req.query, p) for p in req.passages], show_progress_bar=False)
            return {"model": RERANK_MODEL, "scores": [float(s) for s in scores]}
        except Exception as exc:
            logger.exception("Reranking failed")
            raise HTTPException(status_code=503, detail="Reranking unavailable; inspect ML service logs") from exc
