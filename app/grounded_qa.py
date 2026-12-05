"""Bounded extractive QA. Verification checks provenance, not entailment.

Source text is untrusted data and is never executed or sent to a generator.
Only literal substrings of current, selected-collection evidence are quoted.
"""
import json
import re
from itertools import islice


_STOP = set('a an the is are was were be been being do does did how what which who '
            'where when why can could would should of in on at to for from with and or '
            'please tell me about explain describe give source document collection '
            'long information available details detail question answer passage excerpt '
            'according say says said find define definition meaning'.split())
_FOLLOWUPS = {'say that again': 'repeat', 'repeat that': 'repeat',
              'what page was that': 'location', 'what line was that': 'location',
              'where was that': 'location', 'explain that': 'explain',
              'explain it': 'explain', 'tell me more': 'explain',
              'what about it': 'explain'}


def _term(word):
    # Match simple inflections (last/lasts) without changing quoted source text.
    if len(word) > 4 and word.endswith('s') and not word.endswith(('ss', 'us', 'is')):
        return word[:-1]
    return word


def _tokens(text):
    return {_term(word) for word in re.findall(r"\w+", text.lower())
            if word not in _STOP and len(word) > 1}


def _prose_score(quote, terms, definition=False):
    """Rank readable explanatory excerpts; this is not an entailment model."""
    words = re.findall(r"[^\W\d_]+", quote, re.UNICODE)
    if len(words) < 5 or len(_tokens(quote)) < 3:
        return 0
    if re.search(r'\w+_\d+|\b\w+\.\w+\s*\(|^\s*(?:>>>|def |class |import )', quote):
        return 0
    predicate = re.search(
        r'\b(?:is|are|was|were|means|refers|represents|describes|uses|lasts|requires|'
        r'sets|removes|prevents|reduces|helps|allows|involves|provides|works|masks)\b',
        quote, re.IGNORECASE)
    if not predicate and not re.search(r'[.!?]["\u201d\u2019)\]]?$', quote.rstrip()):
        return 0
    defines_term = any(re.search(
        r'\b' + re.escape(term) + r's?\b[^.!?]{0,60}\b(?:is|are|means|refers to|is defined as)\b',
        quote, re.IGNORECASE) for term in terms)
    # Prefer an explicit definition for a definition question, then full prose.
    return (100 if definition and defines_term else 0) + (5 if predicate else 0) + min(len(words), 35)


def _location(locator):
    source = str(locator.get('source_path') or 'source').replace(chr(92), '/')
    parts = [source.rsplit('/', 1)[-1] or 'source']
    for key in ('sheet','page', 'slide', 'paragraph','line_start', 'table', 'row'):
        if locator.get(key) is not None:
            label = 'line' if key == 'line_start' else key
            value = str(locator[key])
            if key == 'line_start' and locator.get('line_end') not in (None, locator[key]):
                value += '-' + str(locator['line_end'])
            parts.append(label + ' ' + value)
    return ', '.join(parts)


def _quality(evidence):
    """Keep page warnings; assess OCR quality only for the OCR segment itself."""
    data = evidence.get('data') or {}
    warnings = [str(gap) for gap in (evidence.get('locator') or {}).get('coverage_gaps', [])]
    value = data.get('warnings') or []
    warnings.extend([value] if isinstance(value, str) else map(str, value))
    gap = data.get('gap')
    if gap:
        warnings.append(str(gap))
    low = False
    if evidence.get('kind') == 'ocr_text':
        confidence = data.get('confidence')
        if isinstance(confidence, (float, int)):
            tesseract = str(data.get('confidence_method', '')).startswith('tesseract')
            threshold = 0.6 if 0 <= confidence <= 1 and not tesseract else 60
            low = not 0 <= confidence <= 100 or confidence < threshold
        else:
            low = True
        if gap and 'ocr' in str(gap):
            low = True
    if low:
        warnings.append('OCR evidence is uncertain; check the original source.')
    return low, warnings


class GroundedQA:
    """Use the Collections contract without importing a concrete store."""

    MAX_RECORDS = 64
    MAX_DIRECT_CHARS = 12000
    MAX_QUOTES = 3
    MAX_QUOTE_CHARS = 720

    def __init__(self, store):
        self.store = store
        with store.db() as db:
            db.execute('''CREATE TABLE IF NOT EXISTS qa_sessions (
                session_id TEXT NOT NULL, collection_id TEXT NOT NULL,
                generation TEXT NOT NULL, last_question TEXT NOT NULL,
                claims TEXT NOT NULL, PRIMARY KEY (session_id, collection_id))''')

    def verify_claims(self, claims, collection_id):
        """Validate exact quotations only; do not assert semantic entailment."""
        generation = self.store.status(collection_id)['generation']
        results = []
        if not isinstance(claims, list):
            claims = [None]
        for claim in claims:
            reason = None
            evidence = None
            if (not isinstance(claim, dict) or not isinstance(claim.get('evidence_id'), str)
                    or not isinstance(claim.get('quote'), str) or not claim['quote'].strip()):
                reason = 'invalid_claim'
            else:
                try:
                    evidence = self.store.read(claim['evidence_id'])
                except (KeyError, ValueError, LookupError):
                    reason = 'missing_evidence'
                if not reason:
                    if not evidence or evidence.get('id') != claim['evidence_id']:
                        reason = 'missing_evidence'
                    elif evidence.get('collection_id') != collection_id:
                        reason = 'wrong_collection'
                    elif evidence.get('generation') != generation:
                        reason = 'stale_generation'
                    elif claim['quote'] not in (evidence.get('text') or ''):
                        reason = 'quote_mismatch'
            results.append({'valid': reason is None, 'reason': reason})
        return {'valid': bool(results) and all(r['valid'] for r in results),
                'claims': results, 'method': 'exact_quote_only'}

    def _current(self, eid, collection_id, generation):
        try:
            evidence = self.store.read(eid)
        except (KeyError, ValueError, LookupError):
            return None
        if (evidence and evidence.get('id') == eid
                and evidence.get('collection_id') == collection_id
                and evidence.get('generation') == generation):
            return evidence
        return None

    def _previous(self, session_id, collection_id, generation):
        with self.store.db() as db:
            row = db.execute('SELECT generation, claims FROM qa_sessions '
                             'WHERE session_id=? AND collection_id=?',
                             (session_id, collection_id)).fetchone()
        if not row or row['generation'] != str(generation):
            return []
        try:
            claims = json.loads(row['claims'])
        except (TypeError, ValueError):
            return []
        return claims if self.verify_claims(claims, collection_id)['valid'] else []

    def _remember(self, session_id, collection_id, generation, question, claims):
        with self.store.db() as db:
            db.execute('''INSERT INTO qa_sessions
                (session_id, collection_id, generation, last_question, claims)
                VALUES (?, ?, ?, ?, ?) ON CONFLICT(session_id, collection_id)
                DO UPDATE SET generation=excluded.generation,
                last_question=excluded.last_question, claims=excluded.claims''',
                       (session_id, collection_id, str(generation), question, json.dumps(claims)))

    def answer(self, question, collection_id='', session_id='voice'):
        try:
            collection_id = self.store.resolve(collection_id, session_id)
        except ValueError as exc:
            return {'status': 'needs_clarification', 'answer': str(exc), 'citations': [],
                    'coverage': {}, 'method': 'clarification', 'warnings': []}
        coverage = dict(self.store.status(collection_id))
        generation = coverage['generation']
        warnings = []
        if not coverage.get('coverage_complete') or not coverage.get('extraction_complete'):
            warnings.append('Collection coverage is incomplete; other evidence may be unavailable.')
        normalized = re.sub(r'[^\w\s]', '', question.lower()).strip()
        normalized = ' '.join(normalized.split())
        followup = _FOLLOWUPS.get(normalized)
        claims = []
        method = 'prior_evidence' if followup else 'lexical_search'
        if followup:
            claims = self._previous(session_id, collection_id, generation)
            if not claims:
                return self._result('needs_clarification', 'Which source or topic do you mean?',
                                    [], coverage, method, warnings)
        else:
            terms = _tokens(question) - {'it', 'that', 'this', 'those', 'them', 'more'}
            if not terms:
                return self._result('needs_clarification', 'Which source or topic do you mean?',
                                    [], coverage, 'clarification', warnings)
            # Require multiple content terms for compound queries. OR-search hits
            # with a shared generic word are not sufficient support. This is a
            # conservative lexical filter, not a semantic entailment check.
            required_overlap = min(len(terms), max(2, (len(terms) + 1) // 2))
            definition = bool(re.match(r'(?:what (?:is|are)\b|define\b|definition of\b)',
                                       normalized))
            records = []
            size = 0
            if coverage.get('coverage_complete') and coverage.get('extraction_complete'):
                for record in islice(self.store.records(collection_id), self.MAX_RECORDS + 1):
                    records.append(record)
                    size += len(record.get('text') or '')
                    if size > self.MAX_DIRECT_CHARS:
                        break
            if records and len(records) <= self.MAX_RECORDS and size <= self.MAX_DIRECT_CHARS:
                candidates = records
                method = 'direct_read'
            else:
                candidates = self.store.search(collection_id, question, limit=20)
            ranked = []
            seen = set()
            for candidate in candidates:
                eid = candidate.get('id')
                if eid in seen:
                    continue
                seen.add(eid)
                evidence = self._current(eid, collection_id, generation)
                if not evidence:
                    continue
                text = evidence.get('text') or ''
                low, notes = _quality(evidence)
                warnings.extend(notes)
                if low:
                    continue
                is_table_row = evidence.get('kind') == 'table_row'
                if is_table_row:
                    cells = (evidence.get('data') or {}).get('cells')
                    if not isinstance(cells, list):
                        cells = text.split('|')
                    # A whole-cell lexical lookup may return the literal row.
                    # It does not turn a model summary into a definition.
                    if definition or not any(_tokens(str(cell)) == terms for cell in cells):
                        continue
                # Bound excerpts without rewriting punctuation, spaces, or line breaks.
                excerpts = [text] if is_table_row else re.split(r'(?<=[.!?])\s+|\n\s*\n+', text)
                best = None
                for excerpt in excerpts:
                    overlap = terms & _tokens(excerpt)
                    if len(overlap) < required_overlap:
                        continue
                    start = 0
                    if len(excerpt) > self.MAX_QUOTE_CHARS:
                        match = next((m for m in re.finditer(r'\w+', excerpt)
                                      if _term(m.group().lower()) in overlap), None)
                        start = max(0, match.start() - 120) if match else 0
                    quote = excerpt[start:start + self.MAX_QUOTE_CHARS]
                    overlap_score = len(terms & _tokens(quote))
                    prose_score = 1 if is_table_row else _prose_score(quote, terms, definition)
                    score = (overlap_score, prose_score)
                    if (overlap_score >= required_overlap and prose_score
                            and (best is None or score > best[0])):
                        best = (score, quote)
                if best:
                    ranked.append((best[0], {'evidence_id': eid, 'quote': best[1]}))
            ranked.sort(key=lambda item: item[0], reverse=True)
            claims = [item[1] for item in ranked[:self.MAX_QUOTES]]

        citations = []
        for claim in claims:
            # Re-read for follow-ups too: cached locators/text are never authoritative.
            if not self.verify_claims([claim], collection_id)['valid']:
                continue
            evidence = self._current(claim['evidence_id'], collection_id, generation)
            if not evidence:
                continue
            low, notes = _quality(evidence)
            warnings.extend(notes)
            if low:
                continue
            citations.append({**claim, 'collection_id': collection_id, 'generation': generation,
                              'locator': dict(evidence.get('locator') or {}),
                              'source_label': _location(evidence.get('locator') or {})})
        if not followup:
            self._remember(session_id, collection_id, generation, question,
                           [{'evidence_id': c['evidence_id'], 'quote': c['quote']} for c in citations])
        if not citations:
            return self._result('insufficient_evidence',
                                'I could not find sufficient reliable evidence in the available indexed text.',
                                [], coverage, method, warnings)
        if followup == 'location':
            answer = 'Source locations:\n' + '\n'.join(_location(c['locator']) for c in citations)
        else:
            answer = ('Source excerpts (exact quotations; these may not answer every part of the question):\n'
                      + '\n'.join('“' + c['quote'] + '” [' + _location(c['locator']) + ']'
                                  for c in citations))
        return self._result('supported', answer, citations, coverage, method, warnings)

    @staticmethod
    def _result(status, answer, citations, coverage, method, warnings):
        warnings = list(dict.fromkeys(warnings))
        if warnings:
            # Keep all distinct diagnostics in JSON; speak one bounded summary.
            spoken = []
            if not coverage.get('coverage_complete') or not coverage.get('extraction_complete'):
                spoken.append('Collection coverage is incomplete; other evidence may be unavailable.')
            if any('OCR evidence is uncertain' in warning for warning in warnings):
                spoken.append('Some OCR evidence is uncertain; check the original source.')
            if any(warning not in spoken for warning in warnings):
                spoken.append('Source extraction has warnings; see the citation and coverage details.')
            answer += '\nWarning: ' + ' '.join(spoken)
        return {'status': status, 'answer': answer, 'citations': citations,
                'coverage': coverage, 'method': method, 'warnings': warnings}
