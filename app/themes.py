"""Theme vocabulary policy: how labels proposed by the LLM become stored themes."""


def normalize_themes(proposed: list[str], known: list[str]) -> list[str]:
    """Clean the LLM's proposed themes before saving them.

    proposed: labels returned by the summarizer for this video (e.g. ["Impression 3D", "bambu"])
    known:    labels already in the database, most used first

    Returns the final list (what the filters and the theme chips will show).

    TODO(you): decide the policy. Questions worth answering:
      - "Impression 3D" vs "impression 3d" vs "3D printing": reuse the known spelling?
      - max number of themes per video?
      - drop labels that are too specific ("bambu lab a1 mini") or keep them?
    The default below only trims, de-duplicates and caps at 3.
    """
    out: list[str] = []
    for t in proposed:
        t = t.strip()
        if t and t not in out:
            out.append(t)
    return out[:3]
