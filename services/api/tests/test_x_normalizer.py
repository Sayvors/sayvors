"""XAA envelopes and DM lookup items -> the inbox shapes."""
from datetime import timezone

from app.modules.channels.x.normalizer import normalize_dm, normalize_dm_event

ENVELOPE = {
    "event_type": "dm.received",
    "payload": {
        "direct_message_events": [{
            "type": "message_create",
            "id": "2080765901528535096",
            "created_timestamp": "1784928224372",
            "message_create": {
                "target": {"recipient_id": "111"},
                "sender_id": "222",
                "message_data": {"text": "hello!"},
            },
        }],
        "users": {
            "222": {"data": {"id": "222", "name": "Other User", "username": "OtherUser"}},
        },
    },
}


def test_dm_received_becomes_one_inbound_message():
    [dm] = normalize_dm(ENVELOPE, connected_user_id="111")

    assert dm.event_id == "2080765901528535096"
    assert dm.sender_id == "222"
    assert dm.sender_name == "Other User"
    assert dm.sender_username == "OtherUser"
    assert dm.text == "hello!"
    assert dm.created_at.tzinfo == timezone.utc


def test_a_message_sent_by_the_connected_account_is_not_inbound():
    envelope = {"payload": {"direct_message_events": [{
        **ENVELOPE["payload"]["direct_message_events"][0],
        "message_create": {
            "target": {"recipient_id": "222"}, "sender_id": "111",
            "message_data": {"text": "from us"},
        },
    }]}}

    assert normalize_dm(envelope, connected_user_id="111") == []


def test_dm_lookup_item_is_inbound_with_its_conversation():
    event = {
        "id": "9001", "event_type": "MessageCreate", "sender_id": "222",
        "text": "hi from lookup", "created_at": "2026-12-08T10:00:00Z",
        "dm_conversation_id": "c-1",
    }

    dm = normalize_dm_event(
        event, [{"id": "222", "name": "Other", "username": "other"}],
        connected_user_id="111",
    )

    assert dm is not None
    assert dm.event_id == "9001"
    assert dm.conversation_id == "c-1"
    assert dm.sender_name == "Other"


def test_dm_lookup_drops_our_own_sent_event():
    event = {"id": "9002", "event_type": "MessageCreate", "sender_id": "111", "text": "ours"}

    assert normalize_dm_event(event, [], connected_user_id="111") is None
    assert normalize_dm_event({**event, "event_type": "ParticipantsJoin"}, [], connected_user_id="111") is None
