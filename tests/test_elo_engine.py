"""Unit tests for OCTO ELO calculation engine."""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

import elo_engine as ee


def _base_history(tournaments):
    return {
        "schema_version": 1,
        "club": {"name": "OCTOCHESS"},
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
                "tournaments": tournaments,
            }
        ],
    }


def test_fide_expected_and_delta():
    # Equal players in calibration (K=40)
    dw, db, kw, kb, ew, eb = ee.compute_match_deltas(1000, 1000, 0, 0, "1-0", "swiss")
    assert (dw, db, kw, kb) == (20, -20, 40, 40)
    assert ew == 0.5 and eb == 0.5

    # Floor clamping at 800
    dw, db, kw, kb, _, _ = ee.compute_match_deltas(805, 805, 12, 12, "1-0", "swiss")
    assert kw == 24 and kb == 24
    assert 805 + db == 800
    assert db == -5


def test_dynamic_k_factors():
    assert ee.get_k_factor(0, "swiss") == 40
    assert ee.get_k_factor(9, "playoff") == 40
    assert ee.get_k_factor(10, "swiss") == 24
    assert ee.get_k_factor(10, "group") == 24
    assert ee.get_k_factor(10, "playoff") == 32
    assert ee.get_k_factor(15, "1/4") == 32
    assert ee.get_k_factor(15, "Финал") == 32


def test_forfeit_and_short_games_ignored():
    h = _base_history(
        [
            {
                "id": "t1",
                "name": "Cup",
                "date": "2026-12-05T18:00:00+05:00",
                "matches": [
                    {"white": "A", "black": "B", "result": "1-0", "is_forfeit": True},
                    {"white": "A", "black": "B", "result": "1-0", "moves": 1},
                    {"white": "A", "black": "B", "result": "1-0", "moves": 25},
                ],
                "placements": {},
            }
        ]
    )
    state = ee.recalculate_all(h)
    by_nick = {p["nickname"]: p for p in state["leaderboard"]}
    assert state["stats"]["total_rated_matches"] == 1
    assert state["stats"]["total_forfeits_skipped"] == 2
    assert by_nick["A"]["season_games"] == 1
    assert by_nick["A"]["rating"] == 1020
    assert by_nick["B"]["rating"] == 980


def test_placement_bonuses():
    h = _base_history(
        [
            {
                "id": "t1",
                "name": "Cup",
                "date": "2026-12-05T18:00:00+05:00",
                "matches": [],
                "placements": {
                    "P1": 1,
                    "P2": 2,
                    "P3": 3,
                    "P4": 4,
                    "P5": 5,
                    "P8": 8,
                    "P9": 9,
                },
            }
        ]
    )
    state = ee.recalculate_all(h)
    by_nick = {p["nickname"]: p for p in state["leaderboard"]}
    assert by_nick["P1"]["rating"] == 1025
    assert by_nick["P1"]["titles_won"] == 1
    assert by_nick["P2"]["rating"] == 1015
    assert by_nick["P3"]["rating"] == 1010
    assert by_nick["P4"]["rating"] == 1010
    assert by_nick["P5"]["rating"] == 1005
    assert by_nick["P8"]["rating"] == 1005
    assert by_nick["P9"]["rating"] == 1000


def test_king_slayer_bounty_and_achievements():
    matches = [
        {"white": "King", "black": "P2", "result": "1-0", "moves": 25},
        {"white": "King", "black": "P3", "result": "1-0", "moves": 25},
        {"white": "King", "black": "P4", "result": "1-0", "moves": 25},
        {"white": "Challenger", "black": "King", "result": "1-0", "moves": 9, "win_reason": "mate"},
    ]
    h = _base_history([{"id": "t1", "name": "Cup", "date": "2026-12-05T18:00:00+05:00", "matches": matches, "placements": {}}])
    state = ee.recalculate_all(h)
    by_nick = {p["nickname"]: p for p in state["leaderboard"]}
    ch = by_nick["Challenger"]
    assert ch["season_scalps"] == 1
    assert ch["total_scalps"] == 1
    ach_ids = {a["id"] for a in ch["achievements"]}
    assert "king_slayer" in ach_ids
    assert "quick_mate" in ach_ids
    # Check that match delta includes +10 bounty
    last_m = ch["recent_matches"][0]
    assert last_m["bounty"] == 10
    assert last_m["total_delta"] == last_m["delta"] + 10


def test_win_streak_clutch_and_veteran_achievements():
    tournaments = []
    for i in range(1, 7):
        tournaments.append(
            {
                "id": f"t{i}",
                "name": f"Cup {i}",
                "date": f"2026-12-0{i}T18:00:00+05:00",
                "matches": [
                    {
                        "white": "Hero",
                        "black": f"Opp{i}",
                        "result": "1-0",
                        "moves": 30,
                        "is_armageddon": i == 1,
                        "winner_time_sec": 4.5 if i == 2 else 30.0,
                    }
                ],
                "placements": {},
            }
        )
    state = ee.recalculate_all(_base_history(tournaments))
    hero = next(p for p in state["leaderboard"] if p["nickname"] == "Hero")
    ach_ids = {a["id"] for a in hero["achievements"]}
    assert "win_streak_5" in ach_ids
    assert "veteran" in ach_ids
    assert "clutch" in ach_ids
    assert hero["season_tournaments"] == 6
    assert hero["win_streak"] == 6


def test_close_season_hard_reset_preserves_eternal():
    h = _base_history(
        [
            {
                "id": "t1",
                "name": "Cup",
                "date": "2026-12-10T18:00:00+05:00",
                "matches": [
                    {"white": "Alpha", "black": "Beta", "result": "1-0", "moves": 10, "win_reason": "mate"},
                    {"white": "Alpha", "black": "Gamma", "result": "1-0", "moves": 22},
                    {"white": "Beta", "black": "Gamma", "result": "1-0", "moves": 25},
                ],
                "placements": {"Alpha": 1, "Beta": 2, "Gamma": 3},
            }
        ]
    )
    before = ee.recalculate_all(h)
    alpha_before = next(p for p in before["leaderboard"] if p["nickname"] == "Alpha")
    assert alpha_before["rating"] > 1050

    after = ee.close_season(h, next_season_name="Сезон #2: Весна 2027")
    assert after["current_season"]["id"] == 2
    assert len(after["seasons_history"]) == 1
    hof_top3 = [x["nickname"] for x in after["seasons_history"][0]["top3"]]
    assert hof_top3 == ["Alpha", "Beta", "Gamma"]

    for p in after["leaderboard"]:
        assert p["rating"] == 1000
        assert p["season_games"] == 0
        assert p["season_wins"] == 0
        assert p["season_draws"] == 0
        assert p["season_losses"] == 0
        assert p["win_streak"] == 0

    alpha_after = next(p for p in after["leaderboard"] if p["nickname"] == "Alpha")
    assert alpha_after["all_time_peak"] == alpha_before["all_time_peak"]
    assert alpha_after["total_games"] == 2
    assert alpha_after["total_wins"] == 2
    assert alpha_after["titles_won"] == 1
    assert len(alpha_after["eternal_medals"]) == 1
    assert alpha_after["eternal_medals"][0]["rank"] == 1
    assert any(a["id"] == "quick_mate" for a in alpha_after["achievements"])


def test_ban_and_recalculate():
    h = _base_history(
        [
            {
                "id": "t1",
                "name": "Cup",
                "date": "2026-12-10T18:00:00+05:00",
                "matches": [
                    {"white": "Cheater", "black": "Honest", "result": "1-0", "moves": 25},
                    {"white": "Honest", "black": "Peer", "result": "1-0", "moves": 30},
                ],
                "placements": {"Cheater": 1, "Honest": 2, "Peer": 3},
            }
        ]
    )
    state = ee.ban_player(h, "Cheater", banned=True)
    nicks = {p["nickname"] for p in state["leaderboard"]}
    assert "Cheater" not in nicks
    assert state["stats"]["total_banned_skipped"] == 1
    honest = next(p for p in state["leaderboard"] if p["nickname"] == "Honest")
    assert honest["season_games"] == 1
    assert honest["season_losses"] == 0


def test_rank_tiers():
    assert ee.get_rank_tier(850)["title"] == "Новичок"
    assert ee.get_rank_tier(1000)["title"] == "Игрок OCTO"
    assert ee.get_rank_tier(1080)["title"] == "Боец"
    assert ee.get_rank_tier(1160)["title"] == "Претендент"
    assert ee.get_rank_tier(1250)["title"] == "Мастер OCTO"
    assert ee.get_rank_tier(1350)["title"] == "Гроссмейстер OCTO"


def test_inactive_zero_game_players_ranked_after_active():
    h = _base_history(
        [
            {
                "id": "t1",
                "name": "Cup",
                "date": "2026-12-10T18:00:00+05:00",
                "matches": [
                    {"white": "ActiveWinner", "black": "ActiveLoser", "result": "1-0", "moves": 25},
                    {"white": "GhostA", "black": "GhostB", "result": "1-0", "is_forfeit": True},
                ],
                "placements": {},
            }
        ]
    )
    state = ee.recalculate_all(h)
    order = [p["nickname"] for p in state["leaderboard"]]
    assert order[:2] == ["ActiveWinner", "ActiveLoser"]
    assert set(order[2:]) == {"GhostA", "GhostB"}
    assert state["stats"]["active_players"] == 2
