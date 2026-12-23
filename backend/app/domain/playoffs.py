from __future__ import annotations

from app.config import Settings, get_settings
from app.domain.scoring import ordered_standings
from app.schemas.models import HeadToHead, PlayoffMatchup, PlayoffProfile, PlayoffsResponse


def _stats(team, league) -> dict:
    valid = [s for s in team.scores if s is not None and s > 0]
    recent = []
    for week in range(max(1, league.current_week - 2), league.current_week + 1):
        if week <= len(team.scores) and team.scores[week - 1] and team.scores[week - 1] > 0:
            recent.append(float(team.scores[week - 1]))
    games = team.wins + team.losses
    return {
        "record": f"{team.wins}-{team.losses}",
        "points_for": float(team.points_for or 0),
        "points_against": float(team.points_against or 0),
        "avg_score": sum(valid) / len(valid) if valid else 0.0,
        "max_score": max(valid) if valid else 0.0,
        "min_score": min(valid) if valid else 0.0,
        "win_pct": team.wins / games if games else 0.0,
        "recent_form": recent,
    }


def _team_id(team) -> int | None:
    if team is None:
        return None
    if isinstance(team, int):
        return team if team > 0 else None
    return getattr(team, "team_id", None)


def _record_result(score1, score2) -> tuple[int, int]:
    if score1 is None or score2 is None:
        return 0, 0
    if score1 > score2:
        return 1, 0
    if score2 > score1:
        return 0, 1
    return 0, 0


def _h2h_from_schedule(team1, team2, league) -> tuple[int, int] | None:
    """Use the schedule already loaded with the league object. Avoids ESPN round trips."""
    schedule = getattr(team1, "schedule", None)
    scores1 = getattr(team1, "scores", None)
    scores2 = getattr(team2, "scores", None)
    if not schedule or scores1 is None or scores2 is None:
        return None

    wins = losses = 0
    last_week = min(league.current_week, len(schedule), len(scores1), len(scores2))
    for idx in range(last_week):
        if _team_id(schedule[idx]) != team2.team_id:
            continue
        won, lost = _record_result(scores1[idx], scores2[idx])
        wins += won
        losses += lost
    return wins, losses


def _box_scores_by_week(league) -> dict[int, list]:
    cached: dict[int, list] = {}
    for week in range(1, league.current_week + 1):
        try:
            cached[week] = league.box_scores(week)
        except Exception:
            cached[week] = []
    return cached


def _h2h_from_boxes(team1, team2, boxes_by_week: dict[int, list]) -> tuple[int, int]:
    wins = losses = 0
    for matchups in boxes_by_week.values():
        for matchup in matchups:
            home_id = _team_id(matchup.home_team)
            away_id = _team_id(getattr(matchup, "away_team", None))
            if home_id is None or away_id is None:
                continue
            ids = {home_id, away_id}
            if team1.team_id not in ids or team2.team_id not in ids:
                continue
            home_score = getattr(matchup, "home_score", None)
            away_score = getattr(matchup, "away_score", None)
            if home_id == team1.team_id:
                won, lost = _record_result(home_score, away_score)
            else:
                won, lost = _record_result(away_score, home_score)
            wins += won
            losses += lost
    return wins, losses


def _h2h(team1, team2, league, boxes_by_week: dict[int, list] | None = None) -> tuple[int, int]:
    scheduled = _h2h_from_schedule(team1, team2, league)
    if scheduled is not None:
        return scheduled
    return _h2h_from_boxes(team1, team2, boxes_by_week or _box_scores_by_week(league))


def build_playoffs(league, settings: Settings | None = None) -> PlayoffsResponse:
    settings = settings or get_settings()
    ordered = ordered_standings(league, settings)
    teams = [rec["team"] for rec in ordered[: settings.playoff_teams]]
    names = [t.team_name for t in teams]
    while len(names) < 6:
        names.append("TBD")
        teams.append(None)

    wild_card = [
        PlayoffMatchup(label="Byes", seed1=1, team1=names[0], seed2=2, team2=names[1], note="First-round byes"),
        PlayoffMatchup(label="WC-B", seed1=3, team1=names[2], seed2=6, team2=names[5]),
        PlayoffMatchup(label="WC-A", seed1=4, team1=names[3], seed2=5, team2=names[4]),
    ]
    semifinals = [
        PlayoffMatchup(label="SF-1", seed1=1, team1=names[0], note="vs winner of WC-B (3 vs 6)"),
        PlayoffMatchup(label="SF-2", seed1=2, team1=names[1], note="vs winner of WC-A (4 vs 5)"),
    ]
    championship = PlayoffMatchup(label="CHAMP", seed1=0, team1="Winner SF-1", team2="Winner SF-2")

    profiles: list[PlayoffProfile] = []
    real_teams = [t for t in teams if t is not None]
    for seed, team in enumerate(real_teams, 1):
        stats = _stats(team, league)
        profiles.append(
            PlayoffProfile(
                seed=seed,
                team_id=team.team_id,
                team_name=team.team_name,
                **stats,
            )
        )

    h2h_rows: list[HeadToHead] = []
    needs_boxes = any(not getattr(team, "schedule", None) for team in real_teams)
    boxes_by_week = _box_scores_by_week(league) if needs_boxes else None
    for i, team1 in enumerate(real_teams):
        for team2 in real_teams[i + 1 :]:
            wins, losses = _h2h(team1, team2, league, boxes_by_week)
            if wins + losses:
                h2h_rows.append(HeadToHead(team1=team1.team_name, team2=team2.team_name, wins=wins, losses=losses))

    return PlayoffsResponse(
        current_week=league.current_week,
        wild_card=wild_card,
        semifinals=semifinals,
        championship=championship,
        profiles=profiles,
        head_to_head=h2h_rows,
    )
