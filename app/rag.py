"""RAG (Retrieval-Augmented Generation) pipeline.

    documents -> chunks -> embeddings -> vector store
    question  -> embedding -> cosine similarity -> top-k chunks -> LLM answers from them

The vector store is a small NumPy implementation so every step is visible.
In production: pgvector (Postgres/Supabase), Vertex AI Vector Search, Chroma, etc.
"""
import hashlib
import re
from dataclasses import dataclass, field

import numpy as np

from app import config


# ---------- 1. Chunking ----------

def chunk_text(text: str, size: int = config.CHUNK_SIZE, overlap: int = config.CHUNK_OVERLAP) -> list[str]:
    """Split a markdown document by section, then into overlapping windows.

    Section-aware chunking keeps related lines together (e.g. all pricing in one chunk).
    Overlap means a sentence cut at a boundary still appears whole in the next chunk.
    """
    sections = re.split(r"\n(?=## )", text)
    chunks: list[str] = []
    for section in sections:
        section = section.strip()
        if not section:
            continue
        if len(section) <= size:
            chunks.append(section)
            continue
        start = 0
        while start < len(section):
            chunks.append(section[start:start + size])
            start += size - overlap
    return chunks


# ---------- 2. Embeddings ----------

STOPWORDS = set("""the and are you your what how for with can our does this that from have has will
about any when which who why was were there their them they its into than then also not but all per
please tell want need get book me my like would could should""".split())


class Embedder:
    """Turns text into vectors. Gemini embeddings when an API key is set, else a local hashing model."""

    DIM_MOCK = 512

    def __init__(self) -> None:
        self.client = None
        if not config.MOCK_MODE:
            from google import genai
            self.client = genai.Client(api_key=config.GEMINI_API_KEY)

    def embed(self, texts: list[str], is_query: bool = False) -> np.ndarray:
        if self.client is None:
            vectors = np.array([self._mock_embed(t) for t in texts])
        else:
            from google.genai import types
            # Gemini embeds questions and documents slightly differently for better retrieval.
            task = "RETRIEVAL_QUERY" if is_query else "RETRIEVAL_DOCUMENT"
            vectors = []
            for i in range(0, len(texts), 100):  # API batch limit
                result = self.client.models.embed_content(
                    model=config.EMBED_MODEL,
                    contents=texts[i:i + 100],
                    config=types.EmbedContentConfig(task_type=task),
                )
                vectors.extend(e.values for e in result.embeddings)
            vectors = np.array(vectors, dtype=np.float32)
        # Normalise so cosine similarity becomes a simple dot product.
        norms = np.linalg.norm(vectors, axis=1, keepdims=True)
        return vectors / np.clip(norms, 1e-9, None)

    def _mock_embed(self, text: str) -> np.ndarray:
        """Bag-of-words 'hashing trick': each word adds 1 to a hashed position (keyword-level similarity)."""
        vec = np.zeros(self.DIM_MOCK, dtype=np.float32)
        for word in re.findall(r"[a-z0-9]+", text.lower()):
            if len(word) < 3 or word in STOPWORDS:
                continue
            word = word[:-1] if word.endswith("s") and len(word) > 4 else word  # tiny stemming
            idx = int(hashlib.md5(word.encode()).hexdigest(), 16) % self.DIM_MOCK
            vec[idx] += 1.0
        return vec


# ---------- 3. Vector store ----------

@dataclass
class Chunk:
    text: str
    clinic_id: str
    source: str


@dataclass
class VectorStore:
    chunks: list[Chunk] = field(default_factory=list)
    matrix: np.ndarray | None = None

    def add(self, chunks: list[Chunk], vectors: np.ndarray) -> None:
        self.chunks.extend(chunks)
        self.matrix = vectors if self.matrix is None else np.vstack([self.matrix, vectors])

    def search(self, query_vec: np.ndarray, clinic_id: str, k: int = config.TOP_K) -> list[tuple[Chunk, float]]:
        """Cosine similarity + metadata filter (each clinic only sees its own documents)."""
        if self.matrix is None:
            return []
        scores = self.matrix @ query_vec
        mask = np.array([c.clinic_id == clinic_id for c in self.chunks])
        scores = np.where(mask, scores, -1.0)
        best = np.argsort(scores)[::-1][:k]
        return [(self.chunks[i], float(scores[i])) for i in best if scores[i] > 0]


# ---------- 4. Ingest + retrieve ----------

class KnowledgeBase:
    def __init__(self) -> None:
        self.embedder = Embedder()
        self.store = VectorStore()

    def ingest_folder(self) -> int:
        """Each file in data/knowledge/<clinic_id>.md belongs to that clinic."""
        self.store = VectorStore()
        total = 0
        for path in sorted(config.KNOWLEDGE_DIR.glob("*.md")):
            clinic_id = path.stem
            texts = chunk_text(path.read_text())
            chunks = [Chunk(text=t, clinic_id=clinic_id, source=path.name) for t in texts]
            self.store.add(chunks, self.embedder.embed(texts))
            total += len(chunks)
        return total

    def retrieve(self, question: str, clinic_id: str, k: int = config.TOP_K) -> list[dict]:
        query_vec = self.embedder.embed([question], is_query=True)[0]
        return [
            {"text": c.text, "source": c.source, "score": round(score, 3)}
            for c, score in self.store.search(query_vec, clinic_id, k)
        ]


knowledge_base = KnowledgeBase()
