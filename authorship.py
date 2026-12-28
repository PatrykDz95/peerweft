"""Who wrote a channel message, whatever computers it has passed.

The signature is a detached JWS made with the identity key, like an invitation
but with its own header. Only a device that is paired with the author can check
it. For everybody else the author stays unconfirmed.
"""

import json

import invitation
from renewal import current

HEADER = invitation.encode(b'{"alg":"ES256","typ":"peerweft-event-v1"}')
# 4,000 characters may take six bytes each in JSON before Base64.
LIMIT = 65536


def _body(topic, text, eid, author, sent):
    # The hop count changes on the way, so it is not signed.
    return json.dumps([topic, text, eid, author, sent], ensure_ascii=False,
                      separators=(",", ":")).encode()


def sign(folder, topic, text, eid, author, sent):
    return invitation.sign(folder, _body(topic, text, eid, author, sent), HEADER).rpartition(".")[2]


def valid(event, author, peer):
    body = _body(*(event[name] for name in ("topic", "text", "eid", "author", "sent")))
    text = ".".join((HEADER, invitation.encode(body), event["sig"]))
    try:
        return invitation.verify(text, current(author, peer), HEADER, LIMIT) == body
    except ValueError:
        return False
