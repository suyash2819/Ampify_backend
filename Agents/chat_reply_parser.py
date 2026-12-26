"""Parse the agent's final message into (answer, song_refs).

The agent is told to finish with a JSON object, but models sometimes add code
fences or extra text, so this is deliberately forgiving and never raises.
"""
import json
import re

_REF = re.compile(r"\bs\d+\b")


def parse_reply_text(text: str) -> tuple[str, list[str]]:
    text = (text or "").strip()

    match = re.search(r"\{.*\}", text, re.DOTALL)
    if match:
        try:
            data = json.loads(match.group(0))
            answer = str(data.get("answer", "")).strip()
            refs = data.get("song_refs") or []
            if answer and isinstance(refs, list):
                return answer, [str(r) for r in refs]
        except (ValueError, AttributeError):
            pass

    # Fallback for free text: collect any refs mentioned, then strip them out.
    refs = list(dict.fromkeys(_REF.findall(text)))
    answer = re.sub(r"\s*\bs\d+\b,?", "", text).strip()
    return answer or "Here you go!", refs