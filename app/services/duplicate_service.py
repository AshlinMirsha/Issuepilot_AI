"""Bounded lexical duplicate ranking; scores are similarity, not probabilities."""
import asyncio
import re
from typing import Any

from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.metrics.pairwise import cosine_similarity

from app.services.github_service import GitHubService


MAX_TEXT = 5_000
MAX_CANDIDATES = 300
DEFAULT_THRESHOLD = 0.35


def _clean(text: Any) -> str:
    # Remove control characters and normalize whitespace. Content remains untrusted evidence.
    value = str(text or "")[:MAX_TEXT]
    value = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", " ", value)
    return " ".join(value.split())


def _rank(title: str, body: str, candidates: list[dict], threshold: float, limit: int) -> list[dict]:
    documents = [f"{title} {title} {title} {body}"]
    for item in candidates:
        candidate_title = _clean(item.get("title"))
        candidate_body = _clean(item.get("body"))
        documents.append(f"{candidate_title} {candidate_title} {candidate_title} {candidate_body}")
    vectorizer = TfidfVectorizer(stop_words="english", max_features=8_000, ngram_range=(1, 2), max_df=1.0)
    try:
        vectors = vectorizer.fit_transform(documents)
    except ValueError:  # Empty vocabulary, for example all stop words.
        return []
    scores = cosine_similarity(vectors[0:1], vectors[1:])[0]
    ranked = []
    for item, score in zip(candidates, scores):
        if score < threshold:
            continue
        ranked.append({
            "number": item["number"],
            "title": _clean(item.get("title"))[:500] or "(untitled)",
            "url": item["html_url"],
            "state": item["state"],
            "similarity": round(float(score), 4),
        })
    return sorted(ranked, key=lambda row: (-row["similarity"], row["number"]))[:limit]


class DuplicateService:
    def __init__(self, github: GitHubService | None = None, threshold: float = DEFAULT_THRESHOLD, max_results: int = 5):
        if not 0.0 <= threshold <= 1.0 or not 1 <= max_results <= 5:
            raise ValueError("Invalid duplicate detection limits")
        self.github = github or GitHubService()
        self.threshold = threshold
        self.max_results = max_results

    async def find_duplicates(self, owner: str, repo: str, issue_number: int, title: str, body: str) -> list[dict]:
        if not isinstance(title, str) or not isinstance(body, str) or len(title) > 500 or len(body) > 20_000:
            raise ValueError("Issue text exceeds duplicate detection limits")
        title = _clean(title)
        body = _clean(body)
        if not title:
            raise ValueError("Issue text exceeds duplicate detection limits")
        issues = await self.github.list_issues(owner, repo, exclude_number=issue_number, max_pages=3, per_page=100)
        candidates = []
        for issue in issues[:MAX_CANDIDATES]:
            if not isinstance(issue, dict):
                continue
            number, url, state = issue.get("number"), issue.get("html_url"), issue.get("state")
            if number == issue_number or not isinstance(number, int) or number <= 0:
                continue
            if state not in {"open", "closed"} or not isinstance(url, str):
                continue
            # Only canonical issue links can leave the service as evidence.
            if not re.fullmatch(r"https://github\.com/[A-Za-z0-9-]{1,39}/[A-Za-z0-9_.-]{1,100}/issues/[1-9][0-9]*", url):
                continue
            candidates.append(issue)
        if not candidates:
            return []
        return await asyncio.to_thread(_rank, title, body, candidates, self.threshold, self.max_results)
