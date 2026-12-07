"""Exact QCL - Raw Data schema builder, multi-screenshot OCR parser, and math verifier."""

import base64
import json
import re
import pandas as pd
import requests

QCL_COLUMNS = [
    "Player/Team", "Type", "GRD", "PTS", "REB", "AST", "STL", "BLK",
    "FOULS", "TO", "FGM", "FGA", "3PM", "3PA", "FTM", "FTA",
    "Game_ID", "Team Name", "Win", "Season", "OREB", "DREB", "MIN",
    "Q1", "Q2", "Q3", "Q4", "Era", "Game Edition",
]

STAT_KEYS = ["PTS", "REB", "AST", "STL", "BLK", "FOULS", "TO", "FGM", "FGA", "3PM", "3PA", "FTM", "FTA"]

CREW_TO_QCL = {
    "flagrantisland": "Nightmare City",
    "flagrant1ceo": "Nightmare City",
    "nightmarecity": "Nightmare City",
    "nmc": "Nightmare City",
    "btacamp": "Above All",
    "structuredbta": "Above All",
    "aboveall": "Above All",
    "abc": "Above All",
    "abv": "Above All",
    "iichosen1s": "IICHOSEN1S",
    "chosen1s": "IICHOSEN1S",
    "ch1s": "IICHOSEN1S",
    "elevate2k": "Elevate 2K",
    "elevate": "Elevate 2K",
    "luvtwelve": "LUV TWELVE",
    "luv12": "LUV TWELVE",
    "bucketchasers": "Bucket Chasers",
    "thecoalition": "The Coalition",
    "heartbreak": "HeartBreak",
    "lightsoutesports": "Lightsout Esports",
    "ptsd": "P.T.S.D.",
    "xv": "X.V",
    "rogue": "Rogue",
    "urgxelite": "URGxElite",
}


def resolve_qcl_team(raw_name: str) -> str:
    cleaned = str(raw_name or "").strip()
    key = re.sub(r"[^a-z0-9]+", "", cleaned.lower())
    return CREW_TO_QCL.get(key, cleaned)


def validate_team_boxscore(
    team_name: str,
    players: list[dict],
    totals: dict | None = None,
    quarters: list[int] | None = None,
) -> tuple[bool, list[str], dict]:
    errors: list[str] = []
    computed = {k: sum(int(p.get(k, 0) or 0) for p in players) for k in STAT_KEYS}

    for p in players:
        pname = str(p.get("name") or p.get("Player/Team") or "Unknown").strip()
        pts = int(p.get("PTS", 0) or 0)
        fgm = int(p.get("FGM", 0) or 0)
        fga = int(p.get("FGA", 0) or 0)
        tpm = int(p.get("3PM", 0) or 0)
        tpa = int(p.get("3PA", 0) or 0)
        ftm = int(p.get("FTM", 0) or 0)
        fta = int(p.get("FTA", 0) or 0)

        expected_pts = (fgm - tpm) * 2 + (tpm * 3) + ftm
        if pts != expected_pts:
            errors.append(f"{team_name} · {pname}: PTS ({pts}) != 2PT/3PT/FT math ({expected_pts})")
        if fgm > fga or tpm > tpa or ftm > fta or tpm > fgm:
            errors.append(f"{team_name} · {pname}: Impossible split ({fgm}/{fga} FG, {tpm}/{tpa} 3P, {ftm}/{fta} FT)")

    final_totals = dict(computed)
    if totals:
        for k in STAT_KEYS:
            if k in totals and totals[k] is not None and int(totals[k]) != computed[k]:
                errors.append(f"{team_name} {k}: Player sum ({computed[k]}) != Screenshot TOTAL ({totals[k]})")
        final_totals.update({k: int(totals[k]) for k in STAT_KEYS if k in totals and totals[k] is not None})

    q_vals = [int(x or 0) for x in (quarters or [0, 0, 0, 0])][:4]
    while len(q_vals) < 4:
        q_vals.append(0)
    if any(q_vals) and sum(q_vals) != final_totals["PTS"]:
        errors.append(f"{team_name} Quarters {q_vals} sum ({sum(q_vals)}) != Team PTS ({final_totals['PTS']})")

    return (len(errors) == 0), errors, final_totals


def build_game_dataframe(
    game_id: str | int,
    team_a: dict,
    team_b: dict,
    season: int = 1,
    era: str = "Qwiks Christmas Classic",
    game_edition: str = "2K27",
) -> tuple[pd.DataFrame, list[str]]:
    all_errors: list[str] = []
    rows: list[dict] = []

    pts_a = sum(int(p.get("PTS", 0) or 0) for p in team_a["players"])
    pts_b = sum(int(p.get("PTS", 0) or 0) for p in team_b["players"])

    for side, opp_pts in [(team_a, pts_b), (team_b, pts_a)]:
        tname = resolve_qcl_team(side["team_name"])
        players = side["players"]
        quarters = [int(x or 0) for x in (side.get("quarters") or [0, 0, 0, 0])][:4]
        while len(quarters) < 4:
            quarters.append(0)
        team_grd = str(side.get("team_grd") or "B+").strip()

        _, errs, totals = validate_team_boxscore(
            tname, players, totals=side.get("totals"), quarters=quarters
        )
        all_errors.extend(errs)

        win_flag = int(side["win"]) if "win" in side and side["win"] is not None else (1 if totals["PTS"] > opp_pts else 0)
        gid_val = int(game_id) if str(game_id).isdigit() else str(game_id).strip()

        for p in players:
            row = {
                "Player/Team": str(p.get("name") or p.get("Player/Team") or "").strip(),
                "Type": "Player",
                "GRD": str(p.get("GRD") or "B").strip(),
                "Game_ID": gid_val,
                "Team Name": tname,
                "Win": win_flag,
                "Season": int(season),
                "OREB": int(p.get("OREB", 0) or 0),
                "DREB": int(p.get("DREB", 0) or 0),
                "MIN": int(p.get("MIN", 0) or 0),
                "Q1": 0, "Q2": 0, "Q3": 0, "Q4": 0,
                "Era": era,
                "Game Edition": game_edition,
            }
            for k in STAT_KEYS:
                row[k] = int(p.get(k, 0) or 0)
            rows.append(row)

        team_row = {
            "Player/Team": tname,
            "Type": "Team",
            "GRD": team_grd,
            "Game_ID": gid_val,
            "Team Name": tname,
            "Win": win_flag,
            "Season": int(season),
            "OREB": sum(int(p.get("OREB", 0) or 0) for p in players),
            "DREB": sum(int(p.get("DREB", 0) or 0) for p in players),
            "MIN": 0,
            "Q1": quarters[0], "Q2": quarters[1],
            "Q3": quarters[2], "Q4": quarters[3],
            "Era": era,
            "Game Edition": game_edition,
        }
        for k in STAT_KEYS:
            team_row[k] = totals[k]
        rows.append(team_row)

    return pd.DataFrame(rows, columns=QCL_COLUMNS), all_errors


def extract_boxscore_from_image(image_bytes: bytes, mime_type: str, api_key: str) -> dict:
    prompt = (
        "Extract the exact NBA 2K Pro-Am GAME STATS box score from this screenshot as strict JSON. "
        "Return ONLY valid JSON with keys: "
        '{"team_a": {"team_name": str, "team_grd": str, "quarters": [q1, q2, q3, q4], '
        '"totals": {"PTS": int, "REB": int, "AST": int, "STL": int, "BLK": int, "FOULS": int, "TO": int, '
        '"FGM": int, "FGA": int, "3PM": int, "3PA": int, "FTM": int, "FTA": int}, '
        '"players": [{"name": str, "GRD": str, "PTS": int, "REB": int, "AST": int, "STL": int, "BLK": int, '
        '"FOULS": int, "TO": int, "FGM": int, "FGA": int, "3PM": int, "3PA": int, "FTM": int, "FTA": int}]}, '
        '"team_b": {same structure}}. '
        "Top team is team_a (top quarter row), bottom team is team_b (bottom quarter row). "
        "Split FGM/FGA, 3PM/3PA, and FTM/FTA into separate integer fields."
    )
    url = f"https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent?key={api_key}"
    payload = {
        "contents": [{
            "parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": mime_type, "data": base64.b64encode(image_bytes).decode("ascii")}},
            ]
        }],
        "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
    }
    resp = requests.post(url, json=payload, timeout=30)
    resp.raise_for_status()
    raw_text = resp.json()["candidates"][0]["content"]["parts"][0]["text"]
    return json.loads(raw_text)
