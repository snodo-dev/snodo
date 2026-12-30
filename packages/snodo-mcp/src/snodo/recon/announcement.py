"""Recognize a recon agent's final text that only announces an answer.

A short final text such as "Let me write the final answer." is not an answer:
it reports an intention to answer.  A long text or a short substantive answer
must be kept as the result without another request.
"""

import re

_ANNOUNCEMENT_MAX_CHARS = 200

_VERB_OBJECT = (
    r"(?:write up|write|provide|give|present|compose|draft|prepare|formulate|"
    r"put together|lay out|state|share|deliver|produce|summari[sz]e|sum up|"
    r"report|submit|finali[sz]e|answer)\s+"
    r"(?:(?:the|your|this|my|a|an|our)\s+)?(?:[\w-]+\s+){0,3}"
    r"(?:answer|response|summary|findings|results?|report|query|question|conclusion)\b"
)

_INTENT = re.compile(
    r"\b(?:let me|allow me to|i(?:'ll| will|'m going to| am going to|"
    r"'m ready to| am ready to| can now| should now| will now|'ll now)|"
    r"now i(?:'ll| will)|let'?s|time to)\b.*" + _VERB_OBJECT,
    re.IGNORECASE,
)

_HEADING = re.compile(
    r"^(?:here is|here's|below is|the following is)\s+"
    r"(?:(?:my|the|a|an)\s+)?(?:(?:final|complete|concise)\s+)?"
    r"(?:answer|response|summary|findings|results?|report)\s*[:.]?$",
    re.IGNORECASE,
)

_PREAMBLE = re.compile(
    r"^(?:"
    r"i(?: have|'ve) (?:now )?(?:read|reviewed|gathered|finished|seen|checked|"
    r"examined|looked|collected|analysed|analyzed|inspected|explored|"
    r"understood|got|completed).*"
    r"|i(?: have|'ve) (?:enough|all (?:the )?(?:information|context|details|evidence)|what i need).*"
    r"|i (?:now )?(?:have|know|got) (?:enough|all|what i need|"
    r"the (?:full |complete )?picture|a (?:clear |complete )?picture|sufficient).*"
    r"|(?:that|this) (?:gives|gave) me (?:enough|all|the (?:full |complete )?picture).*"
    r"|i(?:'m| am) (?:ready|done|finished).*"
    r"|i (?:think|believe) i (?:have|'ve).*"
    r"|i now have .*"
    r")$",
    re.IGNORECASE,
)

_MARKER = re.compile(
    r"^(?:okay|ok|alright|all right|great|good|now|so|well|finally|next)$",
    re.IGNORECASE,
)


def is_answer_announcement(text: str) -> bool:
    """Return True when *text* is only a short announcement of an answer."""
    normalized = " ".join(text.split())
    if not normalized or len(normalized) > _ANNOUNCEMENT_MAX_CHARS:
        return False
    sentences = [
        sentence.rstrip(".!?;: ").strip()
        for sentence in re.split(r"(?<=[.!?])\s+", normalized)
        if sentence.strip()
    ]
    if not sentences:
        return False
    final = sentences[-1]
    if not (_INTENT.search(final) or _HEADING.match(final)):
        return False
    return all(
        _PREAMBLE.match(sentence) or _MARKER.match(sentence)
        for sentence in sentences[:-1]
    )
