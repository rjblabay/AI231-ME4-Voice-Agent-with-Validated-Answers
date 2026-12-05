"""Keep internal task identifiers out of speech."""
import re


def spoken_task_text(text):
    identifier = r'(?:[a-f0-9]{32}|[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12})'
    return re.sub(r'\b(?:task|job)\s+(?:id|identifier)\s*[:#]?\s*[`\"]?'
                  + identifier + r'\b[`\"]?', 'your task', text, flags=re.IGNORECASE)
