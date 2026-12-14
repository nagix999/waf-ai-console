"""Production reservations on a shared temporary SQLite DB; no model/network."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from datetime import timedelta
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlalchemy import select, update

from app.database import Base, build_engine, build_session_factory
from app.models import LLMCallSlot, utcnow
from app.services.concurrency import (
    call_slot,
    configured_server_limit,
    lock_configuration,
    model_call_purpose,
    release,
    try_reserve,
)


SERVER = "10.0.0.10:8000"
OTHER_SERVER = "10.0.0.11:8000"
PROFILE = SimpleNamespace(base_url=f"http://{SERVER}/v1")


@pytest.fixture
def slot_runtime(tmp_path):
    url = f"sqlite+pysqlite:///{tmp_path / 'production-capacity.sqlite'}"
    engine = build_engine(url)
    Base.metadata.create_all(engine)
    second_engine = build_engine(url)
    sessions = build_session_factory(engine)
    yield SimpleNamespace(engine=engine, second_engine=second_engine, sessions=sessions)
    second_engine.dispose()
    engine.dispose()


def configure(runtime, *, limit=4, reservation=1, other_limit=2, other_reservation=0):
    with runtime.sessions() as db:
        config = lock_configuration(db)
        config.server_limits = {SERVER: limit, OTHER_SERVER: other_limit}
        config.production_reservations = {SERVER: reservation, OTHER_SERVER: other_reservation}
        db.commit()


def reserve(runtime, purpose="test", *, key=SERVER, engine=None):
    with model_call_purpose(purpose):
        return try_reserve(engine or runtime.engine, key, 300)


def saved_slots(runtime):
    with runtime.sessions() as db:
        return {row.id: (row.server_key, row.is_production)
                for row in db.scalars(select(LLMCallSlot))}


def test_missing_configuration_keeps_original_single_shared_slot(slot_runtime):
    runtime = slot_runtime
    assert configured_server_limit(runtime.engine, PROFILE) == 1
    default_token = try_reserve(runtime.engine, SERVER, 300)
    assert default_token and saved_slots(runtime)[default_token] == (SERVER, False)
    with model_call_purpose("production"):
        assert configured_server_limit(runtime.engine, PROFILE) == 1
        assert try_reserve(runtime.engine, SERVER, 300) is None
        release(runtime.engine, default_token)
        production_token = try_reserve(runtime.engine, SERVER, 300)
    assert production_token and saved_slots(runtime) == {production_token: (SERVER, True)}


@pytest.mark.parametrize("reservation", [0, 1, 2])
def test_test_burst_leaves_only_configured_capacity_for_production(slot_runtime, reservation):
    runtime = slot_runtime
    configure(runtime, limit=3, reservation=reservation)
    test_tokens = [reserve(runtime) for _ in range(3)]
    assert sum(token is not None for token in test_tokens) == 3 - reservation
    production_tokens = [reserve(runtime, "production") for _ in range(3)]
    assert sum(token is not None for token in production_tokens) == reservation
    assert reserve(runtime) is None and reserve(runtime, "production") is None
    slots = saved_slots(runtime)
    assert len(slots) == 3
    assert sum(is_production for _server, is_production in slots.values()) == reservation


def test_production_can_use_all_idle_capacity_but_never_exceed_total_limit(slot_runtime):
    runtime = slot_runtime
    configure(runtime, limit=3, reservation=1)
    tokens = [reserve(runtime, "production") for _ in range(3)]
    assert all(tokens) and len(set(tokens)) == 3
    assert reserve(runtime) is None
    assert reserve(runtime, "production") is None
    release(runtime.engine, tokens[0])
    # Remaining production calls do not consume the non-production allowance,
    # but both purposes must still obey the combined total capacity.
    assert reserve(runtime) is not None
    assert reserve(runtime) is None
    assert len(saved_slots(runtime)) == 3


def test_two_engines_and_competing_threads_share_one_reserved_capacity(slot_runtime):
    runtime = slot_runtime
    configure(runtime, limit=4, reservation=2)
    purposes = ["test"] * 6 + ["production"] * 2
    start = Barrier(len(purposes))

    def compete(index):
        engine = runtime.engine if index % 2 else runtime.second_engine
        with model_call_purpose(purposes[index]):
            start.wait(timeout=10)
            return purposes[index], try_reserve(engine, SERVER, 300)

    with ThreadPoolExecutor(max_workers=len(purposes)) as pool:
        results = list(pool.map(compete, range(len(purposes))))
    admitted = [(purpose, token) for purpose, token in results if token is not None]
    assert len(admitted) == len({token for _purpose, token in admitted}) == 4
    assert sum(purpose == "test" for purpose, _token in admitted) == 2
    assert sum(purpose == "production" for purpose, _token in admitted) == 2
    slots = saved_slots(runtime)
    assert len(slots) == 4
    for purpose, token in admitted:
        assert slots[token] == (SERVER, purpose == "production")


def test_live_reservation_and_limit_changes_drain_existing_slots_without_rewriting_them(slot_runtime):
    runtime = slot_runtime
    configure(runtime, limit=4, reservation=0)
    test_tokens = [reserve(runtime) for _ in range(3)]
    first_production = reserve(runtime, "production")
    assert all(test_tokens) and first_production
    before = saved_slots(runtime)
    configure(runtime, limit=4, reservation=2)
    assert saved_slots(runtime) == before
    assert reserve(runtime) is None and reserve(runtime, "production") is None
    release(runtime.engine, test_tokens[0])
    assert reserve(runtime) is None  # Two non-production calls already use their new allowance.
    second_production = reserve(runtime, "production")
    assert second_production
    before_lowering_total = saved_slots(runtime)
    configure(runtime, limit=3, reservation=1)
    assert saved_slots(runtime) == before_lowering_total
    assert reserve(runtime) is None and reserve(runtime, "production") is None
    release(runtime.engine, first_production)
    assert reserve(runtime, "production") is None  # Still at the lowered total limit.
    release(runtime.engine, second_production)
    assert reserve(runtime) is None
    assert reserve(runtime, "production") is not None
    assert len(saved_slots(runtime)) == 3


def test_expired_slots_release_the_correct_purpose_allowance(slot_runtime):
    runtime = slot_runtime
    configure(runtime, limit=2, reservation=1)
    test_token = reserve(runtime)
    production_token = reserve(runtime, "production")
    assert test_token and production_token
    with runtime.engine.begin() as connection:
        connection.execute(update(LLMCallSlot).where(LLMCallSlot.id == test_token).values(
            expires_at=utcnow() - timedelta(seconds=1)))
    replacement_test = reserve(runtime)
    assert replacement_test and replacement_test != test_token
    slots = saved_slots(runtime)
    assert test_token not in slots and production_token in slots
    assert slots[replacement_test] == (SERVER, False)
    with runtime.engine.begin() as connection:
        connection.execute(update(LLMCallSlot).where(LLMCallSlot.id == production_token).values(
            expires_at=utcnow() - timedelta(seconds=1)))
    assert reserve(runtime) is None
    replacement_production = reserve(runtime, "production")
    slots = saved_slots(runtime)
    assert replacement_production and production_token not in slots
    assert slots[replacement_production] == (SERVER, True) and len(slots) == 2


def test_reservation_is_per_server_and_shared_across_profile_paths(slot_runtime):
    runtime = slot_runtime
    configure(runtime, limit=2, reservation=1, other_limit=2, other_reservation=0)
    assert reserve(runtime)
    assert reserve(runtime) is None
    assert reserve(runtime, "production")
    assert reserve(runtime, key=OTHER_SERVER)
    assert reserve(runtime, key=OTHER_SERVER)
    assert reserve(runtime, key=OTHER_SERVER) is None
    with model_call_purpose("test"):
        assert configured_server_limit(runtime.engine, PROFILE) == 1
        alias = SimpleNamespace(base_url=f"http://{SERVER}/another-path")
        assert configured_server_limit(runtime.engine, alias) == 1
        assert configured_server_limit(runtime.engine, SimpleNamespace(base_url=f"http://{OTHER_SERVER}/v1")) == 2
    assert len(saved_slots(runtime)) == 4


def test_default_admin_and_nested_context_cannot_accidentally_use_reserved_capacity(slot_runtime):
    runtime = slot_runtime
    configure(runtime, limit=3, reservation=1)
    assert configured_server_limit(runtime.engine, PROFILE) == 2
    for purpose in ("test", "admin", "model_test", "legacy_unknown", None):
        with model_call_purpose(purpose):
            assert configured_server_limit(runtime.engine, PROFILE) == 2
    with model_call_purpose("production"):
        assert configured_server_limit(runtime.engine, PROFILE) == 3
        with pytest.raises(RuntimeError, match="synthetic context exit"):
            with model_call_purpose("test"):
                assert configured_server_limit(runtime.engine, PROFILE) == 2
                raise RuntimeError("synthetic context exit")
        assert configured_server_limit(runtime.engine, PROFILE) == 3
        explicit_test = try_reserve(runtime.engine, SERVER, 300, is_production=False)
    assert configured_server_limit(runtime.engine, PROFILE) == 2
    default_test = try_reserve(runtime.engine, SERVER, 300)
    assert explicit_test and default_test
    assert try_reserve(runtime.engine, SERVER, 300) is None
    explicit_production = try_reserve(runtime.engine, SERVER, 300, is_production=True)
    assert explicit_production
    slots = saved_slots(runtime)
    assert slots[explicit_test] == slots[default_test] == (SERVER, False)
    assert slots[explicit_production] == (SERVER, True)


def test_async_role_calls_keep_separate_purpose_contexts_and_release_slots(slot_runtime):
    runtime = slot_runtime
    configure(runtime, limit=3, reservation=1)

    async def scenario():
        entered = {purpose: asyncio.Event() for purpose in ("production", "test")}
        admitted = {purpose: asyncio.Event() for purpose in ("production", "test")}
        inspected = asyncio.Event()
        limits = {}

        async def role(purpose, other):
            with model_call_purpose(purpose):
                entered[purpose].set()
                await entered[other].wait()
                limits[purpose] = configured_server_limit(runtime.engine, PROFILE)
                async with call_slot(runtime.engine, PROFILE, timeout_seconds=5):
                    admitted[purpose].set()
                    await admitted[other].wait()
                    if purpose == "production":
                        slots = saved_slots(runtime)
                        assert len(slots) == 2
                        assert sorted(flag for _server, flag in slots.values()) == [False, True]
                        inspected.set()
                    else:
                        await inspected.wait()

        async with asyncio.timeout(10):
            await asyncio.gather(role("production", "test"), role("test", "production"))
        assert limits == {"production": 3, "test": 2}
        assert configured_server_limit(runtime.engine, PROFILE) == 2

    asyncio.run(scenario())
    assert saved_slots(runtime) == {}
