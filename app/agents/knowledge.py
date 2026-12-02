"""Knowledge agent: answers questions from the clinic's own documents (RAG).

    question -> embed -> top-k similar chunks (this clinic only) -> LLM answers ONLY from them -> cite source
Offline it does extractive QA: it scores each sentence of the retrieved chunks against the
question and returns the best one (classic NLP), so answers stay short and grounded.
Other agents (Front Desk) call it as a tool: agent-to-agent collaboration.
"""
import re

from app import config
from app.brain import get_clinic, search_knowledge, trace
from app.nlp import tokenize

NO_ANSWER = "I don't have that information - a team member will get back to you shortly."
STOP = {"what", "how", "much", "is", "a", "the", "do", "you", "your", "are", "can", "i", "for", "of", "to", "does",
        "it", "my", "me", "an", "and", "in", "on", "there", "any", "have", "take"}


class KnowledgeAgent:
    name = "knowledge"

    def answer(self, clinic_id: str, question: str) -> dict:
        chunks = search_knowledge(clinic_id, question)
        trace("rag", agent=self.name, question=question,
              retrieved=[{"source": c["source"], "score": c["score"], "preview": c["text"][:90]} for c in chunks])
        if not chunks:
            return {"answer": NO_ANSWER, "sources": []}
        sources = sorted({c["source"] for c in chunks})
        if not config.MOCK_MODE:
            try:
                return {"answer": self._llm_answer(clinic_id, question, chunks), "sources": sources}
            except Exception as exc:
                trace("fallback", agent=self.name, reason=str(exc)[:120])
        return {"answer": self._extractive_answer(question, chunks), "sources": [chunks[0]["source"]]}

    def _extractive_answer(self, question: str, chunks: list[dict]) -> str:
        """Pick the 1-2 sentences that best overlap the question (TF overlap + chunk rank)."""
        q = {t for t in tokenize(question) if "_" not in t and t not in STOP}
        q |= {t[:-1] for t in q if t.endswith("s")}
        best: list[tuple[float, str]] = []
        ql = question.lower()
        wants_price = bool(re.search(r"how much|price|cost|fee|charge|rate", ql))
        wants_time = bool(re.search(r"timing|open|close|hours|when are you|sunday|saturday", ql))
        for rank, c in enumerate(chunks):
            for raw in re.split(r"\n|(?<=[.!?])\s+(?=[A-Z])", c["text"]):
                if raw.lstrip().startswith("#"):
                    continue                                # section headings are not answers
                line = re.sub(r"^[\-\s]+", "", raw).strip()
                if len(line) < 12:
                    continue
                words = {w for w in tokenize(line) if "_" not in w}
                words |= {w[:-1] for w in words if w.endswith("s")}
                score = len(q & words) + (0.5 if rank == 0 else 0)
                if wants_price and re.search(r"\bRs\b", line):
                    score += 1.5
                if wants_time and re.search(r"\d\s?(AM|PM)|closed", line):
                    score += 1.5
                best.append((score, line))
        best.sort(key=lambda x: -x[0])
        if not best or best[0][0] < 1:
            return re.sub(r"^#+\s*[^\n]*\n", "", chunks[0]["text"]).strip().split("\n")[0]
        top = [best[0][1]] + [l for s, l in best[1:2] if s >= best[0][0] and l != best[0][1]]
        return " ".join(top)

    def _llm_answer(self, clinic_id: str, question: str, chunks: list[dict]) -> str:
        from app.llm import generate_text
        clinic = get_clinic(clinic_id)
        context = "\n\n".join(f"[{i}] ({c['source']})\n{c['text']}" for i, c in enumerate(chunks, 1))
        return generate_text(
            system=(f"You answer patient questions for {clinic['name']} on chat. Use ONLY the context. "
                    f"If the context does not contain the answer, reply exactly: {NO_ANSWER} "
                    "Never diagnose or give medical advice beyond the context. Max 45 words."),
            prompt=f"Context:\n{context}\n\nQuestion: {question}",
            temperature=0.1,
        )


knowledge_agent = KnowledgeAgent()
