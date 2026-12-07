"""Zero-friction .txt schedule/bracket parser and out-of-order Sheet score matcher."""

import re

ALIASES = {
    "chosen1s": "Chosen1s", "iichosen1s": "Chosen1s", "ch1s": "Chosen1s", "chosenones": "Chosen1s",
    "aboveall": "Above All", "abc": "Above All", "aboveall2k": "Above All",
    "ptsd": "P.T.S.D.", "pstd": "P.T.S.D.",
    "luvtwelve": "LUV TWELVE", "luv12": "LUV TWELVE",
    "xv": "X.V", "xvesports": "X.V",
    "elevate2k": "Elevate 2k", "elevate": "Elevate 2k",
    "bucketchasers": "Bucket chasers", "bc": "Bucket chasers",
    "nightmarecity": "Nightmare city", "nc": "Nightmare city",
    "thecoalition": "The Coalition", "coalition": "The Coalition",
    "lightsoutesports": "Lightsout Esports", "lightsout": "Lightsout Esports",
    "heartbreak": "HeartBreak", "hb": "HeartBreak",
    "rogue": "Rogue",
    "urgxelite": "URGxElite", "urgelite": "URGxElite",
}


def canon_key(name: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", str(name or "").lower())


def clean_team(name: str) -> str:
    raw = re.sub(r"^#\d+\s*", "", str(name or "").strip())
    k = canon_key(raw)
    return ALIASES.get(k, raw)


def parse_schedule_txt(raw_text: str) -> list[tuple[str, str]]:
    """Parse team-block .txt files (- Opponent) or 'Team A vs Team B' bracket lines into unique pairs."""
    pairs: list[tuple[str, str]] = []
    seen: set[tuple[str, str]] = set()
    current_team = ""

    for raw_line in raw_text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or line.startswith("==="):
            continue

        vs_match = re.split(r"\s+(?:vs\.?|v\.?|@)\s+", line, maxsplit=1, flags=re.I)
        if len(vs_match) == 2 and not line.startswith("-"):
            a, b = clean_team(vs_match[0]), clean_team(vs_match[1])
            if a and b and canon_key(a) != canon_key(b):
                pair_sig = tuple(sorted([canon_key(a), canon_key(b)]))
                if pair_sig not in seen:
                    seen.add(pair_sig)
                    pairs.append((a, b))
            current_team = ""
            continue

        if line.startswith("-") or line.startswith("*"):
            opp = clean_team(line.lstrip("-* ").strip())
            if current_team and opp and canon_key(current_team) != canon_key(opp):
                pair_sig = tuple(sorted([canon_key(current_team), canon_key(opp)]))
                if pair_sig not in seen:
                    seen.add(pair_sig)
                    pairs.append((current_team, opp))
        else:
            current_team = clean_team(line.rstrip(":"))

    return pairs
