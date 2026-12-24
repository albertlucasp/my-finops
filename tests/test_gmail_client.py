import base64

from finops.gmail_client import message_from_api


def b64(s: str) -> str:
    return base64.urlsafe_b64encode(s.encode()).decode().rstrip("=")


def test_message_from_api_walks_multipart_and_decodes():
    api_msg = {
        "id": "abc",
        "threadId": "thr",
        "internalDate": "1797304509000",
        "payload": {
            "mimeType": "multipart/alternative",
            "headers": [
                {"name": "From", "value": '"BCA" <BCA@bca.co.id>'},
                {"name": "Subject", "value": " Internet Transaction Journal "},
            ],
            "parts": [
                {"mimeType": "text/plain", "body": {"data": b64("Status : Successful")}},
                {"mimeType": "text/html", "body": {"data": b64("<b>Status</b>")}},
            ],
        },
    }
    m = message_from_api(api_msg)
    assert m.message_id == "abc"
    assert m.thread_id == "thr"
    assert m.sender == "bca@bca.co.id"  # bare + lower-cased
    assert m.subject == "Internet Transaction Journal"
    assert m.body_text == "Status : Successful"
    assert m.body_html == "<b>Status</b>"
    assert m.internal_ts.tzinfo is not None


def test_history_page_keeps_received_mail_only():
    from finops.gmail_client import added_ids_from_history

    resp = {
        "history": [
            {"messagesAdded": [{"message": {"id": "a", "labelIds": ["INBOX"]}}]},
            {"messagesAdded": [{"message": {"id": "d", "labelIds": ["DRAFT"]}}]},
            {"labelsRemoved": [{"message": {"id": "a"}, "labelIds": ["UNREAD"]}]},
            {"messagesAdded": [{"message": {"id": "s", "labelIds": ["SENT"]}},
                               {"message": {"id": "b", "labelIds": ["Label_7"]}}]},
        ],
        "historyId": "999",
    }  # fmt: skip
    # Archived mail (no INBOX label) still counts: "b" only has a user label.
    assert added_ids_from_history(resp) == ["a", "b"]
