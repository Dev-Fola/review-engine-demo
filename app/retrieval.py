"""Retrieve a business's own past review responses to ground new AI drafts.

Input is the Archive_Log sheet shape from the Review Request Engine:
    Job_ID, Star_Rating, AI_Response_Draft, Final_Post_Status, Shred_Date

Only responses the owner approved or posted are used, because those are the
ones that represent the business's real voice. Drafts still waiting for
review (Pending_HITL) or rejected are skipped.

Similarity is TF-IDF with cosine similarity, implemented here in plain Python
so it runs anywhere for free and can be ported line for line to Apps Script.
This is keyword-level matching: "leak" matches "leak", but not "drip".
"""
from __future__ import annotations

import csv
import json
import math
import re
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

USABLE_STATUSES = {"approved", "posted"}
FOOTER_RE = re.compile(r"\s*Drafted with AI assistance\..*$", re.IGNORECASE | re.DOTALL)
TOKEN_RE = re.compile(r"[a-z0-9']+")
STOPWORDS = set("""
a about above after again against all am an and any are as at be because been before being below
between both but by can could did do does doing down during each few for from further had has have
having he her here hers herself him himself his how i if in into is it its itself just let me more
most my myself no nor not now of off on once only or other our ours ourselves out over own same she
should so some such than that that's the their theirs them themselves then there these they this
those through to too under until up very was we were what when where which while who whom why will
with would you your yours yourself yourselves us it's we're you're i'm we've
""".split())


@dataclass
class PastResponse:
    job_id: str
    star_rating: int
    text: str


@dataclass
class Retrieved:
    job_id: str
    star_rating: int
    score: float
    text: str


def clean_response(text: str) -> str:
    """Remove the compliance footer so boilerplate doesn't drive similarity."""
    return FOOTER_RE.sub("", text or "").strip()


def tokenize(text: str) -> list[str]:
    return [t for t in TOKEN_RE.findall((text or "").lower()) if len(t) > 1 and t not in STOPWORDS]


def star_band(stars: int) -> str:
    return "negative" if stars <= 2 else ("neutral" if stars == 3 else "positive")


def load_archive_log(path: str | Path, allowed_job_ids: set[str] | None = None) -> list[PastResponse]:
    """Read an Archive_Log CSV export. allowed_job_ids limits it to one client's jobs."""
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            status = (row.get("Final_Post_Status") or "").strip().lower()
            if status not in USABLE_STATUSES:
                continue
            job_id = row["Job_ID"].strip()
            if allowed_job_ids is not None and job_id not in allowed_job_ids:
                continue
            text = clean_response(row["AI_Response_Draft"])
            if text:
                out.append(PastResponse(job_id, int(row["Star_Rating"]), text))
    return out


class TfidfIndex:
    """TF-IDF vectors over past responses. tf = 1 + ln(count); idf = ln((1+N)/(1+df)) + 1; L2-normalized."""

    def __init__(self, docs: list[PastResponse]):
        self.docs = docs
        tokenized = [tokenize(d.text) for d in docs]
        n = len(docs)
        df = Counter(t for toks in tokenized for t in set(toks))
        self.idf = {t: math.log((1 + n) / (1 + c)) + 1 for t, c in df.items()}
        self.vectors = [self._vector(toks) for toks in tokenized]

    def _vector(self, tokens: list[str]) -> dict[str, float]:
        counts = Counter(t for t in tokens if t in self.idf)
        vec = {t: (1 + math.log(c)) * self.idf[t] for t, c in counts.items()}
        norm = math.sqrt(sum(v * v for v in vec.values()))
        return {t: v / norm for t, v in vec.items()} if norm else {}

    def query(self, review_text: str, star_rating: int, k: int = 3, service: str = "") -> list[Retrieved]:
        """Top-k most similar past responses, preferring the same star band.

        A 2-star complaint should be answered in the voice the business uses
        for complaints, not the voice it uses for 5-star thank-yous, so
        same-band responses are ranked first and other bands only fill gaps.
        The job's service type is added to the query, since it is known for
        every job even when the review itself is short.
        A score of 0 means no shared keywords: the example was picked only for
        its star band.
        """
        q = self._vector(tokenize(f"{service} {review_text}"))
        band = star_band(star_rating)
        scored = []
        for doc, vec in zip(self.docs, self.vectors):
            score = sum(w * vec.get(t, 0.0) for t, w in q.items())
            same_band = star_band(doc.star_rating) == band
            scored.append((not same_band, -score, doc.job_id, doc, score))
        scored.sort(key=lambda x: (x[0], x[1], x[2]))
        return [Retrieved(d.job_id, d.star_rating, round(s, 4), d.text) for *_, d, s in scored[:k]]


def log_retrieval(log_path: str | Path, job_id: str, star_rating: int, retrieved: list[Retrieved],
                  mode: str = "with_retrieval") -> dict:
    """Append one JSON line recording exactly which past responses grounded a draft."""
    entry = {
        "logged_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "job_id": job_id,
        "star_rating": star_rating,
        "mode": mode,
        "retrieved": [{"job_id": r.job_id, "star_rating": r.star_rating, "score": r.score} for r in retrieved],
    }
    Path(log_path).parent.mkdir(parents=True, exist_ok=True)
    with open(log_path, "a", encoding="utf-8") as f:
        f.write(json.dumps(entry) + "\n")
    return entry


def format_for_sheet(retrieved: list[Retrieved]) -> str:
    """Compact form for the Archive_Log 'Retrieved_Job_IDs' column, e.g. 'JOB-7:0.41|JOB-2:0.30'."""
    return "|".join(f"{r.job_id}:{r.score:.2f}" for r in retrieved)
