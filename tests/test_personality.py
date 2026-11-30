"""M6 personality contract (docs/M6_CONTRACT.md §3).

Pure text checks on the prompt strings and the canned fallback tables:
* no CANNED or CANNED_MOOD_LINE line ends with a catchphrase
  ("pass the gravy", "i remember", "i'm just saying"), case-insensitive
  and punctuation-insensitive;
* every mood (all 6, SHOOK included) keeps >= 3 distinct canned lines, and
  the lines vary instead of leaning on the catchphrases;
* the persona keeps the answer-first, anti-repetition and no-sign-off
  instructions;
* RULES / RULES_TOOLS keep the tool-truthfulness clauses (never claim
  without a tool result, already_done honesty) and the honest mock-delivery
  reporting; the 3-sentence default length rule survives in both.
"""

from __future__ import annotations

import re

from gus.brain import (
    CANNED,
    CANNED_MOOD_LINE,
    MOOD_MODIFIERS,
    PERSONA,
    RULES,
    RULES_TOOLS,
)
from gus.body import MOODS

CATCHPHRASES = ("pass the gravy", "i remember", "i'm just saying")


def _normalize(text: str) -> str:
    """Lowercase, apostrophes out (typographic too), punctuation gone,
    single spaces: 'Something's missing. I remember.' -> 'somethings missing i remember'."""
    text = text.lower().replace("'", "").replace("\u2019", "")
    return " ".join(re.findall(r"[a-z]+", text))


# -- canned lines: no catchphrase sign-offs, real variety -------------------------


def test_no_canned_line_ends_with_a_catchphrase():
    for mood, lines in CANNED.items():
        for line in lines:
            norm = _normalize(line)
            for phrase in CATCHPHRASES:
                assert not norm.endswith(_normalize(phrase)), (
                    f"CANNED[{mood}] line ends with a catchphrase: {line!r}")


def test_no_canned_mood_line_ends_with_a_catchphrase():
    for mood, line in CANNED_MOOD_LINE.items():
        norm = _normalize(line)
        for phrase in CATCHPHRASES:
            assert not norm.endswith(_normalize(phrase)), (
                f"CANNED_MOOD_LINE[{mood}] ends with a catchphrase: {line!r}")


def test_every_mood_has_at_least_three_distinct_canned_lines():
    assert set(CANNED) == set(MOODS)
    for mood in MOODS:
        lines = CANNED[mood]
        assert len(lines) >= 3, f"mood {mood} needs >= 3 canned lines"
        assert len(set(lines)) == len(lines), f"CANNED[{mood}] has duplicate lines"
        assert all(isinstance(line, str) and line.strip() for line in lines)
    assert set(CANNED_MOOD_LINE) == set(MOODS)


def test_catchphrases_are_rare_spice_in_canned_lines():
    """Across the whole canned table the catchphrases appear at most twice
    (mid-line seasoning), never as a pattern or a sign-off."""
    uses = 0
    for lines in CANNED.values():
        for line in lines:
            norm = _normalize(line)
            uses += sum(1 for phrase in CATCHPHRASES if _normalize(phrase) in norm)
    assert uses <= 2, f"{uses} catchphrase uses: spice, not a habit"
    # and the mood lines avoid them entirely
    for line in CANNED_MOOD_LINE.values():
        norm = _normalize(line)
        assert not any(_normalize(p) in norm for p in CATCHPHRASES)


def test_shook_canned_lines_stay_dramatic_specific_and_safe():
    """SHOOK fallback stays: dramatic, anchored to what a rollback erased,
    and honest that invites are never repeated."""
    joined = " ".join(CANNED["SHOOK"]).lower()
    assert re.search(r"rewound|rolled back|erased|went missing", joined)
    assert "twice" in joined  # never re-send what the ledger already sent


# -- persona and rules: the contract's instructions survive ----------------------


def test_persona_keeps_answer_first_no_sign_off_and_anti_repetition():
    lower = PERSONA.lower()
    # answer the user's question directly, first
    assert "answer" in lower and "first" in lower
    # no catchphrase sign-offs, stated explicitly with the phrases named
    assert "catchphrase" in lower
    assert "do not end" in lower or "never end" in lower
    assert "pass the gravy" in lower and "i'm just saying" in lower
    # avoid repeating phrases from recent replies
    assert "reuse" in lower and "recent" in lower
    # Thanksgiving humour is occasional, not constant
    assert "at most one" in lower


def test_rules_keep_truthfulness_and_length_clauses():
    # no-tools path: never claim actions without tools
    rules_lower = RULES.lower()
    assert "never claim" in rules_lower
    assert "no tools" in rules_lower
    # tool-aware path: never claim without a tool result
    tools_lower = RULES_TOOLS.lower()
    assert "never claim" in tools_lower
    assert "unless a tool returned it" in tools_lower
    # already_done honesty: say so, do not offer to resend
    assert "already_done" in tools_lower
    assert "do not offer to send it again" in tools_lower
    # mock delivery is reported truthfully
    assert "mock" in tools_lower and "mock outbox" in tools_lower
    # the 3-sentence default length rule survives in both
    assert "3 sentences" in RULES
    assert "3 sentences" in RULES_TOOLS


def test_shook_mood_modifier_stays_specific_and_anti_reinvention():
    modifier = MOOD_MODIFIERS["SHOOK"].lower()
    assert "specifically" in modifier
    assert "refuse to repeat sent invites" in modifier
    assert "never" in modifier and "invent" in modifier  # no invented erased events


def test_persona_forbids_inventing_plan_or_family_facts():
    from gus.brain import PERSONA
    low = PERSONA.lower()
    assert "never invent" in low and "guests" in low and "who brings what" in low
    assert "say so" in low or "don't know" in low or "do not know" in low
