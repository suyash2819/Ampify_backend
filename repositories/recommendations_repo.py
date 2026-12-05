from connection.cockroachDB import get_connection


class RecommendationsRepository:
    """Fetch user listening history and song candidates for the recommender."""

    def get_recommendation_context(
        self, user_id: str, candidate_limit: int = 30, history_limit: int = 50
    ) -> dict:
        conn = get_connection()
        try:
            with conn.cursor() as cur:
                # Listening history, newest first. Artist is joined in so the
                # recommender can avoid repeating the same artist.
                cur.execute(
                    """
                    SELECT pe.track_id, s.name, a.name, s.mood,
                           pe.ms_played, pe.track_duration_ms, pe.end_reason
                    FROM play_events pe
                    LEFT JOIN songs s ON CAST(s.id AS STRING) = pe.track_id
                    LEFT JOIN artists a ON a.id = s.artist_id
                    WHERE pe.user_id = %s
                    ORDER BY pe.started_at DESC
                    LIMIT %s
                    """,
                    (user_id, history_limit),
                )
                history_rows = cur.fetchall()

                history = [
                    {
                        "track_id": row[0],
                        "title": row[1],
                        "artist": row[2],
                        "mood": row[3],
                        "ms_played": row[4],
                        "track_duration_ms": row[5],
                        "end_reason": row[6],
                    }
                    for row in history_rows
                ]

                skipped_track_ids = sorted(
                    {row[0] for row in history_rows if row[6] == "skipped"}
                )
                skipped_tracks = [{"track_id": tid} for tid in skipped_track_ids]

                # Candidates: a random sample across ALL moods, minus skipped songs.
                # Preference for the user's favourite moods is applied in code
                # (see recommender_agent.py), so exploration candidates still appear.
                # Recently played songs are NOT excluded here: with a small
                # catalog that would leave no candidates. The agent penalises them.
                cur.execute(
                    """
                    SELECT s.id::STRING, s.name, a.name, s.mood
                    FROM songs s
                    LEFT JOIN artists a ON a.id = s.artist_id
                    WHERE s.mood IS NOT NULL
                      AND s.id::STRING <> ALL(%s::STRING[])
                    ORDER BY random()
                    LIMIT %s
                    """,
                    (skipped_track_ids, candidate_limit),
                )
                candidates = [
                    {
                        "track_id": row[0],
                        "title": row[1],
                        "artist": row[2] or "Unknown Artist",
                        "mood": row[3],
                    }
                    for row in cur.fetchall()
                ]

            return {
                "history": history,
                "skipped_tracks": skipped_tracks,
                "candidates": candidates,
            }
        finally:
            conn.close()


recommendations_repo = RecommendationsRepository()