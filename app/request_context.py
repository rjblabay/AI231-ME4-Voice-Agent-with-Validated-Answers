"""Distinguish conversation repair and current public information from source analysis."""
import re


def is_conversation_feedback(text):
    text = text.casefold()
    return bool(
        re.search(r"\b(?:your (?:behavior|behaviour|answers?|responses?)|you (?:keep|always|never|are|were) (?:\w+ ){0,4}(?:wrong|fail\w*|answer\w*|giving|gaslight\w*))\b", text)
        or re.search(r"\bwhy\b.{0,65}\byou\b.{0,65}\b(?:say|said|tell|told|answer\w*|report|search\w*|giv\w*|fail\w*)\b", text)
        or re.search(r"\b(?:what|how)\b.{0,35}\b(?:you|we)\b.{0,35}\bfix (?:that|this|it)\b", text)
        or re.search(r"\b(?:what is wrong|why.*(?:fail|cannot|can't)|explain.*fail)\b.*\b(?:open\s*weather\s*map|weather (?:lookup|api|tool))\b", text)
    )


def is_current_information(text):
    return bool(re.search(r"\b(?:news|headlines|current events)\b", text, re.I))
