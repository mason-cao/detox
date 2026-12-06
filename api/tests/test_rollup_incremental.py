"""The cloud Starshard rollup scores each finished day once."""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from api.app.services import rewards


def _day(offset: int) -> str:
    return (datetime.now(tz=timezone.utc).date() + timedelta(days=offset)).strftime("%Y-%m-%d")


def _session(user_id: str) -> tuple[Session, object]:
    engine = create_engine(os.environ["DETOX_TEST_DATABASE_URL"], future=True)
    session = Session(engine)
    session.begin()
    session.execute(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": user_id})
    return session, engine


def _usage(session: Session, user_id: str, day: str, minutes: int) -> None:
    session.execute(
        text(
            "INSERT INTO app_usage (user_id, app_name, timestamp, date, samples) "
            "VALUES (:u, 'Slack', :ts, :d, :n)"
        ),
        {"u": user_id, "ts": datetime.now().timestamp(), "d": day, "n": minutes * 30},
    )


def test_rollup_is_incremental_and_not_retroactive(pg_client):
    user_id = pg_client.user_id
    session, engine = _session(user_id)
    try:
        session.execute(
            text("INSERT INTO goals (user_id, type, target_minutes, active) VALUES (:u, 'daily_total', 100, 1)"),
            {"u": user_id},
        )
        for offset, minutes in ((-3, 60), (-2, 200), (-1, 50), (0, 1)):
            _usage(session, user_id, _day(offset), minutes)

        assert rewards.run_milestone_rollup(session, user_id=user_id) == 2
        state = session.execute(
            text("SELECT rollup_through, streak_length FROM rewards_balances WHERE user_id = :u"),
            {"u": user_id},
        ).one()
        assert (state[0], state[1]) == (_day(-1), 1)

        # Nothing new to score: no queries over old days, no new awards.
        assert rewards.run_milestone_rollup(session, user_id=user_id) == 0

        # Raising the goal now would make the 200-minute day a streak day,
        # but that day was already scored.
        session.execute(text("UPDATE goals SET target_minutes = 300 WHERE user_id = :u"), {"u": user_id})
        assert rewards.run_milestone_rollup(session, user_id=user_id) == 0
        streak_days = session.execute(
            text("SELECT detail FROM milestones WHERE user_id = :u AND kind = 'streak_day' ORDER BY detail"),
            {"u": user_id},
        ).scalars().all()
        assert streak_days == [_day(-3), _day(-1)]
        session.commit()
    finally:
        session.close()
        engine.dispose()


def test_balance_reads_do_not_rewrite_an_unchanged_snapshot(pg_client):
    headers = {"Authorization": f"Bearer {pg_client.bearer}"}
    assert pg_client.get("/v1/rewards/balances", headers=headers).status_code == 200
    session, engine = _session(pg_client.user_id)
    try:
        first = session.execute(
            text("SELECT updated_at FROM rewards_balances WHERE user_id = :u"), {"u": pg_client.user_id}
        ).scalar()
        session.rollback()
        assert pg_client.get("/v1/rewards/balances", headers=headers).status_code == 200
        session.begin()
        session.execute(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": pg_client.user_id})
        second = session.execute(
            text("SELECT updated_at FROM rewards_balances WHERE user_id = :u"), {"u": pg_client.user_id}
        ).scalar()
        assert first == second
    finally:
        session.close()
        engine.dispose()
