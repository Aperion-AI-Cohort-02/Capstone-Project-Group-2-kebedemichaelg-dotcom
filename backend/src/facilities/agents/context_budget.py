"""Size limits for advisory chat context, independent of the visible transcript."""
import json

MAX_TURNS = 6
MAX_QUESTIONS = 4
TURN_BYTES = 2800
QUESTION_BYTES = 1400
TEXT_LIMIT = 500


def _recent(rows, limit, budget):
    """Keep a contiguous recent window, measured as the encoded JSON it occupies."""
    tail = []
    for row in reversed(rows):
        clipped = (row[:TEXT_LIMIT] if isinstance(row, str)
                   else {"speaker":row["speaker"], "text":row["text"][:TEXT_LIMIT]})
        trial = [clipped, *tail]
        if len(json.dumps(trial, ensure_ascii=False).encode("utf-8")) > budget:
            break
        tail = trial
        if len(tail) == limit:
            break
    return tail


def bounded_questions(history):
    return _recent(history[-MAX_QUESTIONS:], MAX_QUESTIONS, QUESTION_BYTES)


def bounded_turns(conversation):
    return _recent(conversation[-MAX_TURNS:], MAX_TURNS, TURN_BYTES)
