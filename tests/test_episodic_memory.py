from __future__ import annotations

from ai_company.core.episodic_memory import retrieve_room_memories
from ai_company.models import Message, Room


def test_historical_room_memory_retrieval_is_exact_scoped_and_excludes_current(company):
    db = company["service"].db
    project = company["service"].create_project(goal="Design a resilient coastal flood plan")
    room = Room(name="Long-running room", project_id=project.project_id, members=["ceo"])
    db.save_room(room)
    older = Message(room_id=room.room_id, sender_id="ceo", sender_kind="agent", intent="answer",
                    text="The flood model must use a 1-in-100-year storm scenario and cite the coastal gauge evidence.")
    recent = Message(room_id=room.room_id, sender_id="founder", sender_kind="human", intent="chair",
                     text="Please document the 1-in-100-year storm scenario and all gauge evidence clearly.")
    unrelated = Message(room_id=room.room_id, sender_id="ceo", sender_kind="agent", intent="answer",
                        text="The hiring plan should compare salary bands and interview scheduling needs.")
    other_room = Room(name="Private room", project_id=project.project_id, members=["ceo"])
    db.save_room(other_room)
    private = Message(room_id=other_room.room_id, sender_id="ceo", sender_kind="agent",
                      text="Flood gauge evidence from another conversation must not cross room boundaries.")
    for item in (older, recent, unrelated, private):
        db.save_message(item, project_id=project.project_id)

    found = retrieve_room_memories(db, room.room_id, "coastal flood model gauge evidence storm scenario",
                                   exclude_ids={recent.message_id}, top_k=3)
    assert older.message_id in found
    assert "1-in-100-year storm scenario" in found
    assert "verbatim archived message excerpts" in found
    assert "excerpt_truncated=false" in found
    assert recent.message_id not in found
    assert unrelated.message_id not in found
    assert private.message_id not in found
