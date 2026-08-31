"""
Thin wrapper around sentence-transformers.

The import of `sentence_transformers` itself is deliberately deferred to
inside get_model() rather than done at module load time. Two reasons:

1. Startup latency: the FastAPI app can come up and answer /health instantly
   instead of waiting on torch + the model to load, which matters for
   container orchestration health checks.
2. It keeps this module (and anything that imports it, like main.py)
   testable without torch installed, e.g. in a lightweight CI job that only
   checks routing/schema logic and mocks embed().

In the shipped Docker image, the model is already baked in at build time
(see ml-service/Dockerfile), so in practice this only costs a few hundred
milliseconds on the very first request.
"""
import os
from threading import Lock
from typing import List

_model = None
_model_lock = Lock()


def get_model():
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:  # double-checked locking
                from sentence_transformers import SentenceTransformer

                model_name = os.getenv("EMBEDDING_MODEL_NAME", "all-MiniLM-L6-v2")
                _model = SentenceTransformer(model_name)
    return _model


def embed(texts: List[str]) -> List[List[float]]:
    """Embed a batch of texts in a single forward pass.

    Always call this with the *whole* batch you have on hand rather than
    looping and calling it once per text — sentence-transformers batches
    internally and is dramatically more throughput-efficient that way. This
    is what makes the /process endpoint's single-vs-batch handling
    (see main.py) more than just a schema convenience.
    """
    model = get_model()
    return model.encode(texts, convert_to_numpy=True, show_progress_bar=False).tolist()
