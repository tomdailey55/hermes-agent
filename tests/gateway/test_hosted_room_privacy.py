"""Privacy routing for hosted rooms: a ``local_only`` discussion plans turns only for local seats.

The rule under test: privacy is structural, not advisory. A member's ``locality`` is a roster
attribute (absent means ``cloud``, the fail-closed default), and a ``local_only`` user message
may not plan a turn for any member that is not marked ``local`` — by mention, by router choice,
or by a peer citing it in a later round.
"""

from __future__ import annotations

import pytest

from gateway import hosted_room_discussion as discussion
from session_rules.hosted_rooms import RoomMembershipIdentityError, check_member_edit

PROFILES = {"p_local", "p_cloud_a", "p_cloud_b"}

ROOM = {
    "room_id": "room",
    "name": "Room",
    "authority_gateway_id": "gw",
    "authority_epoch": 1,
    "members": [
        {"member_id": "m_local", "profile": "p_local", "handle": "local", "locality": "local"},
        {"member_id": "m_cloud_a", "profile": "p_cloud_a", "handle": "clouda"},
        {"member_id": "m_cloud_b", "profile": "p_cloud_b", "handle": "cloudb", "locality": "cloud"},
    ],
}

USER = {"kind": "user", "id": "u1"}


def _user_event(text: str, *, privacy: str | None = None, seq: int = 1) -> dict:
    payload = {"thread_id": "t1", "text": text}
    if privacy is not None:
        payload["privacy"] = privacy
    return {"room_id": "room", "seq": seq, "event_id": f"u{seq}", "kind": "message.user",
            "actor": USER, "payload": payload, "authority_epoch": 1}


def _plan(*events: dict):
    return discussion.plan_next_task(ROOM, list(events), local_profiles=PROFILES)


# ── payload and roster ────────────────────────────────────────────────────────


def test_user_payload_accepts_and_rejects_privacy_levels():
    assert discussion.validate_user_payload({"thread_id": "t1", "text": "x"}) == {"thread_id": "t1", "text": "x"}
    assert discussion.validate_user_payload(
        {"thread_id": "t1", "text": "x", "privacy": "local_only"})["privacy"] == "local_only"
    assert discussion.validate_user_payload(
        {"thread_id": "t1", "text": "x", "privacy": "household_ok"})["privacy"] == "household_ok"
    with pytest.raises(discussion.DiscussionValidationError):
        discussion.validate_user_payload({"thread_id": "t1", "text": "x", "privacy": "secret"})


def test_roster_locality_defaults_to_cloud_and_rejects_unknown_values():
    members = discussion.validate_roster(ROOM["members"], local_profiles=PROFILES)
    assert [m.locality for m in members] == ["local", "cloud", "cloud"]
    broken = [dict(ROOM["members"][0], locality="somewhere")]
    broken.append(ROOM["members"][1])
    with pytest.raises(discussion.DiscussionValidationError):
        discussion.validate_roster(broken, local_profiles=PROFILES)


# ── seat selection ────────────────────────────────────────────────────────────


def test_local_only_message_plans_only_the_local_seat():
    decision = _plan(_user_event("Where is Andrea's medication schedule kept?", privacy="local_only"))
    assert decision.status == "task"
    assert decision.task is not None
    assert decision.task.member.member_id == "m_local"


def test_unmarked_message_still_reaches_every_seat():
    decision = _plan(_user_event("Tell the room about the new boiler."))
    assert decision.status == "task"
    assert decision.task.member.member_id in {m["member_id"] for m in ROOM["members"]}


def test_local_only_message_mentioning_only_a_cloud_seat_plans_nothing():
    decision = _plan(_user_event("@clouda this is private", privacy="local_only"))
    # Fail closed: no local seat was addressed, so the discussion ends rather than leaking to a cloud seat.
    assert (decision.status, decision.reason) == ("bounded", "no_local_seat")


def test_local_only_message_mentioning_the_local_seat_plans_it():
    decision = _plan(_user_event("@local this is private", privacy="local_only"))
    assert decision.status == "task"
    assert decision.task.member.member_id == "m_local"


def test_local_only_with_no_local_seat_in_the_roster_plans_nothing():
    room = dict(ROOM, members=[m for m in ROOM["members"] if m["member_id"] != "m_local"])
    decision = discussion.plan_next_task(room, [_user_event("private", privacy="local_only")],
                                         local_profiles=PROFILES)
    assert (decision.status, decision.reason) == ("bounded", "no_local_seat")


# ── roster edits ──────────────────────────────────────────────────────────────


def test_an_existing_seat_may_be_marked_local_and_nothing_else():
    """Locality is routing, not identity: setting it is legal, moving a handle still is not."""
    old = {"member_id": "m1", "profile": "p_local", "handle": "local", "target": {"kind": "local", "profile": "p_local"}}
    marked = dict(old, locality="local")
    check_member_edit([marked], [old], [], {"routing": "everyone"})  # does not raise
    with pytest.raises(RoomMembershipIdentityError):
        check_member_edit([dict(marked, handle="someone_else")], [old], [], {"routing": "everyone"})
