"""Tools for the chat agent.

HOW TO ADD A NEW CAPABILITY
  1. Write a factory `make_my_tool(ctx: ToolContext)` that defines and returns a @tool.
  2. Append it to TOOL_FACTORIES at the bottom of this file.
  That's it: agent.py builds the tool list from the registry. Add one line to
  chat_skill.md saying when to use the new tool.

Design notes
  * The model never sees real song UUIDs, URLs or image links. Tools return short
    refs (s1, s2, ...) plus title/artist/mood. ToolContext keeps the full song
    details so the API can send playable cards to the UI. This saves tokens and
    makes invented IDs impossible: an unknown ref simply doesn't resolve.
  * user_id lives in ToolContext (set by the server), never in a tool argument.
  * Tools are read-only. Anything that changes data should go through the UI
    with a confirmation step.
"""
import logging
from typing import Callable, Literal

from langchain.tools import tool

from connection.cockroachDB import get_connection

logger = logging.getLogger(__name__)

Mood = Literal[
    "happy", "upbeat", "energetic", "romantic", "chill", "calm",
    "nostalgic", "sad", "melancholic", "dark", "angry", "focus",
]


class ToolContext:
    """Per-request state shared by all tools."""

    def __init__(self, user_id: str):
        self.user_id = user_id
        self.songs: dict[str, dict] = {}        # ref -> full song details
        self._ref_by_id: dict[str, str] = {}    # real id -> ref

    def register(self, song: dict) -> str:
        ref = self._ref_by_id.get(song["id"])
        if ref is None:
            ref = f"s{len(self.songs) + 1}"
            self._ref_by_id[song["id"]] = ref
            self.songs[ref] = song
        return ref

    def resolve(self, refs: list[str]) -> list[dict]:
        """Real songs for valid refs, in order, without duplicates."""
        out, seen = [], set()
        for r in refs:
            if r in self.songs and r not in seen:
                seen.add(r)
                out.append({**self.songs[r], "ref": r})
        return out


# ---------------------------------------------------------------------------
# Tool factories
# ---------------------------------------------------------------------------
def make_search_songs(ctx: ToolContext):
    @tool
    def search_songs(
        moods: list[Mood] | None = None,
        exclude_moods: list[Mood] | None = None,
        artist: str | None = None,
        exclude_skipped: bool = True,
        limit: int = 20,
    ) -> dict:
        """Search the catalog. Filter by moods to include, moods to exclude, and/or an
        artist name (partial match). Songs the user recently skipped are left out by
        default. Returns {songs: [{ref, title, artist, mood}], note}. Results are a random
        sample, so call again with different filters for more variety."""
        conds = ["s.mood IS NOT NULL"]
        params: list = []
        if moods:
            conds.append("LOWER(s.mood) = ANY(%s)")
            params.append([m.lower() for m in moods])
        if exclude_moods:
            conds.append("LOWER(s.mood) <> ALL(%s)")
            params.append([m.lower() for m in exclude_moods])
        if artist:
            conds.append("a.name ILIKE %s")
            params.append(f"%{artist}%")
        if exclude_skipped:
            conds.append(
                "s.id::STRING NOT IN ("
                "SELECT track_id FROM ("
                "SELECT track_id, end_reason FROM play_events "
                "WHERE user_id = %s ORDER BY started_at DESC LIMIT 50"
                ") h WHERE h.end_reason = 'skipped')"
            )
            params.append(ctx.user_id)
        params.append(min(max(limit, 1), 40))

        sql = f"""
            SELECT s.id::STRING, s.name, a.name, s.mood,
                   s.image_url, s.file_path, s.file_type
            FROM songs s
            LEFT JOIN artists a ON a.id = s.artist_id
            WHERE {' AND '.join(conds)}
            ORDER BY random()
            LIMIT %s
        """
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, params)
                rows = cur.fetchall()
        finally:
            conn.close()

        results = []
        for sid, title, artist_name, mood, image_url, song_url, file_type in rows:
            song = {
                "id": sid,
                "title": title,
                "artist": artist_name or "Unknown Artist",
                "mood": mood,
                "image_url": image_url,
                "song_url": song_url,
                "file_type": file_type,
            }
            ref = ctx.register(song)
            # the model only sees the slim version
            results.append(
                {"ref": ref, "title": song["title"], "artist": song["artist"], "mood": mood}
            )

        # Always return a dict, never a bare list. LangChain turns an empty list
        # into an empty tool message, and Groq rejects empty tool messages (HTTP 400).
        note = ""
        if not results:
            note = (
                "No songs matched these filters. The catalog may not have this mood; "
                "call get_catalog_moods to see what exists."
            )
        return {"songs": results, "note": note}

    return search_songs


def make_catalog_moods(ctx: ToolContext):
    @tool
    def get_catalog_moods() -> dict:
        """List which moods exist in the catalog and how many songs each has. Use it
        when a search returns nothing, or to suggest the closest available mood."""
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                cur.execute(
                    "SELECT LOWER(mood), COUNT(*) FROM songs "
                    "WHERE mood IS NOT NULL GROUP BY LOWER(mood) ORDER BY 2 DESC"
                )
                rows = cur.fetchall()
        finally:
            conn.close()
        return {"moods": {mood: count for mood, count in rows}}

    return get_catalog_moods


def make_listening_summary(ctx: ToolContext):
    @tool
    def get_listening_summary() -> dict:
        """The user's taste from recent plays: moods they usually finish (likes) and
        moods they skip (avoid). Use it to personalise a playlist."""
        # adjust these imports to where the files live in your backend
        from playlist_recommender import build_mood_affinity
        from repositories.recommendations_repo import recommendations_repo

        data = recommendations_repo.get_recommendation_context(
            ctx.user_id, candidate_limit=1
        )
        plays = data.get("history", [])
        affinity = build_mood_affinity(plays)
        return {
            "plays_considered": len(plays),
            "likes": [m for m, s in sorted(affinity.items(), key=lambda x: -x[1]) if s > 0][:3],
            "avoid": [m for m, s in sorted(affinity.items(), key=lambda x: x[1]) if s < 0][:3],
        }

    return get_listening_summary


# ---------------------------------------------------------------------------
# Registry: add new tool factories here
# ---------------------------------------------------------------------------
TOOL_FACTORIES: list[Callable[[ToolContext], object]] = [
    make_search_songs,
    make_catalog_moods,
    make_listening_summary,
]


def build_tools(ctx: ToolContext) -> list:
    return [factory(ctx) for factory in TOOL_FACTORIES]