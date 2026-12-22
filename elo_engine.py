#!/usr/bin/env python3
"""OCTO ELO rating engine — standalone zero-dependency module & CLI.

Calculates seasonal FIDE-based ELO ratings, dynamic K-factors, tournament
placement bonuses, King Slayer bounties, passing crowns, eternal Hall of Fame
trophies, and achievements, exporting static JSON for GitHub Pages.
"""

from __future__ import annotations

import argparse
import base64
import csv
import json
import os
import sqlite3
import sys
import urllib.error
import urllib.parse
import urllib.request
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Optional

# ---------------------------------------------------------------------------
# Constants & Rules
# ---------------------------------------------------------------------------

START_RATING = 1000
FLOOR_RATING = 800
CALIBRATION_GAMES = 10

K_CALIBRATION = 40
K_SWISS = 24
K_PLAYOFF = 32

BOUNTY_TOP3 = 10
MIN_VALID_MOVES = 2
QUICK_MATE_MAX_MOVES = 12  # strictly less than 12 ("мат до 12 хода")
CLUTCH_TIME_THRESHOLD_SEC = 10.0
VETERAN_TOURNAMENTS_REQUIRED = 6
WIN_STREAK_REQUIRED = 5

PLAYOFF_STAGES = {
    "playoff",
    "playoffs",
    "knockout",
    "ko",
    "quarterfinal",
    "quarterfinals",
    "semifinal",
    "semifinals",
    "final",
    "finals",
    "grand_final",
    "third_place",
    "1/4",
    "1/2",
    "финал",
    "полуфинал",
    "четвертьфинал",
    "плей-офф",
}

PLACEMENT_BONUSES: dict[int, int] = {
    1: 25,
    2: 15,
    3: 10,
    4: 10,
    5: 5,
    6: 5,
    7: 5,
    8: 5,
}

RANK_TIERS: list[dict[str, Any]] = [
    {"id": "gm", "min": 1350, "max": None, "title": "Гроссмейстер OCTO", "short": "GM", "color": "#f5c542"},
    {"id": "master", "min": 1250, "max": 1349, "title": "Мастер OCTO", "short": "MO", "color": "#c084fc"},
    {"id": "contender", "min": 1160, "max": 1249, "title": "Претендент", "short": "PR", "color": "#38bdf8"},
    {"id": "fighter", "min": 1080, "max": 1159, "title": "Боец", "short": "FT", "color": "#2dd4bf"},
    {"id": "player", "min": 1000, "max": 1079, "title": "Игрок OCTO", "short": "OP", "color": "#94a3b8"},
    {"id": "rookie", "min": 0, "max": 999, "title": "Новичок", "short": "RK", "color": "#64748b"},
]

ACHIEVEMENTS_META: dict[str, dict[str, str]] = {
    "king_slayer": {
        "id": "king_slayer",
        "title": "Гроза лидеров",
        "icon": "crown",
        "description": "Победа над участником из текущего ТОП-3 сезона",
    },
    "win_streak_5": {
        "id": "win_streak_5",
        "title": "На кураже",
        "icon": "flame",
        "description": "5 побед подряд в зачётных партиях",
    },
    "quick_mate": {
        "id": "quick_mate",
        "title": "Быстрый мат",
        "icon": "bolt",
        "description": "Поставить мат раньше 12-го хода",
    },
    "veteran": {
        "id": "veteran",
        "title": "Постоянный игрок",
        "icon": "shield",
        "description": "Сыграть в 6 и более турнирах за один сезон",
    },
    "clutch": {
        "id": "clutch",
        "title": "Стальные нервы",
        "icon": "clock",
        "description": "Победа в Армагеддоне или когда на часах меньше 10 секунд",
    },
}

CROWN_LABELS: dict[int, str] = {
    1: "👑 #1",
    2: "🥈 #2",
    3: "🥉 #3",
}

MEDAL_LABELS: dict[int, str] = {
    1: "Золото",
    2: "Серебро",
    3: "Бронза",
}

DEFAULT_HISTORY_PATH = Path(__file__).resolve().parent / "data" / "history.json"
DEFAULT_STATE_PATH = Path(__file__).resolve().parent / "data" / "elo_state.json"

DEFAULT_TZ = timezone(timedelta(hours=5))  # GMT+5 (OCTOCHESS home timezone)


# ---------------------------------------------------------------------------
# Pure Math Helpers
# ---------------------------------------------------------------------------

def get_rank_tier(rating: int) -> dict[str, Any]:
    """Return rank tier dictionary for the given ELO rating."""
    for tier in RANK_TIERS:
        if rating >= tier["min"]:
            return tier
    return RANK_TIERS[-1]


def expected_score(rating_a: float, rating_b: float) -> float:
    """FIDE expected score E_A = 1 / (1 + 10 ** ((R_B - R_A) / 400))."""
    return 1.0 / (1.0 + 10.0 ** ((rating_b - rating_a) / 400.0))


def get_k_factor(season_games: int, stage_type: str = "swiss") -> int:
    """Return K-factor: 40 (calibration < 10), 24 (Swiss/groups), 32 (playoff)."""
    if season_games < CALIBRATION_GAMES:
        return K_CALIBRATION
    if (stage_type or "").strip().lower() in PLAYOFF_STAGES:
        return K_PLAYOFF
    return K_SWISS


def clamp_rating(value: int) -> int:
    """Clamp rating to the minimum floor (800)."""
    return max(FLOOR_RATING, int(value))


def get_placement_bonus(placement: int) -> int:
    """Return ELO bonus for final tournament placement."""
    return PLACEMENT_BONUSES.get(int(placement), 0)


def parse_result(result: str) -> tuple[float, float, str]:
    """Parse match result string into (score_white, score_black, canonical)."""
    norm = (result or "").strip().lower()
    if norm in {"1-0", "1:0", "white", "w"}:
        return 1.0, 0.0, "1-0"
    if norm in {"0-1", "0:1", "black", "b"}:
        return 0.0, 1.0, "0-1"
    if norm in {"0.5-0.5", "0.5:0.5", "1/2-1/2", "draw", "tie", "stalemate", "0.5"}:
        return 0.5, 0.5, "0.5-0.5"
    raise ValueError(f"Unsupported match result: {result!r}")


def is_non_rated_match(match: dict[str, Any]) -> bool:
    """True when match is a forfeit / +:- / no-show / < 2 moves."""
    if bool(match.get("is_forfeit", False)):
        return True
    reason = str(match.get("win_reason") or "").strip().lower()
    if reason in {"forfeit", "no_show", "noshow", "walkover", "bye", "тп", "неявка", "+:-", "-:+"}:
        return True
    moves = match.get("moves")
    if moves is not None:
        try:
            if int(moves) < MIN_VALID_MOVES:
                return True
        except (TypeError, ValueError):
            pass
    return False


def compute_match_deltas(
    rating_white: int,
    rating_black: int,
    season_games_white: int,
    season_games_black: int,
    result: str,
    stage_type: str = "swiss",
    is_forfeit: bool = False,
) -> tuple[int, int, int, int, float, float]:
    """Return (delta_w, delta_b, k_w, k_b, expected_w, expected_b)."""
    if is_forfeit:
        return 0, 0, 0, 0, 0.5, 0.5
    s_w, s_b, _ = parse_result(result)
    k_w = get_k_factor(season_games_white, stage_type)
    k_b = get_k_factor(season_games_black, stage_type)
    e_w = expected_score(rating_white, rating_black)
    e_b = 1.0 - e_w

    raw_w = round(k_w * (s_w - e_w))
    raw_b = round(k_b * (s_b - e_b))

    new_w = clamp_rating(rating_white + raw_w)
    new_b = clamp_rating(rating_black + raw_b)
    return new_w - rating_white, new_b - rating_black, k_w, k_b, round(e_w, 4), round(e_b, 4)


def _norm_nick(nick: str) -> str:
    return (nick or "").strip().lstrip("@").lower()


def _parse_bool(val: Any) -> bool:
    if isinstance(val, bool):
        return val
    return str(val or "").strip().lower() in {"1", "true", "yes", "y", "да", "тп", "forfeit"}


def _now_iso() -> str:
    return datetime.now(DEFAULT_TZ).isoformat(timespec="seconds")


def _season_end_default(start_iso: str) -> str:
    try:
        start = datetime.fromisoformat(start_iso.replace("Z", "+00:00"))
    except ValueError:
        start = datetime.now(DEFAULT_TZ)
    # 3 months ahead (~90 days, end of day)
    end = start + timedelta(days=90)
    return end.replace(hour=23, minute=59, second=59, microsecond=0).isoformat(timespec="seconds")


# ---------------------------------------------------------------------------
# History IO & Core Calculation
# ---------------------------------------------------------------------------

def load_history(path: Path = DEFAULT_HISTORY_PATH) -> dict[str, Any]:
    if not path.exists():
        now = _now_iso()
        return {
            "schema_version": 1,
            "club": {
                "name": "OCTOCHESS",
                "telegram": "https://t.me/octochess",
                "subtitle": "Официальный рейтинг клуба",
            },
            "is_demo": False,
            "banned_players": [],
            "aliases": {},
            "seasons": [
                {
                    "id": 1,
                    "name": "Сезон #1: Зима 2026–2027",
                    "start_date": "2026-12-01T00:00:00+05:00",
                    "end_date": "2027-02-28T23:59:59+05:00",
                    "closed": False,
                    "closed_at": None,
                    "tournaments": [],
                }
            ],
            "updated_at": now,
        }
    return json.loads(path.read_text(encoding="utf-8"))


def save_history(history: dict[str, Any], path: Path = DEFAULT_HISTORY_PATH) -> None:
    history["updated_at"] = _now_iso()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(history, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def save_state(state: dict[str, Any], path: Path = DEFAULT_STATE_PATH) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def _new_player_record(nickname: str, key: str, order_idx: int = 0) -> dict[str, Any]:
    tier = get_rank_tier(START_RATING)
    return {
        "id": key,
        "nickname": nickname,
        "_order_idx": order_idx,
        # Seasonal state (reset on close_season)
        "rating": START_RATING,
        "rank_tier": tier["title"],
        "rank_id": tier["id"],
        "rank_color": tier["color"],
        "season_games": 0,
        "season_wins": 0,
        "season_draws": 0,
        "season_losses": 0,
        "season_scalps": 0,
        "season_tournaments": 0,
        "win_streak": 0,
        "last_tournament_delta": 0,
        "last_tournament_name": None,
        # Eternal state (preserved across seasons)
        "all_time_peak": START_RATING,
        "total_games": 0,
        "total_wins": 0,
        "total_draws": 0,
        "total_losses": 0,
        "total_scalps": 0,
        "total_tournaments": 0,
        "best_win_streak": 0,
        "titles_won": 0,
        "eternal_medals": [],
        "achievements": [],
        "recent_matches": [],
        "rating_curve": [],
        "is_banned": False,
        "_ach_set": set(),
    }


def _unlock_achievement(player: dict[str, Any], ach_id: str, season_id: int, date_str: str) -> None:
    if ach_id not in ACHIEVEMENTS_META:
        return
    if ach_id in player["_ach_set"]:
        return
    player["_ach_set"].add(ach_id)
    meta = ACHIEVEMENTS_META[ach_id]
    player["achievements"].append(
        {
            "id": meta["id"],
            "title": meta["title"],
            "icon": meta["icon"],
            "description": meta["description"],
            "season_id": season_id,
            "unlocked_at": date_str,
        }
    )


def _current_top3_keys(players: dict[str, dict[str, Any]]) -> dict[str, int]:
    """Return {player_key: rank_1_to_3} for active players who played >= 1 game this season."""
    eligible = [
        p
        for p in players.values()
        if not p["is_banned"] and p["season_games"] > 0
    ]
    eligible.sort(
        key=lambda p: (
            -p["rating"],
            -p["season_wins"],
            -p["all_time_peak"],
            p["nickname"].lower(),
        )
    )
    return {p["id"]: idx for idx, p in enumerate(eligible[:3], start=1)}


def _sort_leaderboard(players: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return sorted(
        players,
        key=lambda p: (
            0 if (p["season_games"] > 0 or p["season_tournaments"] > 0) else 1,
            -p["rating"],
            -p["all_time_peak"],
            -p["season_wins"],
            -p["season_games"],
            p.get("_order_idx", 0),
            p["nickname"].lower(),
        ),
    )


def _compute_winrate(wins: int, draws: int, games: int) -> float:
    if games <= 0:
        return 0.0
    return round(((wins + 0.5 * draws) / games) * 100.0, 1)


def _resolve_nick(raw: str, alias_map: dict[str, str]) -> tuple[str, str]:
    clean = (raw or "").strip()
    key = _norm_nick(clean)
    if key in alias_map:
        canon = alias_map[key]
        return canon, _norm_nick(canon)
    return clean, key


def _apply_season_reset(players: dict[str, dict[str, Any]]) -> None:
    """Hard reset ALL players to 1000 and zero out seasonal counters.

    Eternal stats (all_time_peak, total_*, eternal_medals, achievements, titles_won)
    remain untouched.
    """
    base_tier = get_rank_tier(START_RATING)
    for p in players.values():
        p["rating"] = START_RATING
        p["rank_tier"] = base_tier["title"]
        p["rank_id"] = base_tier["id"]
        p["rank_color"] = base_tier["color"]
        p["season_games"] = 0
        p["season_wins"] = 0
        p["season_draws"] = 0
        p["season_losses"] = 0
        p["season_scalps"] = 0
        p["season_tournaments"] = 0
        p["win_streak"] = 0
        p["last_tournament_delta"] = 0
        p["last_tournament_name"] = None


def _finalize_season_hall_of_fame(
    season: dict[str, Any],
    players: dict[str, dict[str, Any]],
) -> dict[str, Any]:
    """Snapshot TOP-3 of a closed season into Hall of Fame & grant eternal medals."""
    active = [
        p
        for p in players.values()
        if not p["is_banned"] and (p["season_games"] > 0 or p["season_tournaments"] > 0)
    ]
    ranked = _sort_leaderboard(active)
    top3_records: list[dict[str, Any]] = []
    closed_at = season.get("closed_at") or season.get("end_date") or _now_iso()

    for pos, p in enumerate(ranked[:3], start=1):
        medal_info = {
            "season_id": int(season["id"]),
            "season_name": season["name"],
            "rank": pos,
            "crown": CROWN_LABELS[pos],
            "medal": MEDAL_LABELS[pos],
            "final_elo": int(p["rating"]),
            "awarded_at": closed_at,
        }
        p["eternal_medals"].append(medal_info)
        top3_records.append(
            {
                "rank": pos,
                "crown": CROWN_LABELS[pos],
                "medal": MEDAL_LABELS[pos],
                "nickname": p["nickname"],
                "final_elo": int(p["rating"]),
                "rank_tier": p["rank_tier"],
                "games": int(p["season_games"]),
                "wins": int(p["season_wins"]),
                "draws": int(p["season_draws"]),
                "losses": int(p["season_losses"]),
                "winrate": _compute_winrate(p["season_wins"], p["season_draws"], p["season_games"]),
                "scalps": int(p["season_scalps"]),
                "tournaments": int(p["season_tournaments"]),
            }
        )

    total_rated_games = sum(p["season_games"] for p in active) // 2
    return {
        "season_id": int(season["id"]),
        "name": season["name"],
        "start_date": season.get("start_date"),
        "end_date": season.get("end_date"),
        "closed_at": closed_at,
        "participants_count": len(active),
        "tournaments_count": len(season.get("tournaments", [])),
        "games_count": total_rated_games,
        "top3": top3_records,
    }


def recalculate_all(history: dict[str, Any]) -> dict[str, Any]:
    """Replay every season, tournament, and match from scratch into a static state dict."""
    banned_set = {_norm_nick(x) for x in history.get("banned_players", []) if x}
    alias_map: dict[str, str] = {}
    for alias_raw, canon_raw in (history.get("aliases") or {}).items():
        if alias_raw and canon_raw:
            alias_map[_norm_nick(alias_raw)] = str(canon_raw).strip()

    players: dict[str, dict[str, Any]] = {}
    player_seq = [0]

    def ensure_player(raw_nick: str) -> Optional[dict[str, Any]]:
        canon, key = _resolve_nick(raw_nick, alias_map)
        if not key or key in banned_set:
            return None
        if key not in players:
            player_seq[0] += 1
            players[key] = _new_player_record(canon, key, order_idx=player_seq[0])
        return players[key]

    seasons = sorted(history.get("seasons", []), key=lambda s: int(s.get("id", 0)))
    seasons_history: list[dict[str, Any]] = []
    tournaments_summary: list[dict[str, Any]] = []
    active_season_meta: Optional[dict[str, Any]] = None
    last_tournament_deltas: dict[str, int] = {}
    last_tournament_name: Optional[str] = None
    total_rated_matches = 0
    total_forfeits_skipped = 0
    total_banned_skipped = 0

    for season in seasons:
        season_id = int(season.get("id", 1))
        season_name = str(season.get("name") or f"Сезон #{season_id}")
        is_closed = bool(season.get("closed", False))

        if not is_closed:
            active_season_meta = season
            last_tournament_deltas = {}
            last_tournament_name = None

        tournaments = sorted(
            season.get("tournaments", []),
            key=lambda t: (str(t.get("date") or ""), str(t.get("id") or "")),
        )

        # Ensure curve starts cleanly at 1000 when a season begins for already-existing players
        for p in players.values():
            if not p["is_banned"] and p["rating_curve"]:
                p["rating_curve"].append(
                    {
                        "label": f"Старт С#{season_id}",
                        "elo": START_RATING,
                        "season_id": season_id,
                    }
                )

        for t in tournaments:
            t_id = str(t.get("id") or "")
            t_name = str(t.get("name") or t_id)
            t_date = str(t.get("date") or season.get("start_date") or "")
            t_apply_bounty = bool(t.get("apply_bounty", True))
            t_deltas: dict[str, int] = {}
            t_participants: set[str] = set()
            t_rated_matches = 0
            t_forfeits = 0

            matches = t.get("matches", [])
            for idx, m in enumerate(matches, start=1):
                w_raw = str(m.get("white") or "").strip()
                b_raw = str(m.get("black") or "").strip()
                if not w_raw or not b_raw:
                    continue

                w_canon, w_key = _resolve_nick(w_raw, alias_map)
                b_canon, b_key = _resolve_nick(b_raw, alias_map)
                if not w_key or not b_key or w_key == b_key:
                    continue

                if w_key in banned_set or b_key in banned_set:
                    total_banned_skipped += 1
                    continue

                w = ensure_player(w_canon)
                b = ensure_player(b_canon)
                if w is None or b is None:
                    continue

                stage_type = str(m.get("stage_type") or "swiss").strip().lower()
                round_name = str(m.get("round_name") or f"Тур {idx}")
                match_date = str(m.get("date") or t_date)
                moves = m.get("moves")
                moves_int: Optional[int] = None
                if moves is not None:
                    try:
                        moves_int = int(moves)
                    except (TypeError, ValueError):
                        moves_int = None

                win_reason = str(m.get("win_reason") or "").strip().lower() or None
                is_armageddon = bool(m.get("is_armageddon", False))
                winner_time = m.get("winner_time_sec")
                winner_time_f: Optional[float] = None
                if winner_time is not None:
                    try:
                        winner_time_f = float(winner_time)
                    except (TypeError, ValueError):
                        winner_time_f = None

                forfeit = is_non_rated_match(m)
                try:
                    s_w, s_b, canon_res = parse_result(str(m.get("result") or ""))
                except ValueError:
                    continue

                if forfeit:
                    total_forfeits_skipped += 1
                    t_forfeits += 1
                    note = "Тех. исход / < 2 ходов — не в зачёт"
                    if moves_int is not None and moves_int < MIN_VALID_MOVES:
                        note = f"Партия прервана ({moves_int} ход.) — не в зачёт"
                    for player_obj, opp_obj, color, res_label in (
                        (w, b, "white", "W" if s_w == 1 else ("L" if s_w == 0 else "D")),
                        (b, w, "black", "W" if s_b == 1 else ("L" if s_b == 0 else "D")),
                    ):
                        player_obj["recent_matches"].append(
                            {
                                "entry_type": "forfeit",
                                "season_id": season_id,
                                "tournament_id": t_id,
                                "tournament_name": t_name,
                                "round_name": round_name,
                                "stage_type": stage_type,
                                "date": match_date,
                                "color": color,
                                "opponent": opp_obj["nickname"],
                                "opponent_elo": int(opp_obj["rating"]),
                                "result": res_label,
                                "score_text": canon_res,
                                "k_factor": 0,
                                "delta": 0,
                                "bounty": 0,
                                "total_delta": 0,
                                "elo_after": int(player_obj["rating"]),
                                "is_forfeit": True,
                                "note": note,
                                "tags": ["ТП"],
                            }
                        )
                    continue

                # Determine current TOP-3 kings BEFORE applying this match
                top3_before = _current_top3_keys(players)

                r_w_before = int(w["rating"])
                r_b_before = int(b["rating"])
                delta_w, delta_b, k_w, k_b, _, _ = compute_match_deltas(
                    r_w_before,
                    r_b_before,
                    w["season_games"],
                    b["season_games"],
                    canon_res,
                    stage_type=stage_type,
                    is_forfeit=False,
                )

                # King Slayer bounty: beating a player in current TOP-3 gives +10 ELO & +1 scalp
                # (can be disabled per historical tournament via "apply_bounty": false)
                bounty_w = 0
                bounty_b = 0
                scalp_w = s_w == 1.0 and b["id"] in top3_before
                scalp_b = s_b == 1.0 and w["id"] in top3_before
                if t_apply_bounty:
                    if scalp_w:
                        bounty_w = BOUNTY_TOP3
                    elif scalp_b:
                        bounty_b = BOUNTY_TOP3

                new_w = clamp_rating(r_w_before + delta_w + bounty_w)
                new_b = clamp_rating(r_b_before + delta_b + bounty_b)
                applied_total_w = new_w - r_w_before
                applied_total_b = new_b - r_b_before

                # Apply stats for White and Black
                for player_obj, opp_obj, score, r_before, new_r, k_val, elo_d, bounty_d, is_scalp, applied_d, color in (
                    (w, b, s_w, r_w_before, new_w, k_w, delta_w, bounty_w, scalp_w, applied_total_w, "white"),
                    (b, w, s_b, r_b_before, new_b, k_b, delta_b, bounty_b, scalp_b, applied_total_b, "black"),
                ):
                    player_obj["rating"] = new_r
                    tier = get_rank_tier(new_r)
                    player_obj["rank_tier"] = tier["title"]
                    player_obj["rank_id"] = tier["id"]
                    player_obj["rank_color"] = tier["color"]

                    player_obj["season_games"] += 1
                    player_obj["total_games"] += 1
                    if new_r > player_obj["all_time_peak"]:
                        player_obj["all_time_peak"] = new_r

                    tags: list[str] = []
                    if k_val == K_CALIBRATION:
                        tags.append("Калибровка")
                    elif k_val == K_PLAYOFF:
                        tags.append("Плей-офф")

                    if score == 1.0:
                        player_obj["season_wins"] += 1
                        player_obj["total_wins"] += 1
                        player_obj["win_streak"] += 1
                        if player_obj["win_streak"] > player_obj["best_win_streak"]:
                            player_obj["best_win_streak"] = player_obj["win_streak"]
                        if player_obj["win_streak"] >= WIN_STREAK_REQUIRED:
                            _unlock_achievement(player_obj, "win_streak_5", season_id, match_date)
                        res_label = "W"

                        if is_scalp:
                            player_obj["season_scalps"] += 1
                            player_obj["total_scalps"] += 1
                            _unlock_achievement(player_obj, "king_slayer", season_id, match_date)
                            tags.append(f"Скальп #{top3_before[opp_obj['id']]}")

                        is_mate = (win_reason in {"mate", "checkmate", "мат"}) or (
                            win_reason is None and moves_int is not None and moves_int < QUICK_MATE_MAX_MOVES
                        )
                        if is_mate and moves_int is not None and MIN_VALID_MOVES <= moves_int < QUICK_MATE_MAX_MOVES:
                            _unlock_achievement(player_obj, "quick_mate", season_id, match_date)
                            tags.append(f"Мат в {moves_int}")

                        is_clutch_win = (
                            is_armageddon
                            or win_reason in {"armageddon", "армагеддон"}
                            or (winner_time_f is not None and winner_time_f < CLUTCH_TIME_THRESHOLD_SEC)
                        )
                        if is_clutch_win:
                            _unlock_achievement(player_obj, "clutch", season_id, match_date)
                            tags.append("Армагеддон" if (is_armageddon or win_reason in {"armageddon", "армагеддон"}) else f"Флажок {winner_time_f:.1f}с")
                    elif score == 0.5:
                        player_obj["season_draws"] += 1
                        player_obj["total_draws"] += 1
                        player_obj["win_streak"] = 0
                        res_label = "D"
                    else:
                        player_obj["season_losses"] += 1
                        player_obj["total_losses"] += 1
                        player_obj["win_streak"] = 0
                        res_label = "L"

                    t_deltas[player_obj["id"]] = t_deltas.get(player_obj["id"], 0) + applied_d
                    t_participants.add(player_obj["id"])

                    player_obj["recent_matches"].append(
                        {
                            "entry_type": "match",
                            "season_id": season_id,
                            "tournament_id": t_id,
                            "tournament_name": t_name,
                            "round_name": round_name,
                            "stage_type": stage_type,
                            "date": match_date,
                            "color": color,
                            "opponent": opp_obj["nickname"],
                            "opponent_elo": int(r_b_before if color == "white" else r_w_before),
                            "result": res_label,
                            "score_text": canon_res,
                            "moves": moves_int,
                            "k_factor": k_val,
                            "delta": elo_d,
                            "bounty": bounty_d,
                            "total_delta": applied_d,
                            "elo_after": new_r,
                            "is_forfeit": False,
                            "tags": tags,
                            "link": m.get("link"),
                        }
                    )
                    player_obj["rating_curve"].append(
                        {
                            "label": f"{t_name} · {round_name}",
                            "elo": new_r,
                            "season_id": season_id,
                        }
                    )

                t_rated_matches += 1
                total_rated_matches += 1

            # Placement bonuses after the tournament ends
            placements = t.get("placements") or {}
            bonuses_awarded = 0
            for raw_nick, place_raw in sorted(placements.items(), key=lambda kv: int(kv[1])):
                try:
                    place = int(place_raw)
                except (TypeError, ValueError):
                    continue
                p_canon, p_key = _resolve_nick(raw_nick, alias_map)
                if not p_key or p_key in banned_set:
                    continue
                player_obj = ensure_player(p_canon)
                if player_obj is None:
                    continue
                t_participants.add(player_obj["id"])
                bonus = get_placement_bonus(place)
                if bonus <= 0:
                    continue
                old_r = int(player_obj["rating"])
                new_r = clamp_rating(old_r + bonus)
                actual_bonus = new_r - old_r
                player_obj["rating"] = new_r
                tier = get_rank_tier(new_r)
                player_obj["rank_tier"] = tier["title"]
                player_obj["rank_id"] = tier["id"]
                player_obj["rank_color"] = tier["color"]
                if new_r > player_obj["all_time_peak"]:
                    player_obj["all_time_peak"] = new_r
                if place == 1:
                    player_obj["titles_won"] += 1

                t_deltas[player_obj["id"]] = t_deltas.get(player_obj["id"], 0) + actual_bonus
                bonuses_awarded += 1
                player_obj["recent_matches"].append(
                    {
                        "entry_type": "bonus",
                        "season_id": season_id,
                        "tournament_id": t_id,
                        "tournament_name": t_name,
                        "round_name": f"Итог: {place} место",
                        "stage_type": "bonus",
                        "date": t_date,
                        "color": None,
                        "opponent": None,
                        "opponent_elo": None,
                        "result": "BONUS",
                        "score_text": f"#{place}",
                        "k_factor": 0,
                        "delta": actual_bonus,
                        "bounty": 0,
                        "total_delta": actual_bonus,
                        "elo_after": new_r,
                        "is_forfeit": False,
                        "tags": [f"{place} место"],
                    }
                )
                player_obj["rating_curve"].append(
                    {
                        "label": f"{t_name} · #{place}",
                        "elo": new_r,
                        "season_id": season_id,
                    }
                )

            # Increment tournament participation counters & check veteran achievement
            for pid in t_participants:
                player_obj = players[pid]
                player_obj["season_tournaments"] += 1
                player_obj["total_tournaments"] += 1
                if player_obj["season_tournaments"] >= VETERAN_TOURNAMENTS_REQUIRED:
                    _unlock_achievement(player_obj, "veteran", season_id, t_date)

            tournaments_summary.append(
                {
                    "id": t_id,
                    "name": t_name,
                    "season_id": season_id,
                    "season_name": season_name,
                    "date": t_date,
                    "participants": len(t_participants),
                    "rated_matches": t_rated_matches,
                    "forfeits_skipped": t_forfeits,
                    "bonuses_awarded": bonuses_awarded,
                }
            )

            if not is_closed:
                last_tournament_deltas = t_deltas
                last_tournament_name = t_name

        if is_closed:
            hof_entry = _finalize_season_hall_of_fame(season, players)
            seasons_history.append(hof_entry)
            _apply_season_reset(players)

    # Ensure there is always a current_season object
    if active_season_meta is None:
        next_id = max((int(s.get("id", 0)) for s in seasons), default=0) + 1
        start_iso = _now_iso()
        active_season_meta = {
            "id": next_id,
            "name": f"Сезон #{next_id}",
            "start_date": start_iso,
            "end_date": _season_end_default(start_iso),
            "closed": False,
            "tournaments": [],
        }

    # Prepare final leaderboard (exclude banned players)
    active_players = [p for p in players.values() if not p["is_banned"]]
    ordered = _sort_leaderboard(active_players)
    leaderboard: list[dict[str, Any]] = []
    rated_rank = 0

    for idx, p in enumerate(ordered, start=1):
        is_season_active = (p["season_games"] > 0 or p["season_tournaments"] > 0)
        if is_season_active:
            rated_rank += 1
        crown = CROWN_LABELS.get(rated_rank) if (is_season_active and p["season_games"] > 0) else None
        last_delta = last_tournament_deltas.get(p["id"], 0)
        tier = get_rank_tier(int(p["rating"]))

        # Compute next tier progress
        next_tier = None
        for t_info in reversed(RANK_TIERS):
            if t_info["min"] > tier["min"]:
                next_tier = t_info
                break

        season_wr = _compute_winrate(p["season_wins"], p["season_draws"], p["season_games"])
        total_wr = _compute_winrate(p["total_wins"], p["total_draws"], p["total_games"])
        current_k = get_k_factor(p["season_games"], "swiss")

        # Keep recent 25 matches newest-first, curve capped at 35 points
        recent = list(reversed(p["recent_matches"][-25:]))
        curve = p["rating_curve"][-35:]

        leaderboard.append(
            {
                "rank": rated_rank if is_season_active else idx,
                "is_active": is_season_active,
                "crown": crown,
                "id": p["id"],
                "nickname": p["nickname"],
                "rating": int(p["rating"]),
                "rank_tier": tier["title"],
                "rank_id": tier["id"],
                "rank_color": tier["color"],
                "tier_min": tier["min"],
                "next_tier_title": next_tier["title"] if next_tier else None,
                "next_tier_min": next_tier["min"] if next_tier else None,
                "season_games": int(p["season_games"]),
                "season_wins": int(p["season_wins"]),
                "season_draws": int(p["season_draws"]),
                "season_losses": int(p["season_losses"]),
                "season_winrate": season_wr,
                "season_scalps": int(p["season_scalps"]),
                "season_tournaments": int(p["season_tournaments"]),
                "win_streak": int(p["win_streak"]),
                "k_factor_swiss": current_k,
                "is_calibrating": p["season_games"] < CALIBRATION_GAMES,
                "last_tournament_delta": int(last_delta),
                "last_tournament_name": last_tournament_name,
                # Eternal stats
                "all_time_peak": int(p["all_time_peak"]),
                "total_games": int(p["total_games"]),
                "total_wins": int(p["total_wins"]),
                "total_draws": int(p["total_draws"]),
                "total_losses": int(p["total_losses"]),
                "total_winrate": total_wr,
                "total_scalps": int(p["total_scalps"]),
                "total_tournaments": int(p["total_tournaments"]),
                "best_win_streak": int(p["best_win_streak"]),
                "titles_won": int(p["titles_won"]),
                "eternal_medals": list(reversed(p["eternal_medals"])),
                "achievements": p["achievements"],
                "recent_matches": recent,
                "rating_curve": curve,
            }
        )

    # Club records (from active players)
    def _record_holder(key_fn) -> Optional[dict[str, Any]]:
        if not leaderboard:
            return None
        best = max(leaderboard, key=key_fn)
        val = key_fn(best)
        if not val:
            return None
        return {"nickname": best["nickname"], "value": val}

    records = {
        "highest_peak": _record_holder(lambda p: p["all_time_peak"]),
        "most_scalps": _record_holder(lambda p: p["total_scalps"]),
        "longest_streak": _record_holder(lambda p: p["best_win_streak"]),
        "most_tournaments": _record_holder(lambda p: p["total_tournaments"]),
    }

    avg_elo = round(sum(p["rating"] for p in leaderboard) / len(leaderboard)) if leaderboard else START_RATING
    season_tournaments_count = len(active_season_meta.get("tournaments", []))
    season_games_total = sum(p["season_games"] for p in leaderboard) // 2

    return {
        "schema_version": 1,
        "generated_at": _now_iso(),
        "is_demo": bool(history.get("is_demo", False)),
        "club": history.get("club") or {
            "name": "OCTOCHESS",
            "telegram": "https://t.me/octochess",
            "subtitle": "Официальный рейтинг клуба",
        },
        "current_season": {
            "id": int(active_season_meta.get("id", 1)),
            "name": str(active_season_meta.get("name") or "Сезон #1"),
            "start_date": active_season_meta.get("start_date"),
            "end_date": active_season_meta.get("end_date"),
            "tournaments_count": season_tournaments_count,
            "games_count": season_games_total,
            "last_tournament_name": last_tournament_name,
        },
        "stats": {
            "total_players": len(leaderboard),
            "active_players": sum(1 for p in leaderboard if p["is_active"]),
            "total_rated_matches": total_rated_matches,
            "total_forfeits_skipped": total_forfeits_skipped,
            "total_banned_skipped": total_banned_skipped,
            "banned_count": len(banned_set),
            "average_elo": round(
                sum(p["rating"] for p in leaderboard if p["is_active"])
                / max(1, sum(1 for p in leaderboard if p["is_active"]))
            ) if any(p["is_active"] for p in leaderboard) else START_RATING,
        },
        "rules": {
            "start_rating": START_RATING,
            "floor_rating": FLOOR_RATING,
            "calibration_games": CALIBRATION_GAMES,
            "k_calibration": K_CALIBRATION,
            "k_swiss": K_SWISS,
            "k_playoff": K_PLAYOFF,
            "bounty_top3": BOUNTY_TOP3,
            "placement_bonuses": {str(k): v for k, v in PLACEMENT_BONUSES.items()},
            "rank_tiers": RANK_TIERS,
            "achievements": list(ACHIEVEMENTS_META.values()),
        },
        "records": records,
        "seasons_history": list(reversed(seasons_history)),
        "tournaments": list(reversed(tournaments_summary)),
        "leaderboard": leaderboard,
    }


def get_active_season(history: dict[str, Any]) -> dict[str, Any]:
    """Return the active (non-closed) season, creating one if none exists."""
    for s in history.get("seasons", []):
        if not s.get("closed", False):
            return s
    next_id = max((int(s.get("id", 0)) for s in history.get("seasons", [])), default=0) + 1
    start_iso = _now_iso()
    season = {
        "id": next_id,
        "name": f"Сезон #{next_id}",
        "start_date": start_iso,
        "end_date": _season_end_default(start_iso),
        "closed": False,
        "closed_at": None,
        "tournaments": [],
    }
    history.setdefault("seasons", []).append(season)
    return season


def close_season(
    history: dict[str, Any],
    *,
    next_season_name: Optional[str] = None,
    next_start_date: Optional[str] = None,
    next_end_date: Optional[str] = None,
    closed_at: Optional[str] = None,
) -> dict[str, Any]:
    """Close the current season, archive TOP-3 in Hall of Fame, hard-reset all ELO to 1000.

    Returns the newly computed state dictionary (with TOP-3 archived in `seasons_history`
    and every player reset to 1000 rating & zeroed seasonal counters while preserving
    all-time peaks, total stats, medals, and achievements).
    """
    active = get_active_season(history)
    active["closed"] = True
    active["closed_at"] = closed_at or _now_iso()

    next_id = int(active["id"]) + 1
    start_iso = next_start_date or _now_iso()
    end_iso = next_end_date or _season_end_default(start_iso)
    if not next_season_name:
        next_season_name = f"Сезон #{next_id}"

    new_season = {
        "id": next_id,
        "name": next_season_name,
        "start_date": start_iso,
        "end_date": end_iso,
        "closed": False,
        "closed_at": None,
        "tournaments": [],
    }
    history.setdefault("seasons", []).append(new_season)
    return recalculate_all(history)


def ban_player(history: dict[str, Any], nickname: str, *, banned: bool = True) -> dict[str, Any]:
    """Ban or unban a player and trigger full recalculation from scratch."""
    norm = _norm_nick(nickname)
    current = [_norm_nick(x) for x in history.get("banned_players", []) if x]
    if banned:
        if norm not in current:
            current.append(norm)
    else:
        current = [x for x in current if x != norm]
    history["banned_players"] = current
    return recalculate_all(history)


def add_tournament_to_season(
    history: dict[str, Any],
    tournament: dict[str, Any],
    *,
    season_id: Optional[int] = None,
) -> None:
    """Append or replace a tournament by id inside the target (or active) season."""
    if season_id is None:
        season = get_active_season(history)
    else:
        season = next((s for s in history.get("seasons", []) if int(s["id"]) == int(season_id)), None)
        if season is None:
            raise ValueError(f"Season #{season_id} not found")

    t_list = season.setdefault("tournaments", [])
    t_id = str(tournament["id"]).strip()
    existing_idx = next((i for i, t in enumerate(t_list) if str(t.get("id")) == t_id), None)
    if existing_idx is not None:
        t_list[existing_idx] = tournament
    else:
        t_list.append(tournament)


# ---------------------------------------------------------------------------
# Importers (JSON, CSV, Lichess API, Challonge API)
# ---------------------------------------------------------------------------

def import_json_file(history: dict[str, Any], json_path: Path, season_id: Optional[int] = None) -> int:
    payload = json.loads(json_path.read_text(encoding="utf-8"))
    tournaments = payload if isinstance(payload, list) else payload.get("tournaments", [payload])
    count = 0
    for t in tournaments:
        if "id" not in t or "matches" not in t:
            raise ValueError("Each tournament JSON object must contain 'id' and 'matches'")
        add_tournament_to_season(history, t, season_id=season_id)
        count += 1
    return count


def import_csv_file(history: dict[str, Any], csv_path: Path, season_id: Optional[int] = None) -> int:
    """Import matches from CSV into grouped tournament entries.

    Expected columns:
      tournament_id, tournament_name, date, stage_type, round_name,
      white, black, result, is_forfeit, moves, win_reason,
      is_armageddon, winner_time_sec, placement_white, placement_black
    """
    grouped: dict[str, dict[str, Any]] = {}
    with csv_path.open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        for idx, row in enumerate(reader, start=1):
            t_id = (row.get("tournament_id") or "").strip()
            if not t_id:
                continue
            t = grouped.setdefault(
                t_id,
                {
                    "id": t_id,
                    "name": (row.get("tournament_name") or t_id).strip(),
                    "date": (row.get("date") or _now_iso()).strip(),
                    "matches": [],
                    "placements": {},
                },
            )
            match: dict[str, Any] = {
                "round_name": (row.get("round_name") or f"Тур {idx}").strip(),
                "stage_type": (row.get("stage_type") or "swiss").strip().lower(),
                "white": (row.get("white") or "").strip(),
                "black": (row.get("black") or "").strip(),
                "result": (row.get("result") or "").strip(),
                "is_forfeit": _parse_bool(row.get("is_forfeit")),
            }
            if row.get("date"):
                match["date"] = row["date"].strip()
            if row.get("moves"):
                match["moves"] = int(row["moves"])
            if row.get("win_reason"):
                match["win_reason"] = row["win_reason"].strip()
            if row.get("is_armageddon"):
                match["is_armageddon"] = _parse_bool(row["is_armageddon"])
            if row.get("winner_time_sec"):
                match["winner_time_sec"] = float(row["winner_time_sec"])
            t["matches"].append(match)

            if row.get("placement_white") and match["white"]:
                t["placements"][match["white"]] = int(row["placement_white"])
            if row.get("placement_black") and match["black"]:
                t["placements"][match["black"]] = int(row["placement_black"])

    for t in grouped.values():
        add_tournament_to_season(history, t, season_id=season_id)
    return len(grouped)


def _http_get_text(url: str, headers: Optional[dict[str, str]] = None) -> str:
    req = urllib.request.Request(url, headers=headers or {"User-Agent": "OCTO-ELO-Engine/1.0"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        return resp.read().decode("utf-8")


def fetch_lichess_tournament(
    tournament_id: str,
    *,
    kind: str = "swiss",
    name: Optional[str] = None,
    token: Optional[str] = None,
) -> dict[str, Any]:
    """Fetch a completed Lichess Swiss or Arena tournament via public API (NDJSON)."""
    t_id = tournament_id.strip()
    headers = {"User-Agent": "OCTO-ELO-Engine/1.0"}
    if token:
        headers["Authorization"] = f"Bearer {token}"

    base_kind = "swiss" if kind.lower() == "swiss" else "tournament"
    games_url = f"https://lichess.org/api/{base_kind}/{urllib.parse.quote(t_id)}/games?clocks=true&moves=true"
    results_url = f"https://lichess.org/api/{base_kind}/{urllib.parse.quote(t_id)}/results"

    games_headers = dict(headers)
    games_headers["Accept"] = "application/x-ndjson"
    games_raw = _http_get_text(games_url, headers=games_headers)

    matches: list[dict[str, Any]] = []
    latest_ts = 0
    for idx, line in enumerate(games_raw.splitlines(), start=1):
        line = line.strip()
        if not line:
            continue
        g = json.loads(line)
        players = g.get("players") or {}
        white = ((players.get("white") or {}).get("user") or {}).get("name")
        black = ((players.get("black") or {}).get("user") or {}).get("name")
        if not white or not black:
            continue

        winner = g.get("winner")
        status = str(g.get("status") or "").lower()
        moves_str = str(g.get("moves") or "").strip()
        plies = len(moves_str.split()) if moves_str else 0
        full_moves = (plies + 1) // 2

        if winner == "white":
            result = "1-0"
        elif winner == "black":
            result = "0-1"
        else:
            result = "0.5-0.5"

        is_forfeit = status in {"noStart", "aborted"} or full_moves < MIN_VALID_MOVES

        winner_time_sec: Optional[float] = None
        clocks = g.get("clocks")
        if winner and isinstance(clocks, list) and clocks:
            # Lichess clocks array alternates white, black, white... in centiseconds
            try:
                if winner == "white":
                    idx_c = len(clocks) - 1 if (len(clocks) - 1) % 2 == 0 else len(clocks) - 2
                else:
                    idx_c = len(clocks) - 1 if (len(clocks) - 1) % 2 == 1 else len(clocks) - 2
                if idx_c >= 0:
                    winner_time_sec = round(float(clocks[idx_c]) / 100.0, 1)
            except (TypeError, ValueError):
                winner_time_sec = None

        created_ms = int(g.get("createdAt") or 0)
        if created_ms > latest_ts:
            latest_ts = created_ms
        match_date = (
            datetime.fromtimestamp(created_ms / 1000.0, tz=DEFAULT_TZ).isoformat(timespec="seconds")
            if created_ms
            else _now_iso()
        )
        matches.append(
            {
                "round_name": f"Партия #{idx}",
                "stage_type": "swiss",
                "white": white,
                "black": black,
                "result": result,
                "is_forfeit": is_forfeit,
                "moves": full_moves,
                "win_reason": "mate" if status == "mate" else status,
                "winner_time_sec": winner_time_sec,
                "date": match_date,
                "link": f"https://lichess.org/{g['id']}" if g.get("id") else None,
            }
        )

    placements: dict[str, int] = {}
    try:
        res_headers = dict(headers)
        res_headers["Accept"] = "application/x-ndjson"
        res_raw = _http_get_text(results_url, headers=res_headers)
        for line in res_raw.splitlines():
            line = line.strip()
            if not line:
                continue
            r = json.loads(line)
            uname = r.get("username")
            rank = r.get("rank")
            if uname and rank and int(rank) <= 8:
                placements[str(uname)] = int(rank)
    except urllib.error.HTTPError:
        pass

    t_date = (
        datetime.fromtimestamp(latest_ts / 1000.0, tz=DEFAULT_TZ).isoformat(timespec="seconds")
        if latest_ts
        else _now_iso()
    )
    return {
        "id": f"lichess_{kind}_{t_id}",
        "name": name or f"Lichess {kind.title()} {t_id}",
        "date": t_date,
        "matches": matches,
        "placements": placements,
    }


def fetch_challonge_tournament(
    tournament_slug: str,
    api_key: str,
    *,
    subdomain: Optional[str] = None,
) -> dict[str, Any]:
    """Fetch a completed Challonge tournament via REST API v1."""
    slug = f"{subdomain}-{tournament_slug}" if subdomain else tournament_slug
    params = urllib.parse.urlencode(
        {"api_key": api_key, "include_participants": 1, "include_matches": 1}
    )
    url = f"https://api.challonge.com/v1/tournaments/{urllib.parse.quote(slug)}.json?{params}"
    raw = json.loads(_http_get_text(url))
    t_data = raw["tournament"]

    pid_to_nick: dict[int, str] = {}
    placements: dict[str, int] = {}
    for p_wrap in t_data.get("participants", []):
        p = p_wrap["participant"]
        nick = str(p.get("display_name") or p.get("name") or f"Player_{p['id']}").strip()
        pid_to_nick[int(p["id"])] = nick
        for gid in p.get("group_player_ids") or []:
            pid_to_nick[int(gid)] = nick
        if p.get("final_rank") is not None and int(p["final_rank"]) <= 8:
            placements[nick] = int(p["final_rank"])

    has_groups = any(m["match"].get("group_id") is not None for m in t_data.get("matches", []))
    t_type = str(t_data.get("tournament_type") or "").lower()

    raw_matches = [m["match"] for m in t_data.get("matches", []) if m["match"].get("state") == "complete"]
    raw_matches.sort(
        key=lambda m: (
            0 if (m.get("group_id") is not None or (not has_groups and t_type == "swiss")) else 1,
            str(m.get("completed_at") or m.get("updated_at") or ""),
            abs(int(m.get("round") or 0)),
            int(m.get("id") or 0),
        )
    )

    matches: list[dict[str, Any]] = []
    for m in raw_matches:
        p1 = m.get("player1_id")
        p2 = m.get("player2_id")
        if p1 is None or p2 is None:
            continue
        w_nick = pid_to_nick.get(int(p1))
        b_nick = pid_to_nick.get(int(p2))
        if not w_nick or not b_nick:
            continue
        winner_id = m.get("winner_id")
        if winner_id is None:
            res = "0.5-0.5"
        elif int(winner_id) == int(p1) or pid_to_nick.get(int(winner_id)) == w_nick:
            res = "1-0"
        elif int(winner_id) == int(p2) or pid_to_nick.get(int(winner_id)) == b_nick:
            res = "0-1"
        else:
            continue

        is_group = m.get("group_id") is not None or (not has_groups and t_type == "swiss")
        stage_type = "swiss" if is_group else "playoff"
        r_num = int(m.get("round") or 0)
        round_name = f"Тур {r_num}" if is_group else ("Матч за 3 место" if r_num == 0 else f"Плей-офф R{r_num}")
        matches.append(
            {
                "round_name": round_name,
                "stage_type": stage_type,
                "white": w_nick,
                "black": b_nick,
                "result": res,
                "is_forfeit": bool(m.get("forfeited", False)),
                "date": str(m.get("completed_at") or m.get("updated_at") or _now_iso()),
            }
        )

    return {
        "id": f"challonge_{slug}",
        "name": str(t_data.get("name") or slug),
        "date": str(t_data.get("completed_at") or t_data.get("updated_at") or _now_iso()),
        "matches": matches,
        "placements": placements,
    }


def import_bot_db(
    history: dict[str, Any],
    db_path: Path,
    *,
    season_id: Optional[int] = None,
    apply_bounty: bool = False,
) -> int:
    """Import tournaments, matches, and placements directly from octochess-bot SQLite DB."""
    if not db_path.exists():
        raise FileNotFoundError(f"Database not found: {db_path}")
    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    try:
        # Sync banned players
        for row in conn.execute("SELECT nickname FROM elo_players WHERE is_banned = 1"):
            nick = _norm_nick(str(row["nickname"]))
            if nick and nick not in [_norm_nick(x) for x in history.get("banned_players", [])]:
                history.setdefault("banned_players", []).append(nick)

        # Sync aliases
        for row in conn.execute(
            "SELECT pa.alias_lower, ep.nickname FROM player_aliases pa JOIN elo_players ep ON ep.id = pa.player_id"
        ):
            history.setdefault("aliases", {})[str(row["alias_lower"])] = str(row["nickname"])

        count = 0
        for t in conn.execute("SELECT * FROM elo_tournaments ORDER BY COALESCE(finished_at, created_at) ASC"):
            t_id = str(t["id"])
            t_ts = float(t["finished_at"] or t["created_at"] or datetime.now(DEFAULT_TZ).timestamp())
            t_date = datetime.fromtimestamp(t_ts, tz=DEFAULT_TZ).isoformat(timespec="seconds")

            matches: list[dict[str, Any]] = []
            placements: dict[str, int] = {}
            for r in conn.execute(
                """
                SELECT rh.*, w.nickname AS white_nick, b.nickname AS black_nick
                FROM rating_history rh
                LEFT JOIN elo_players w ON w.id = rh.white_id
                LEFT JOIN elo_players b ON b.id = rh.black_id
                WHERE rh.tournament_id = ?
                ORDER BY CASE WHEN rh.entry_type = 'match' THEN 0 ELSE 1 END ASC, rh.match_order ASC, rh.id ASC
                """,
                (t_id,),
            ):
                if r["entry_type"] == "bonus":
                    if r["white_nick"] and r["placement"]:
                        placements[str(r["white_nick"])] = int(r["placement"])
                else:
                    m_date = datetime.fromtimestamp(float(r["created_at"]), tz=DEFAULT_TZ).isoformat(timespec="seconds")
                    matches.append(
                        {
                            "round_name": str(r["round_name"] or ""),
                            "stage_type": str(r["stage_type"] or "swiss"),
                            "white": str(r["white_nick"]),
                            "black": str(r["black_nick"]),
                            "result": str(r["result"]),
                            "is_forfeit": bool(r["is_forfeit"]),
                            "date": m_date,
                        }
                    )

            add_tournament_to_season(
                history,
                {
                    "id": t_id,
                    "name": str(t["name"]),
                    "date": t_date,
                    "apply_bounty": apply_bounty,
                    "matches": matches,
                    "placements": placements,
                },
                season_id=season_id,
            )
            count += 1
        history["is_demo"] = False
        return count
    finally:
        conn.close()


# ---------------------------------------------------------------------------
# GitHub REST API Publisher (zero-backend auto-update)
# ---------------------------------------------------------------------------

def push_file_to_github(
    local_path: Path,
    *,
    repo: Optional[str] = None,
    repo_path: Optional[str] = None,
    branch: Optional[str] = None,
    token: Optional[str] = None,
    commit_message: Optional[str] = None,
) -> dict[str, Any]:
    """Push a local JSON file directly to GitHub via Contents API.

    Reads GITHUB_TOKEN, GITHUB_REPO (e.g. 'owner/octo-elo'), and GITHUB_BRANCH
    (default 'main') from environment if arguments are omitted.
    """
    gh_token = token or os.environ.get("GITHUB_TOKEN")
    gh_repo = repo or os.environ.get("GITHUB_REPO")
    gh_branch = branch or os.environ.get("GITHUB_BRANCH", "main")
    gh_path = repo_path or f"data/{local_path.name}"

    if not gh_token:
        raise RuntimeError("GITHUB_TOKEN is not set. Save locally and run `git push`, or set GITHUB_TOKEN.")
    if not gh_repo:
        raise RuntimeError("GITHUB_REPO is not set (expected format: 'username/repo').")

    api_url = f"https://api.github.com/repos/{gh_repo}/contents/{gh_path}"
    headers = {
        "Authorization": f"Bearer {gh_token}",
        "Accept": "application/vnd.github+json",
        "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "OCTO-ELO-Engine/1.0",
    }

    sha: Optional[str] = None
    try:
        get_req = urllib.request.Request(f"{api_url}?ref={urllib.parse.quote(gh_branch)}", headers=headers)
        with urllib.request.urlopen(get_req, timeout=20) as resp:
            meta = json.loads(resp.read().decode("utf-8"))
            sha = meta.get("sha")
    except urllib.error.HTTPError as exc:
        if exc.code != 404:
            raise

    content_b64 = base64.b64encode(local_path.read_bytes()).decode("ascii")
    payload: dict[str, Any] = {
        "message": commit_message or f"Update {gh_path} via OCTO ELO engine",
        "content": content_b64,
        "branch": gh_branch,
    }
    if sha:
        payload["sha"] = sha

    put_req = urllib.request.Request(
        api_url,
        data=json.dumps(payload).encode("utf-8"),
        headers={**headers, "Content-Type": "application/json"},
        method="PUT",
    )
    with urllib.request.urlopen(put_req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


# ---------------------------------------------------------------------------
# Demo Dataset Builder
# ---------------------------------------------------------------------------

def build_demo_history() -> dict[str, Any]:
    """Generate realistic demo seasons/tournaments inspired by OCTOCHESS."""
    return {
        "schema_version": 1,
        "is_demo": True,
        "club": {
            "name": "OCTOCHESS",
            "telegram": "https://t.me/octochess",
            "subtitle": "Официальный рейтинг клуба",
        },
        "banned_players": [],
        "aliases": {
            "gleban791": "glebab701_YT",
        },
        "seasons": [
            {
                "id": 0,
                "name": "Сезон #0: Осень 2026 (Архив)",
                "start_date": "2026-09-01T00:00:00+05:00",
                "end_date": "2026-11-30T23:59:59+05:00",
                "closed": True,
                "closed_at": "2026-11-30T23:59:59+05:00",
                "tournaments": [
                    {
                        "id": "demo_s0_t1",
                        "name": "OCTO Autumn Cup #1 (Demo)",
                        "date": "2026-10-18T20:00:00+05:00",
                        "matches": [
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "AKopyl", "result": "1-0", "moves": 28, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "glebab701_YT", "black": "siddjk", "result": "1-0", "moves": 34, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Akim764_764", "black": "caped-crusader1939", "result": "1-0", "moves": 22, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ArsenBalbes", "black": "DEXERTI", "result": "1-0", "moves": 11, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "MiMiKri1432", "black": "N31L_69", "result": "1-0", "moves": 31, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "yurina_yuri", "black": "Kira_Blitz", "result": "1-0", "moves": 27, "win_reason": "timeout"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "glebab701_YT", "result": "1-0", "moves": 42, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Akim764_764", "black": "ArsenBalbes", "result": "1-0", "moves": 16, "win_reason": "mate"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "MiMiKri1432", "black": "yurina_yuri", "result": "1-0", "moves": 25, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "siddjk", "black": "AKopyl", "result": "1-0", "moves": 38, "win_reason": "resign"},
                            {"round_name": "Полуфинал", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "MiMiKri1432", "result": "1-0", "moves": 44, "win_reason": "resign"},
                            {"round_name": "Полуфинал", "stage_type": "playoff", "white": "Akim764_764", "black": "glebab701_YT", "result": "0-1", "moves": 51, "win_reason": "armageddon", "is_armageddon": True, "winner_time_sec": 3.4},
                            {"round_name": "Финал", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "glebab701_YT", "result": "1-0", "moves": 39, "win_reason": "mate"},
                        ],
                        "placements": {
                            "Jane_Mental1st": 1,
                            "glebab701_YT": 2,
                            "Akim764_764": 3,
                            "MiMiKri1432": 4,
                            "ArsenBalbes": 5,
                            "yurina_yuri": 6,
                            "siddjk": 7,
                            "AKopyl": 8,
                        },
                    },
                    {
                        "id": "demo_s0_t2",
                        "name": "OCTO Autumn Finale (Demo)",
                        "date": "2026-11-22T20:00:00+05:00",
                        "matches": [
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Akim764_764", "black": "Jane_Mental1st", "result": "1-0", "moves": 36, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "glebab701_YT", "black": "ArsenBalbes", "result": "1-0", "moves": 29, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "MiMiKri1432", "black": "yurina_yuri", "result": "0.5-0.5", "moves": 64},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "yurina_yuri", "result": "1-0", "moves": 33, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Akim764_764", "black": "glebab701_YT", "result": "0-1", "moves": 40, "win_reason": "resign"},
                            {"round_name": "Финал", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "glebab701_YT", "result": "1-0", "moves": 47, "win_reason": "timeout", "winner_time_sec": 6.2},
                        ],
                        "placements": {
                            "Jane_Mental1st": 1,
                            "glebab701_YT": 2,
                            "Akim764_764": 3,
                            "MiMiKri1432": 4,
                            "yurina_yuri": 5,
                            "ArsenBalbes": 6,
                        },
                    },
                ],
            },
            {
                "id": 1,
                "name": "Сезон #1: Зима 2026–2027",
                "start_date": "2026-12-01T00:00:00+05:00",
                "end_date": "2027-02-28T23:59:59+05:00",
                "closed": False,
                "closed_at": None,
                "tournaments": [
                    {
                        "id": "demo_s1_t1",
                        "name": "OCTO Winter Kickoff #1 (Demo)",
                        "date": "2026-12-02T19:00:00+05:00",
                        "matches": [
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "caped-crusader1939", "result": "1-0", "moves": 19, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "glebab701_YT", "black": "N31L_69", "result": "1-0", "moves": 24, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Akim764_764", "black": "DEXERTI", "result": "1-0", "moves": 21, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "MiMiKri1432", "black": "siddjk", "result": "1-0", "moves": 26, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ArsenBalbes", "black": "AKopyl", "result": "1-0", "moves": 30, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "yurina_yuri", "black": "Kira_Blitz", "result": "1-0", "moves": 35, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ShadowKnightKZ", "black": "Almaty_Gambit", "result": "1-0", "moves": 28, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "QazaqFork", "black": "RookRoll_99", "result": "0.5-0.5", "moves": 58},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "MiMiKri1432", "result": "1-0", "moves": 32, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "glebab701_YT", "black": "Akim764_764", "result": "1-0", "moves": 37, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "ArsenBalbes", "black": "yurina_yuri", "result": "1-0", "moves": 23, "win_reason": "mate"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "ShadowKnightKZ", "black": "QazaqFork", "result": "1-0", "moves": 31, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "siddjk", "black": "DEXERTI", "result": "1-0", "moves": 29, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "AKopyl", "black": "caped-crusader1939", "result": "1-0", "moves": 41, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "N31L_69", "black": "RookRoll_99", "result": "0-1", "moves": 27, "win_reason": "mate"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Kira_Blitz", "black": "Almaty_Gambit", "result": "1-0", "moves": 20, "win_reason": "mate"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "glebab701_YT", "result": "1-0", "moves": 43, "win_reason": "resign"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "ArsenBalbes", "black": "ShadowKnightKZ", "result": "1-0", "moves": 25, "win_reason": "resign"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "Akim764_764", "black": "siddjk", "result": "1-0", "moves": 18, "win_reason": "mate"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "MiMiKri1432", "black": "AKopyl", "result": "1-0", "moves": 33, "win_reason": "resign"},
                            {"round_name": "1/2 финала", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "ArsenBalbes", "result": "1-0", "moves": 38, "win_reason": "resign"},
                            {"round_name": "1/2 финала", "stage_type": "playoff", "white": "glebab701_YT", "black": "Akim764_764", "result": "1-0", "moves": 44, "win_reason": "timeout", "winner_time_sec": 7.5},
                            {"round_name": "Финал", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "glebab701_YT", "result": "1-0", "moves": 49, "win_reason": "resign"},
                        ],
                        "placements": {
                            "Jane_Mental1st": 1,
                            "glebab701_YT": 2,
                            "ArsenBalbes": 3,
                            "Akim764_764": 4,
                            "MiMiKri1432": 5,
                            "ShadowKnightKZ": 6,
                            "siddjk": 7,
                            "yurina_yuri": 8,
                        },
                    },
                    {
                        "id": "demo_s1_t2",
                        "name": "OCTO Blitz Arena #2 (Demo)",
                        "date": "2026-12-06T19:00:00+05:00",
                        "matches": [
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "siddjk", "result": "1-0", "moves": 22, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "glebab701_YT", "black": "yurina_yuri", "result": "1-0", "moves": 31, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ArsenBalbes", "black": "caped-crusader1939", "result": "1-0", "moves": 9, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Akim764_764", "black": "MiMiKri1432", "result": "0-1", "moves": 36, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ShadowKnightKZ", "black": "RookRoll_99", "result": "1-0", "moves": 24, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Kira_Blitz", "black": "N31L_69", "result": "1-0", "moves": 17, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "QazaqFork", "black": "DEXERTI", "result": "1-0", "moves": 28, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Almaty_Gambit", "black": "AKopyl", "result": "0-1", "moves": 34, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Akim764_764", "black": "Jane_Mental1st", "result": "0-1", "moves": 51, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "MiMiKri1432", "black": "glebab701_YT", "result": "1-0", "moves": 27, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "ArsenBalbes", "black": "ShadowKnightKZ", "result": "0.5-0.5", "moves": 62},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Kira_Blitz", "black": "QazaqFork", "result": "1-0", "moves": 29, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "yurina_yuri", "black": "AKopyl", "result": "1-0", "moves": 40, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "siddjk", "black": "RookRoll_99", "result": "0-1", "moves": 32, "win_reason": "mate"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "MiMiKri1432", "result": "1-0", "moves": 35, "win_reason": "resign"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "glebab701_YT", "black": "Kira_Blitz", "result": "1-0", "moves": 26, "win_reason": "resign"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "ArsenBalbes", "black": "Akim764_764", "result": "0-1", "moves": 16, "win_reason": "mate"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "yurina_yuri", "black": "DEXERTI", "result": "1-0", "moves": 1, "is_forfeit": True, "win_reason": "no_show"},
                            {"round_name": "Финал", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "MiMiKri1432", "result": "1-0", "moves": 41, "win_reason": "resign"},
                        ],
                        "placements": {
                            "Jane_Mental1st": 1,
                            "MiMiKri1432": 2,
                            "glebab701_YT": 3,
                            "Akim764_764": 4,
                            "ArsenBalbes": 5,
                            "Kira_Blitz": 6,
                            "ShadowKnightKZ": 7,
                            "yurina_yuri": 8,
                        },
                    },
                    {
                        "id": "demo_s1_t3",
                        "name": "OCTO Weekend Swiss #3 (Demo)",
                        "date": "2026-12-10T19:00:00+05:00",
                        "matches": [
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "yurina_yuri", "result": "0.5-0.5", "moves": 106, "winner_time_sec": 4.0},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "glebab701_YT", "black": "ShadowKnightKZ", "result": "1-0", "moves": 33, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "MiMiKri1432", "black": "ArsenBalbes", "result": "0-1", "moves": 29, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Akim764_764", "black": "Kira_Blitz", "result": "1-0", "moves": 24, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "AKopyl", "black": "siddjk", "result": "1-0", "moves": 38, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "QazaqFork", "black": "caped-crusader1939", "result": "1-0", "moves": 21, "win_reason": "mate"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "glebab701_YT", "black": "Jane_Mental1st", "result": "1-0", "moves": 44, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Akim764_764", "black": "ArsenBalbes", "result": "1-0", "moves": 35, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "MiMiKri1432", "black": "QazaqFork", "result": "1-0", "moves": 22, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "yurina_yuri", "black": "RookRoll_99", "result": "1-0", "moves": 31, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "ShadowKnightKZ", "black": "AKopyl", "result": "1-0", "moves": 27, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Almaty_Gambit", "black": "DEXERTI", "result": "1-0", "moves": 30, "win_reason": "resign"},
                            {"round_name": "1/2 финала", "stage_type": "playoff", "white": "glebab701_YT", "black": "Akim764_764", "result": "1-0", "moves": 48, "win_reason": "resign"},
                            {"round_name": "1/2 финала", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "MiMiKri1432", "result": "1-0", "moves": 39, "win_reason": "resign"},
                            {"round_name": "Финал", "stage_type": "playoff", "white": "glebab701_YT", "black": "Jane_Mental1st", "result": "1-0", "moves": 53, "win_reason": "armageddon", "is_armageddon": True, "winner_time_sec": 2.8},
                        ],
                        "placements": {
                            "glebab701_YT": 1,
                            "Jane_Mental1st": 2,
                            "Akim764_764": 3,
                            "MiMiKri1432": 4,
                            "ArsenBalbes": 5,
                            "yurina_yuri": 6,
                            "ShadowKnightKZ": 7,
                            "QazaqFork": 8,
                        },
                    },
                    {
                        "id": "demo_s1_t4",
                        "name": "OCTO Night Rapid #4 (Demo)",
                        "date": "2026-12-13T20:00:00+05:00",
                        "matches": [
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Akim764_764", "black": "QazaqFork", "result": "1-0", "moves": 25, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "glebab701_YT", "black": "AKopyl", "result": "1-0", "moves": 28, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "Kira_Blitz", "result": "1-0", "moves": 32, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ArsenBalbes", "black": "RookRoll_99", "result": "1-0", "moves": 20, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "MiMiKri1432", "black": "Almaty_Gambit", "result": "1-0", "moves": 26, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "yurina_yuri", "black": "N31L_69", "result": "1-0", "moves": 29, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Akim764_764", "black": "glebab701_YT", "result": "1-0", "moves": 37, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "ArsenBalbes", "result": "1-0", "moves": 31, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "MiMiKri1432", "black": "yurina_yuri", "result": "1-0", "moves": 34, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "ShadowKnightKZ", "black": "siddjk", "result": "1-0", "moves": 23, "win_reason": "mate"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "caped-crusader1939", "black": "DEXERTI", "result": "0-1", "moves": 18, "win_reason": "resign"},
                            {"round_name": "Финал", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "Akim764_764", "result": "1-0", "moves": 42, "win_reason": "resign"},
                        ],
                        "placements": {
                            "Jane_Mental1st": 1,
                            "Akim764_764": 2,
                            "glebab701_YT": 3,
                            "MiMiKri1432": 4,
                            "ArsenBalbes": 5,
                            "ShadowKnightKZ": 6,
                            "yurina_yuri": 7,
                            "DEXERTI": 8,
                        },
                    },
                    {
                        "id": "demo_s1_t5",
                        "name": "OCTO Championship Qualifier #5 (Demo)",
                        "date": "2026-12-16T20:00:00+05:00",
                        "matches": [
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "ShadowKnightKZ", "result": "1-0", "moves": 30, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "glebab701_YT", "black": "DEXERTI", "result": "1-0", "moves": 19, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Akim764_764", "black": "Almaty_Gambit", "result": "1-0", "moves": 22, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "MiMiKri1432", "black": "RookRoll_99", "result": "1-0", "moves": 27, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ArsenBalbes", "black": "Kira_Blitz", "result": "1-0", "moves": 33, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "yurina_yuri", "black": "siddjk", "result": "0.5-0.5", "moves": 54},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "ArsenBalbes", "black": "glebab701_YT", "result": "1-0", "moves": 38, "win_reason": "timeout", "winner_time_sec": 5.1},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "Akim764_764", "result": "1-0", "moves": 41, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "MiMiKri1432", "black": "AKopyl", "result": "1-0", "moves": 24, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "QazaqFork", "black": "N31L_69", "result": "1-0", "moves": 26, "win_reason": "resign"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "MiMiKri1432", "result": "0-1", "moves": 47, "win_reason": "resign"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "Akim764_764", "black": "siddjk", "result": "1-0", "moves": 29, "win_reason": "resign"},
                            {"round_name": "Тур 3", "stage_type": "swiss", "white": "ArsenBalbes", "black": "yurina_yuri", "result": "1-0", "moves": 1, "is_forfeit": True, "win_reason": "forfeit"},
                            {"round_name": "1/2 финала", "stage_type": "playoff", "white": "MiMiKri1432", "black": "Akim764_764", "result": "1-0", "moves": 40, "win_reason": "resign"},
                            {"round_name": "1/2 финала", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "ArsenBalbes", "result": "1-0", "moves": 34, "win_reason": "resign"},
                            {"round_name": "Финал", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "MiMiKri1432", "result": "1-0", "moves": 46, "win_reason": "resign"},
                        ],
                        "placements": {
                            "Jane_Mental1st": 1,
                            "MiMiKri1432": 2,
                            "Akim764_764": 3,
                            "ArsenBalbes": 4,
                            "glebab701_YT": 5,
                            "QazaqFork": 6,
                            "AKopyl": 7,
                            "yurina_yuri": 8,
                        },
                    },
                    {
                        "id": "demo_s1_t6",
                        "name": "OCTO Winter Masters #6 (Demo)",
                        "date": "2026-12-19T20:00:00+05:00",
                        "matches": [
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "AKopyl", "result": "1-0", "moves": 23, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "glebab701_YT", "black": "QazaqFork", "result": "1-0", "moves": 31, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "Akim764_764", "black": "N31L_69", "result": "1-0", "moves": 20, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "MiMiKri1432", "black": "Kira_Blitz", "result": "1-0", "moves": 28, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ArsenBalbes", "black": "DEXERTI", "result": "1-0", "moves": 22, "win_reason": "mate"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "yurina_yuri", "black": "caped-crusader1939", "result": "1-0", "moves": 36, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "ShadowKnightKZ", "black": "Almaty_Gambit", "result": "1-0", "moves": 27, "win_reason": "resign"},
                            {"round_name": "Тур 1", "stage_type": "swiss", "white": "siddjk", "black": "RookRoll_99", "result": "1-0", "moves": 39, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Jane_Mental1st", "black": "ArsenBalbes", "result": "1-0", "moves": 36, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "glebab701_YT", "black": "MiMiKri1432", "result": "1-0", "moves": 42, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "Akim764_764", "black": "ShadowKnightKZ", "result": "1-0", "moves": 29, "win_reason": "resign"},
                            {"round_name": "Тур 2", "stage_type": "swiss", "white": "yurina_yuri", "black": "siddjk", "result": "1-0", "moves": 33, "win_reason": "resign"},
                            {"round_name": "1/4 финала", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "yurina_yuri", "result": "1-0", "moves": 30, "win_reason": "resign"},
                            {"round_name": "1/4 финала", "stage_type": "playoff", "white": "glebab701_YT", "black": "ShadowKnightKZ", "result": "1-0", "moves": 35, "win_reason": "resign"},
                            {"round_name": "1/4 финала", "stage_type": "playoff", "white": "Akim764_764", "black": "ArsenBalbes", "result": "0-1", "moves": 48, "win_reason": "armageddon", "is_armageddon": True, "winner_time_sec": 4.9},
                            {"round_name": "1/4 финала", "stage_type": "playoff", "white": "MiMiKri1432", "black": "siddjk", "result": "1-0", "moves": 26, "win_reason": "resign"},
                            {"round_name": "1/2 финала", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "MiMiKri1432", "result": "1-0", "moves": 44, "win_reason": "resign"},
                            {"round_name": "1/2 финала", "stage_type": "playoff", "white": "glebab701_YT", "black": "ArsenBalbes", "result": "1-0", "moves": 38, "win_reason": "resign"},
                            {"round_name": "Финал", "stage_type": "playoff", "white": "Jane_Mental1st", "black": "glebab701_YT", "result": "1-0", "moves": 50, "win_reason": "timeout", "winner_time_sec": 6.4},
                        ],
                        "placements": {
                            "Jane_Mental1st": 1,
                            "glebab701_YT": 2,
                            "MiMiKri1432": 3,
                            "ArsenBalbes": 4,
                            "Akim764_764": 5,
                            "yurina_yuri": 6,
                            "ShadowKnightKZ": 7,
                            "siddjk": 8,
                        },
                    },
                ],
            },
        ],
    }


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def _maybe_push(state_path: Path, should_push: bool, message: str) -> None:
    auto = os.environ.get("AUTO_PUSH", "").strip().lower() in {"1", "true", "yes"}
    if not (should_push or (auto and os.environ.get("GITHUB_TOKEN") and os.environ.get("GITHUB_REPO"))):
        return
    res = push_file_to_github(state_path, commit_message=message)
    commit_url = (res.get("commit") or {}).get("html_url", "")
    print(f"Pushed {state_path.name} to GitHub: {commit_url}")


def main(argv: Optional[list[str]] = None) -> int:
    parser = argparse.ArgumentParser(description="OCTO ELO rating engine CLI")
    parser.add_argument("--history", type=Path, default=DEFAULT_HISTORY_PATH, help="Path to history.json")
    parser.add_argument("--out", type=Path, default=DEFAULT_STATE_PATH, help="Path to output elo_state.json")
    parser.add_argument("--push", action="store_true", help="Push updated elo_state.json via GitHub API")

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("seed-demo", help="Generate demo history.json and calculate elo_state.json")
    sub.add_parser("recalculate", help="Fully recalculate elo_state.json from history.json")

    p_json = sub.add_parser("import-json", help="Import tournament(s) from a JSON file")
    p_json.add_argument("file", type=Path)
    p_json.add_argument("--season-id", type=int, default=None)

    p_csv = sub.add_parser("import-csv", help="Import tournament matches from a CSV file")
    p_csv.add_argument("file", type=Path)
    p_csv.add_argument("--season-id", type=int, default=None)

    p_bot = sub.add_parser("import-bot-db", help="Import tournaments from octochess-bot SQLite DB")
    p_bot.add_argument("db_path", type=Path)
    p_bot.add_argument("--season-id", type=int, default=None)
    p_bot.add_argument("--with-bounty", action="store_true", help="Apply +10 King Slayer bounty to imported tournaments")
    p_bot.add_argument("--replace-season", action="store_true", help="Clear existing tournaments in target season before importing")

    p_lic = sub.add_parser("import-lichess", help="Import a Swiss or Arena tournament from Lichess API")
    p_lic.add_argument("tournament_id", type=str)
    p_lic.add_argument("--kind", choices=["swiss", "arena"], default="swiss")
    p_lic.add_argument("--name", type=str, default=None)
    p_lic.add_argument("--season-id", type=int, default=None)

    p_chal = sub.add_parser("import-challonge", help="Import a tournament from Challonge API v1")
    p_chal.add_argument("slug", type=str)
    p_chal.add_argument("--api-key", type=str, default=None)
    p_chal.add_argument("--subdomain", type=str, default=None)
    p_chal.add_argument("--season-id", type=int, default=None)

    p_match = sub.add_parser("add-match", help="Quickly add a single match to a tournament")
    p_match.add_argument("--tournament-id", required=True)
    p_match.add_argument("--tournament-name", default=None)
    p_match.add_argument("--round", default="Тур 1")
    p_match.add_argument("--stage", default="swiss")
    p_match.add_argument("--white", required=True)
    p_match.add_argument("--black", required=True)
    p_match.add_argument("--result", required=True, help="1-0, 0-1, or 0.5-0.5")
    p_match.add_argument("--moves", type=int, default=None)
    p_match.add_argument("--win-reason", default=None)
    p_match.add_argument("--forfeit", action="store_true")
    p_match.add_argument("--armageddon", action="store_true")
    p_match.add_argument("--winner-time", type=float, default=None)

    p_ban = sub.add_parser("ban", help="Ban a player (excludes their games & recalculates all)")
    p_ban.add_argument("nickname")

    p_unban = sub.add_parser("unban", help="Unban a player & recalculate all")
    p_unban.add_argument("nickname")

    p_close = sub.add_parser("close-season", help="Close active season, archive TOP-3, reset all ELO to 1000")
    p_close.add_argument("--next-name", type=str, default=None)
    p_close.add_argument("--next-start", type=str, default=None)
    p_close.add_argument("--next-end", type=str, default=None)

    sub.add_parser("push", help="Push current elo_state.json to GitHub API")

    args = parser.parse_args(argv)

    if args.command == "push":
        if not args.out.exists():
            print(f"Error: {args.out} does not exist.", file=sys.stderr)
            return 1
        res = push_file_to_github(args.out)
        print("Pushed:", (res.get("commit") or {}).get("html_url", "OK"))
        return 0

    if args.command == "seed-demo":
        history = build_demo_history()
        save_history(history, args.history)
        state = recalculate_all(history)
        save_state(state, args.out)
        print(
            f"Demo ready: {state['stats']['total_players']} players, "
            f"{state['stats']['total_rated_matches']} rated matches, "
            f"{len(state['seasons_history'])} archived seasons."
        )
        _maybe_push(args.out, args.push, "Seed OCTO ELO demo state")
        return 0

    history = load_history(args.history)

    if args.command == "recalculate":
        state = recalculate_all(history)
        save_state(state, args.out)
        print(f"Recalculated {state['stats']['total_players']} players / {state['stats']['total_rated_matches']} matches.")
        _maybe_push(args.out, args.push, "Recalculate OCTO ELO state")
        return 0

    if args.command == "import-json":
        n = import_json_file(history, args.file, season_id=args.season_id)
        save_history(history, args.history)
        state = recalculate_all(history)
        save_state(state, args.out)
        print(f"Imported {n} tournament(s) from JSON -> updated {args.out}")
        _maybe_push(args.out, args.push, f"Import {args.file.name} into OCTO ELO")
        return 0

    if args.command == "import-csv":
        n = import_csv_file(history, args.file, season_id=args.season_id)
        save_history(history, args.history)
        state = recalculate_all(history)
        save_state(state, args.out)
        print(f"Imported {n} tournament(s) from CSV -> updated {args.out}")
        _maybe_push(args.out, args.push, f"Import {args.file.name} into OCTO ELO")
        return 0

    if args.command == "import-bot-db":
        if args.replace_season:
            # Reset to clean Season #1 with real data only
            history["seasons"] = [
                {
                    "id": 1,
                    "name": "Сезон #1: Зима 2026–2027",
                    "start_date": "2026-12-01T00:00:00+05:00",
                    "end_date": "2027-02-28T23:59:59+05:00",
                    "closed": False,
                    "closed_at": None,
                    "tournaments": [],
                }
            ]
            history["banned_players"] = []
            history["aliases"] = {}
        n = import_bot_db(history, args.db_path, season_id=args.season_id, apply_bounty=args.with_bounty)
        save_history(history, args.history)
        state = recalculate_all(history)
        save_state(state, args.out)
        print(f"Imported {n} tournament(s) from bot DB -> {state['stats']['total_players']} players, {state['stats']['total_rated_matches']} rated matches.")
        _maybe_push(args.out, args.push, f"Sync OCTO ELO from bot DB")
        return 0

    if args.command == "import-lichess":
        t = fetch_lichess_tournament(
            args.tournament_id,
            kind=args.kind,
            name=args.name,
            token=os.environ.get("LICHESS_TOKEN"),
        )
        add_tournament_to_season(history, t, season_id=args.season_id)
        save_history(history, args.history)
        state = recalculate_all(history)
        save_state(state, args.out)
        print(f"Imported Lichess tournament '{t['name']}' ({len(t['matches'])} matches).")
        _maybe_push(args.out, args.push, f"Import Lichess {args.tournament_id}")
        return 0

    if args.command == "import-challonge":
        api_key = args.api_key or os.environ.get("CHALLONGE_API_KEY")
        if not api_key:
            print("Error: provide --api-key or set CHALLONGE_API_KEY.", file=sys.stderr)
            return 1
        t = fetch_challonge_tournament(args.slug, api_key, subdomain=args.subdomain)
        add_tournament_to_season(history, t, season_id=args.season_id)
        save_history(history, args.history)
        state = recalculate_all(history)
        save_state(state, args.out)
        print(f"Imported Challonge tournament '{t['name']}' ({len(t['matches'])} matches).")
        _maybe_push(args.out, args.push, f"Import Challonge {args.slug}")
        return 0

    if args.command == "add-match":
        season = get_active_season(history)
        t_list = season.setdefault("tournaments", [])
        target = next((t for t in t_list if str(t.get("id")) == args.tournament_id), None)
        if target is None:
            target = {
                "id": args.tournament_id,
                "name": args.tournament_name or args.tournament_id,
                "date": _now_iso(),
                "matches": [],
                "placements": {},
            }
            t_list.append(target)
        m: dict[str, Any] = {
            "round_name": args.round,
            "stage_type": args.stage,
            "white": args.white,
            "black": args.black,
            "result": args.result,
            "is_forfeit": args.forfeit,
            "date": _now_iso(),
        }
        if args.moves is not None:
            m["moves"] = args.moves
        if args.win_reason:
            m["win_reason"] = args.win_reason
        if args.armageddon:
            m["is_armageddon"] = True
        if args.winner_time is not None:
            m["winner_time_sec"] = args.winner_time
        target["matches"].append(m)
        save_history(history, args.history)
        state = recalculate_all(history)
        save_state(state, args.out)
        print(f"Added match {args.white} vs {args.black} ({args.result}) to {target['name']}.")
        _maybe_push(args.out, args.push, f"Add match {args.white} vs {args.black}")
        return 0

    if args.command in {"ban", "unban"}:
        is_ban = args.command == "ban"
        state = ban_player(history, args.nickname, banned=is_ban)
        save_history(history, args.history)
        save_state(state, args.out)
        action_word = "Banned" if is_ban else "Unbanned"
        print(f"{action_word} {args.nickname}. Recalculated {state['stats']['total_players']} players.")
        _maybe_push(args.out, args.push, f"{action_word} {args.nickname} and recalculated ELO")
        return 0

    if args.command == "close-season":
        state = close_season(
            history,
            next_season_name=args.next_name,
            next_start_date=args.next_start,
            next_end_date=args.next_end,
        )
        save_history(history, args.history)
        save_state(state, args.out)
        print(f"Season closed! New active season: {state['current_season']['name']}. All players reset to 1000.")
        _maybe_push(args.out, args.push, f"Close season -> {state['current_season']['name']}")
        return 0

    return 1


if __name__ == "__main__":
    raise SystemExit(main())
