"""Auto: which model a request needs, judged from the words alone so that it costs no time.

haiku   opening, clicking, typing, finding things on screen
sonnet  questions, reading, writing, and tasks of a few steps
opus    comparing, analysing, planning, working problems out, and long tasks
A wrong guess is not final: a model can hand over (the "harder" action), and the agent moves up when a task goes badly.
"""
from __future__ import annotations

import re

from .commands import clean

ORDER = ["haiku", "sonnet", "opus"]

POLITE = re.compile(r"^(?:(?:hey|hi|ok|okay|so|um|uh|please|now|just|(?:can|could|would|will) you|i want you to|i need you to|"
                    r"i'd like you to|go ahead and|help me(?: to)?)[ ,]+)+")
WHERE = re.compile(r"(?:where(?:'?s| is| are| do i| can i)|show me where|point (?:to|at|out)|which (?:button|icon|menu|tab))\b")
QUESTION = re.compile(r"(?!don'?t\b)(?:what|who|whose|whom|when|where|why|which|how|is|are|was|were|do|does|did|has|have|should|can|could|"
                      r"would|will|am|tell me|explain|describe|define|give me|teach me|i wonder)(?:'?s|'?re|'?d|'?ll|n'?t)?\b")
READ_WRITE = re.compile(r"\b(?:read|summar\w+|translate|proof ?read|look (?:up|through|over)|find out|check (?:if|whether|what)|"
                        r"reply|respond|draft|compose|rewrite|rephrase|fill (?:in|out)|write|"
                        r"(?:this|the) (?:page|article|email|document|thread|message|pdf|video) (?:says?|about|means?))\b")
HARD = re.compile(r"\b(?:compare|comparison|pros and cons|trade-?offs?|analy[sz]e|analysis|evaluate|critique|debug|"
                  r"work out|figure out|solve|prove|calculate|plan (?:a|an|my|our|out|the)|strategy|research|investigate|essay|report on|"
                  r"in (?:depth|detail)|step by step|think (?:hard|carefully|it through)|best way to|should i|"
                  r"what(?:'s| is) (?:wrong|the best)|why (?:is|does|isn't|doesn't|won't) (?:my|this|the) (?:code|script|program|formula|"
                  r"function|query|build|test)\w*|write (?:me )?(?:a |an |some )?(?:\w+ )?(?:code|script|program|function|formula|query))\b")
VERBS = (r"(?:open|click|press|type|write|go|scroll|close|copy|paste|save|send|search|find|select|choose|move|drag|rename|download|"
         r"attach|add|put|make|create|read|reply|tell|summar\w+|translate|check|play|switch|turn|set|fill|delete|sort|compare|"
         r"look|show|book|email|share|export|change|start|launch|note)")
STEP = re.compile(rf"(?:\b(?:and then|then|after that|afterwards|next|finally|and)|,)\s+(?:also\s+)?(?={VERBS}\b)")
FOLLOW_UP = re.compile(r"(?:and|but|so|also|why|how so|how come|what about|how about|what if|really|are you sure|go on|more|"
                       r"tell me more|explain (?:that|it|more)|in more detail|shorter|longer|simpler|again|that's (?:not|wrong)|"
                       r"no\b|what do you mean|(?:the|that) (?:first|second|third|last|other) one)\b")
LITERAL = re.compile(r"(?:type|type out|search for|search|google|look up|(?:(?:double|right|left)[ -]?)?click|press|tap|hover|select)\s+\S")


def stronger(a: str, b: str) -> str:
    return max(a, b, key=ORDER.index)


def step_up(model: str) -> str:
    return ORDER[min(ORDER.index(model) + 1, len(ORDER) - 1)]


def pick(text: str, previous: str | None = None) -> str:
    """previous: the model that dealt with the request just before this one, if the conversation is still going."""
    t = clean(text)
    if previous and len(t.split()) <= 9 and FOLLOW_UP.match(t):
        return stronger(previous, _pick(t))    # "and why is that?" belongs with what came before
    return _pick(t)


def _pick(t: str) -> str:
    t = POLITE.sub("", t)
    steps = 1 + len(STEP.findall(t))
    words = len(t.split())
    if steps == 1 and LITERAL.match(t):        # the words after "type" or "click" are not the request
        return "haiku"
    if HARD.search(t) or steps >= 5 or words > 60:
        return "opus"
    if WHERE.match(t) and steps == 1:
        return "haiku"
    if QUESTION.match(t) or READ_WRITE.search(t) or steps >= 3 or words > 25:
        return "sonnet"
    return "haiku"
