"""What the sender already knows about a document, sent with it to save work: `document_type`,
`document_name` and `side`. The eKYC server (get.ekyc) sends them with every picture it knows the kind of.

A hint is not the `type` option. `type` asks for the document's fields; a hint asks for nothing and
changes nothing in the answer's shape: it only says how the picture can be read with less work. It
is never checked against the picture and never fails a request: a value this service does not know
is left out, and the document is read as if nothing had been said.

The ids are get.ekyc's own, not this service's kinds (its `vehicle_insurance` is `motor_insurance`
here, its `national_id` a MyKad or another country's card). They are not turned into this service's
kinds: the answer's `document_type` stays what the reading itself shows, and working that out takes
about two thousandths of a second of a reading of half a second or more, so naming it from the hint
would save nothing."""
from __future__ import annotations

from typing import Optional

# get.ekyc's ids
TYPES = ("passport", "visa", "national_id", "residence_permit", "refugee_card", "foreign_worker_card",
         "driving_licence", "international_driving_permit", "medical_report", "vehicle_inspection",
         "vehicle_registration", "road_tax", "vehicle_insurance", "ehailing_vehicle_permit", "taxi_permit")
SIDES = ("front", "back")
# The kinds that are a card the size of a bank card, with a few lines of large print: these are read as a
# card (engine.read_card). A passport's page, a visa and a road tax disc carry small print, and the rest are
# pages of paper: all of those are read as any other picture.
CARDS = frozenset(("national_id", "driving_licence", "residence_permit", "refugee_card", "foreign_worker_card"))


def _word(value, known: tuple) -> Optional[str]:  # noqa: ANN001
    word = value.strip().lower() if isinstance(value, str) else None
    return word if word in known else None


def clean(document_type=None, document_name=None, side=None) -> Optional[dict]:  # noqa: ANN001
    """The hint as it is kept with the reading options: the type where it is one of get.ekyc's ids and
    the side where it is front or back; None where neither is. `document_name` says the type as people do
    ("Driving licence"); it is taken and not used."""
    hint = {"document_type": _word(document_type, TYPES), "side": _word(side, SIDES)}
    hint = {k: v for k, v in hint.items() if v}
    return hint or None


def is_card(hint: Optional[dict]) -> bool:
    return bool(hint) and hint.get("document_type") in CARDS
