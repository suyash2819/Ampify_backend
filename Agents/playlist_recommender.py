"""Song recommender: deterministic scoring first, small LLM re-rank second.

Flow:
  1. Build a listening profile from recent plays (code, no tokens).
  2. Score and filter candidates, then cut to a short, diverse shortlist (code).
  3. Ask the LLM to choose `limit` songs from ~8 options using a compact prompt.
  4. Validate the answer; fill any gap from the deterministic ranking.

Context shape (from recommendations_repo.get_recommendation_context):
  context["candidates"]     -> [{track_id, title, artist, mood}, ...]
  context["history"]        -> newest first: [{track_id, title, artist, mood,
                                end_reason, ms_played, track_duration_ms}, ...]
  context["skipped_tracks"] -> [{track_id}, ...]
"""
import json
import logging
import os
import random
from functools import lru_cache
from pathlib import Path

from dotenv import load_dotenv
from langchain_groq import ChatGroq
from pydantic import BaseModel, Field

from repositories.recommendations_repo import recommendations_repo

logger = logging.getLogger(__name__)
load_dotenv(Path(__file__).resolve().parents[1] / ".env")

SKILL_PATH = Path(__file__).with_name("recommender_skill.md")
SHORTLIST_SIZE = 8       # options sent to the LLM
EXPLORE_SLOTS = 2        # of those, songs from moods the user hasn't tried yet
MAX_PER_ARTIST = 2
RECENT_WINDOW = 15       # plays that count as "recently played"
DECAY = 0.85             # older plays matter less


# ---------------------------------------------------------------------------
# Output models
# ---------------------------------------------------------------------------
class QueuePick(BaseModel):
    track_ids: list[str] = Field(description="Track IDs from the candidate songs")
    reason: str = Field(description="One short sentence explaining the choice")


class LLMPick(BaseModel):
    picks: list[str] = Field(description="Refs (like c1, c4) from options")
    reason: str = Field(description="One short sentence explaining the choice")


# ---------------------------------------------------------------------------
# Skill file (rules live in markdown, not in code)
# ---------------------------------------------------------------------------
@lru_cache(maxsize=1)
def load_skill() -> str:
    text = SKILL_PATH.read_text(encoding="utf-8")
    if text.startswith("---"):               # drop the frontmatter
        text = text.split("---", 2)[2]
    return text.strip()


# ---------------------------------------------------------------------------
# Step 1: listening profile
# ---------------------------------------------------------------------------
def _completion(ev: dict) -> float:
    dur = ev.get("track_duration_ms") or 0
    return min((ev.get("ms_played") or 0) / dur, 1.0) if dur else 0.0


def _signal(ev: dict) -> float:
    reason = ev.get("end_reason")
    if reason == "finished":
        return 1.0
    if reason == "skipped":
        # an early skip is a strong "no"; skipping near the end is mild
        return -1.0 if _completion(ev) < 0.3 else -0.4
    return 0.0                               # closed / error are neutral


def build_mood_affinity(plays: list[dict]) -> dict[str, float]:
    affinity: dict[str, float] = {}
    for rank, ev in enumerate(plays):        # plays are newest first
        mood = (ev.get("mood") or "").lower()
        if mood:
            affinity[mood] = affinity.get(mood, 0.0) + (DECAY ** rank) * _signal(ev)
    return affinity


# ---------------------------------------------------------------------------
# Step 2: score, filter, shortlist
# ---------------------------------------------------------------------------
def rank_candidates(candidates, plays, skipped_ids, affinity) -> list[dict]:
    recent_ids = {p.get("track_id") for p in plays[:RECENT_WINDOW]}
    scored = []
    for c in candidates:
        tid = c["track_id"]
        if tid in skipped_ids or c.get("previously_skipped"):
            continue
        score = affinity.get((c.get("mood") or "").lower(), 0.0)
        if tid in recent_ids:
            score -= 1.5                     # avoid immediate repeats
        score += random.random() * 0.01      # tiny tie-break so results vary
        scored.append((score, c))
    scored.sort(key=lambda x: x[0], reverse=True)
    return [c for _, c in scored]


def build_shortlist(ranked: list[dict], affinity: dict[str, float]) -> list[dict]:
    main_size = SHORTLIST_SIZE - EXPLORE_SLOTS
    out, per_artist = [], {}
    for c in ranked:
        artist = c.get("artist")
        if artist and per_artist.get(artist, 0) >= MAX_PER_ARTIST:
            continue
        out.append(c)
        per_artist[artist] = per_artist.get(artist, 0) + 1
        if len(out) >= main_size:
            break

    chosen = {c["track_id"] for c in out}
    explore = [
        c for c in ranked
        if c["track_id"] not in chosen
        and (c.get("mood") or "").lower() not in affinity
    ][:EXPLORE_SLOTS]
    return out + explore


# ---------------------------------------------------------------------------
# Step 3: compact LLM call
# ---------------------------------------------------------------------------
def _recent_line(ev: dict) -> str:
    flag = {"finished": "F", "skipped": "S"}.get(ev.get("end_reason"), "-")
    title = ev.get("title") or "?"
    artist = ev.get("artist")
    name = f"{title} - {artist}" if artist else title
    return f"{name} ({ev.get('mood') or '?'},{flag})"


def ask_llm(affinity, plays, shortlist, limit) -> tuple[list[str], str]:
    refs = {f"c{i + 1}": c for i, c in enumerate(shortlist)}
    payload = {
        "likes": [m for m, s in sorted(affinity.items(), key=lambda x: -x[1]) if s > 0][:3],
        "avoid": [m for m, s in sorted(affinity.items(), key=lambda x: x[1]) if s < 0][:3],
        "recent": [_recent_line(p) for p in plays[:5]],
        "options": [
            [ref, c.get("title", ""), c.get("artist", ""), c.get("mood", "")]
            for ref, c in refs.items()
        ],
        "n": limit,
    }

    model = ChatGroq(
        model=os.getenv("GROQ_MODEL", "openai/gpt-oss-120b"),
        api_key=os.environ["GROQ_KEY"],
        temperature=0.3,
        max_retries=2,
        reasoning_effort="low",   # fewer hidden reasoning tokens; check your langchain-groq version
    )
    result = model.with_structured_output(LLMPick).invoke([
        ("system", load_skill()),
        ("human", json.dumps(payload, separators=(",", ":"), ensure_ascii=True)),
    ])
    if not isinstance(result, LLMPick):
        result = LLMPick.model_validate(result)

    ids = [refs[r]["track_id"] for r in result.picks if r in refs]
    return ids, result.reason


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------
def pick_next(user_id: str, limit: int = 3) -> QueuePick:
    context = recommendations_repo.get_recommendation_context(
        user_id, candidate_limit=max(limit * 10, 30)
    )
    candidates = context["candidates"]
    if not candidates:
        return QueuePick(track_ids=[], reason="No songs with mood data are available.")

    plays = context.get("history", [])
    skipped_ids = {t["track_id"] for t in context.get("skipped_tracks", [])}

    affinity = build_mood_affinity(plays)
    ranked = rank_candidates(candidates, plays, skipped_ids, affinity)
    if not ranked:
        return QueuePick(track_ids=[], reason="No eligible songs right now.")
    shortlist = build_shortlist(ranked, affinity)

    # deterministic answer, used to fill gaps or if the LLM fails
    fallback_ids = [c["track_id"] for c in shortlist]

    llm_ids: list[str] = []
    reason = "Picked from what you've been finishing lately."
    try:
        llm_ids, llm_reason = ask_llm(affinity, plays, shortlist, limit)
        reason = llm_reason or reason
        print(reason)
    except Exception:
        logger.exception("LLM re-rank failed; using deterministic ranking")

    final = list(dict.fromkeys(llm_ids + fallback_ids))[:limit]
    logger.info("Recommended %s (llm_ids=%s)", final, llm_ids)
    return QueuePick(track_ids=final, reason=reason)