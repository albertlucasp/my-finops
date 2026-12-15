"""Parser registry: pick the right bank parser for an email and classify the outcome.

Every email ends in exactly one of four states, stored on raw.gmail_messages:
  parsed       -> a ParsedTransaction was produced
  skipped      -> known email that is intentionally not a transaction
  unsupported  -> from a bank we read, but a type with no parser yet
  failed       -> a transaction email we could not read (a bug to fix)
None of these stop the run. The email is stored either way, so after a fix
`finops reparse` can turn 'failed'/'unsupported' rows into transactions
without calling Gmail again.
"""

from __future__ import annotations

from dataclasses import dataclass

from finops.models import EmailMessage, ParsedTransaction
from finops.parsers.base import ParseError, SkipMessage, UnsupportedMessage
from finops.parsers.bca import BcaParser
from finops.parsers.permata import PermataParser

# Bump this whenever parsing logic changes. It is stored with every row, so
# you can always tell which code produced which data.
PARSER_VERSION = "2026.12.15-1"

PARSERS = (BcaParser(), PermataParser())


@dataclass(frozen=True)
class ParseOutcome:
    status: str  # parsed | skipped | unsupported | failed
    transaction: ParsedTransaction | None = None
    note: str | None = None


def parse_message(msg: EmailMessage) -> ParseOutcome:
    parser = next((p for p in PARSERS if p.can_parse(msg.sender, msg.subject)), None)
    if parser is None:
        return ParseOutcome("unsupported", note=f"no parser for sender {msg.sender}")
    try:
        return ParseOutcome("parsed", transaction=parser.parse(msg))
    except SkipMessage as exc:
        return ParseOutcome("skipped", note=str(exc))
    except UnsupportedMessage as exc:
        return ParseOutcome("unsupported", note=str(exc))
    except ParseError as exc:
        return ParseOutcome("failed", note=str(exc))
