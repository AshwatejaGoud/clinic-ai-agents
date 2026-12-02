"""NLP layer: intent classification, entity extraction and sentiment analysis.

- Intent: a Multinomial Naive Bayes classifier (unigrams + bigrams, Laplace smoothing),
  implemented with NumPy and trained at startup on labelled example utterances.
- Entities: rule-based extraction of day, time, option number, rating, phone, service.
- Sentiment: lexicon-based score with negation handling (-1 negative ... +1 positive).

With a Gemini key, the LLM does the understanding; this layer still runs first as a fast,
cheap pre-processor (routing, analytics, and the offline fallback).
"""
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import numpy as np

TRAINING_DATA = {
    "greet": ["hi", "hello", "hey there", "good morning", "hi is anyone there", "hello clinic", "hey", "namaste",
              "good evening", "hi there"],
    "question": ["how much is a whitening", "what are your timings", "do you take new patients",
                 "what is the price of botox", "where are you located", "is there parking", "do you accept insurance",
                 "how long does a root canal take", "what should i avoid after botox", "how much does a consultation cost",
                 "are you open on sunday", "do you have emi options", "what services do you offer",
                 "can i get botox while pregnant", "what is your cancellation policy", "how many sessions of laser",
                 "do you do kids dentistry", "what does a cleaning cost", "which doctors are available",
                 "what time do you close", "do you take hdfc ergo"],
    "book": ["i want to book an appointment", "can i book teeth whitening", "book me in", "i need an appointment",
             "can i come in tomorrow", "any slots this week", "i would like to book a cleaning",
             "when is the next available slot", "can i get an appointment on friday", "book a consultation",
             "i want to see a dentist", "schedule a visit", "do you have availability", "i'd like to come in",
             "i have a toothache can i come in", "i've got a toothache is anyone there", "my tooth hurts",
             "toothache can someone see me", "i need to see someone urgently", "can i get a slot today"],
    "reschedule": ["can i move my friday appointment", "i can't make my 2:30 tomorrow", "sorry i cant make it tomorrow",
                   "i need to reschedule", "can we change my appointment", "move my booking to another day",
                   "i'd like to reschedule if there's room this week", "something came up can i come another day",
                   "can i shift my appointment", "push my appointment to next week", "i can't come on thursday"],
    "cancel": ["cancel my appointment", "please cancel my booking", "i want to cancel", "cancel it",
               "i won't be coming please cancel", "cancel my visit", "remove my booking"],
    "waitlist": ["put me on the waitlist", "tell me if an earlier slot opens", "add me to the waiting list",
                 "is there anything earlier", "let me know if something opens up"],
    "human": ["i want to speak to someone", "can i talk to a person", "i want to complain", "this is unacceptable",
              "call me back", "let me talk to the manager", "i need a human", "my gums are bleeding a lot",
              "the pain is getting worse"],
    "thanks": ["thanks", "thank you", "great thanks", "perfect thank you", "ok thanks", "cool", "awesome",
               "see you then", "got it"],
    "affirm": ["yes", "yes please", "sure", "ok", "okay", "that works", "sounds good", "confirm", "book it",
               "the first one", "the second one", "option 1", "option 2", "friday 3:15 please", "thursday works",
               "10:30 please", "i'll take it", "yes i'd like it", "friday 9:00am", "tomorrow 10:00am",
               "thursday 11:30am", "monday 3pm", "saturday 9:30am please", "tomorrow 12:00pm", "friday works"],
}

POSITIVE = set("""good great excellent amazing wonderful loved love lovely friendly gentle clean perfect happy best
helpful kind painless professional quick fast nice smooth awesome fantastic comfortable recommend thank thanks""".split())
NEGATIVE = set("""bad terrible awful rude waited wait late delay delayed dirty painful pain expensive worst poor slow
unprofessional angry disappointed disappointing horrible confusing cancelled ignored unhappy never long""".split())
NEGATIONS = {"not", "no", "never", "didn't", "wasn't", "isn't", "don't", "hardly"}
WEEKDAYS = ["monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"]


def tokenize(text: str) -> list[str]:
    words = re.findall(r"[a-z0-9']+", text.lower())
    return words + [f"{a}_{b}" for a, b in zip(words, words[1:])]


class NaiveBayesIntent:
    def __init__(self, data: dict[str, list[str]], alpha: float = 1.0):
        self.labels = list(data)
        vocab = sorted({t for examples in data.values() for ex in examples for t in tokenize(ex)})
        self.index = {t: i for i, t in enumerate(vocab)}
        counts = np.full((len(self.labels), len(vocab)), alpha)
        priors = np.zeros(len(self.labels))
        for li, label in enumerate(self.labels):
            for ex in data[label]:
                priors[li] += 1
                for t in tokenize(ex):
                    counts[li, self.index[t]] += 1
        self.log_prior = np.log(priors / priors.sum())
        self.log_lik = np.log(counts / counts.sum(axis=1, keepdims=True))

    def predict(self, text: str) -> tuple[str, float, dict]:
        ids = [self.index[t] for t in tokenize(text) if t in self.index]
        if not ids:
            return "question", 0.0, {}
        scores = self.log_prior + self.log_lik[:, ids].sum(axis=1)
        probs = np.exp(scores - scores.max())
        probs /= probs.sum()
        best = int(probs.argmax())
        return self.labels[best], float(probs[best]), {l: round(float(p), 3) for l, p in zip(self.labels, probs)}


_model = NaiveBayesIntent(TRAINING_DATA)


@dataclass
class Analysis:
    intent: str
    confidence: float
    entities: dict = field(default_factory=dict)
    sentiment: float = 0.0
    scores: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {"intent": self.intent, "confidence": round(self.confidence, 2), "entities": self.entities,
                "sentiment": round(self.sentiment, 2)}


def sentiment(text: str) -> float:
    words = re.findall(r"[a-z']+", text.lower())
    score, hits = 0.0, 0
    for i, w in enumerate(words):
        polarity = 1 if w in POSITIVE else -1 if w in NEGATIVE else 0
        if polarity and any(p in NEGATIONS for p in words[max(0, i - 2):i]):
            polarity = -polarity
        if polarity:
            score += polarity
            hits += 1
    return max(-1.0, min(1.0, score / hits)) if hits else 0.0


def extract_entities(text: str, services: list[str] | None = None, today: date | None = None) -> dict:
    t = text.lower()
    today = today or date.today()
    ents: dict = {}
    if "tomorrow" in t:
        ents["day"] = (today + timedelta(days=1)).isoformat()
    elif "today" in t:
        ents["day"] = today.isoformat()
    else:
        for i, d in enumerate(WEEKDAYS):
            if re.search(rf"\b{d[:3]}\w*\b", t):
                ents["day"] = (today + timedelta(days=(i - today.weekday()) % 7 or 7)).isoformat()
                ents["weekday"] = d
                break
    m = re.search(r"\b(\d{1,2})(?:[:.](\d{2}))\s*(am|pm)?\b|\b(\d{1,2})\s*(am|pm)\b", t)
    if m:
        hour = int(m.group(1) or m.group(4))
        minute = int(m.group(2) or 0)
        ampm = m.group(3) or m.group(5)
        if ampm == "pm" and hour < 12:
            hour += 12
        elif not ampm and 1 <= hour <= 7:       # "2:30" at a clinic almost always means afternoon
            hour += 12
        ents["time"] = f"{hour:02d}:{minute:02d}"
    opt = re.fullmatch(r"\s*(?:option\s*)?([1-3])[\s.!]*|.*\b(first|second|third)\b.*", t)
    if opt:
        ents["option"] = int(opt.group(1)) if opt.group(1) else ["first", "second", "third"].index(opt.group(2)) + 1
    rating = re.match(r"^\s*([1-5])(?:\s*(?:/\s*5|stars?|out of 5))?(?:\s*[-,.:!]\s*|\s+|$)", t)
    if rating:
        ents["rating"] = int(rating.group(1))
    phone = re.search(r"(\+?\d[\d\s-]{8,}\d)", text)
    if phone:
        ents["phone"] = re.sub(r"[\s-]", "", phone.group(1))
    for s in services or []:
        words = [w for w in re.findall(r"[a-z]+", s.lower()) if len(w) > 3 and w not in ("consultation", "removal")]
        if s.lower() in t or any(w in t for w in words) or ("check" in s.lower() and re.search(r"clean|check.?up", t)):
            ents["service"] = s
            break
    return ents


def analyze(text: str, services: list[str] | None = None) -> Analysis:
    intent, conf, scores = _model.predict(text)
    if conf < 0.40 and intent not in ("greet", "thanks"):
        intent = "question"
    return Analysis(intent=intent, confidence=conf, entities=extract_entities(text, services),
                    sentiment=sentiment(text), scores=scores)


def match_option(text: str, offered: list[dict], ents: dict | None = None) -> dict | None:
    """Pick which offered slot the patient means: '2', 'the second one', 'Friday 3:15', 'yes'."""
    if not offered:
        return None
    ents = ents if ents is not None else extract_entities(text)
    if "option" in ents and 1 <= ents["option"] <= len(offered):
        return offered[ents["option"] - 1]
    candidates = offered
    if "day" in ents:
        candidates = [o for o in candidates if o["start_time"].startswith(ents["day"])] or candidates
    if "time" in ents:
        timed = [o for o in candidates if o["start_time"][11:16] == ents["time"]]
        if timed:
            return timed[0]
    if ("day" in ents or "time" in ents) and len(candidates) < len(offered):
        return candidates[0]
    if re.search(r"\b(yes|yeah|sure|ok|okay|works|take it|book it|confirm|please do)\b", text.lower()):
        return offered[0]
    return None


def friendly_time(start_time: str) -> str:
    dt = datetime.fromisoformat(start_time)
    day = "today" if dt.date() == date.today() else "tomorrow" if dt.date() == date.today() + timedelta(days=1) \
        else dt.strftime("%A")
    return f"{day} {dt.strftime('%I:%M').lstrip('0')}{dt.strftime('%p').lower()}"
