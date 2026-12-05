"""Interpret explicit spoken private-upload requests without an LLM round trip."""
import difflib
import re


def parse_private_upload(transcript):
    text = transcript.strip()
    if re.search(r"\b(how|why|if|don't|dont|never)\b|\bdo not\b", text, re.I):
        return None
    if not re.search(r"\bprivate\b", text, re.I):
        return None
    request = re.search(r"\b(?:upload|push|publish|send)\s+(.+?)\s+(?:to|into)\s+", text, re.I)
    if not request:
        return None
    service_match = re.search(r"\b(github|hugging\s*face)\b", text, re.I)
    if not service_match:
        return None
    service = 'github' if service_match.group(1).casefold() == 'github' else 'huggingface_dataset'
    target = re.search(r"\b(?:repository|repo|dataset)\s+(?:(?:named|called)\s+)?(.+?)\s*[.!?]*$", text[service_match.end():], re.I)
    if not target:
        return None
    name = target.group(1).strip().strip('.,!? ')
    if not re.fullmatch(r'[A-Za-z0-9]+(?:[-_. ][A-Za-z0-9]+){0,3}', name):
        return None
    repository_name = re.sub(r' +', '-', name)
    spoken = request.group(1).strip()
    if re.fullmatch(r'(?:it|this|that|the file)', spoken, re.I):
        source = None
    else:
        spoken = re.sub(r'\s+slash\s+', '/', spoken, flags=re.I)
        match = re.search(r'\b([a-z0-9][a-z0-9_/-]*)\s*(?:\.\s*|\s+dot\s+|\s+)(h\s*t\s*m\s*l|t\s*x\s*t|c\s*s\s*v|m\s*d|j\s*s\s*o\s*n|[a-z0-9]{1,8})\b', spoken, re.I)
        if not match:
            return None
        source = match.group(1).lower() + '.' + re.sub(r'\s+', '', match.group(2).lower())
    return {'service': service, 'repository_name': repository_name, 'spoken_source': source}


def resolve_workspace_filename(spoken, entries):
    """Resolve a near match only when one visible file is clearly closest."""
    names = [entry['name'] for entry in entries if entry.get('type') == 'file']
    exact = [name for name in names if name.casefold() == spoken.casefold()]
    if len(exact) == 1:
        return exact[0]
    if len(exact) > 1 or '.' not in spoken:
        return None
    stem, ext = spoken.rsplit('.', 1)
    ranked = sorted(((difflib.SequenceMatcher(None, stem.casefold(), name.rsplit('.', 1)[0].casefold()).ratio(), name)
                     for name in names if '.' in name and name.rsplit('.', 1)[1].casefold() == ext.casefold()), reverse=True)
    if ranked and ranked[0][0] >= 0.82 and (len(ranked) == 1 or ranked[0][0] - ranked[1][0] >= 0.12):
        return ranked[0][1]
    return None
