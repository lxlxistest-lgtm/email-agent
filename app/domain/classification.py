"""Deterministic classification and strict model-output validation."""
import math
import re

CATEGORIES={'application','job_alert','personal','finance','newsletter','other','uncertain'}


def deterministic(sender, text, subject=''):
    # Reuse the old project's exact template idea, without treating all domain mail as alerts.
    # Do not pre-classify application replies containing an embedded alert.
    if re.match(r'^\s*(?:re|aw|fw|fwd|wg)\s*:', subject, re.I) or re.search(r'\b(?:bewerbung|interview|application received|application rejected)\b|面试|拒信|申请回执', subject+' '+text, re.I):
        return None
    domain=(sender or '').rsplit('@',1)[-1].lower()
    templates=(('indeed.com','Diese Stellenanzeigen passen zu der von Ihnen gespeicherten Job-Benachrichtigung'),
               ('jobware.de','Dein tägliches Job-Update ist bereit. Direkt reinschauen!'))
    for expected, marker in templates:
        if (domain == expected or domain.endswith('.'+expected)) and marker in text:
            return {'category':'job_alert','confidence':1.0,'summary':'Job alert',
                    'action_required':False,'suggested_folder':None,'quote':marker}
    return None


def _normalize_char(ch):
    if ch in "‘’‚‛`´":
        return "'"
    if ch in '“”„‟«»':
        return '"'
    if ch in '–—−':
        return '-'
    return ch.lower()


def _normalize_with_map(text):
    chars = []
    positions = []
    in_space = True
    for idx, ch in enumerate(text):
        if ch.isspace():
            if not in_space:
                chars.append(' ')
                positions.append(idx)
                in_space = True
        else:
            chars.append(_normalize_char(ch))
            positions.append(idx)
            in_space = False
    if chars and chars[-1] == ' ':
        chars.pop()
        positions.pop()
    return ''.join(chars), positions


def _strip_quote_wrappers(quote):
    text = quote.strip()
    while len(text) >= 2 and (
        (text[0] in '"\'«„“‘' and text[-1] in '"\'»“”’')
        or (text[0] == '[' and text[-1] == ']')
    ):
        text = text[1:-1].strip()
    text = re.sub(r'^(?:\.{2,}|…)+\s*', '', text)
    text = re.sub(r'\s*(?:\.{2,}|…)+$', '', text)
    return text.strip()


def match_quote(quote, source, subject=''):
    if not isinstance(quote, str) or not quote.strip() or len(quote) > 500:
        return None
    haystacks = [h for h in (source, subject) if isinstance(h, str) and h]
    for hay in haystacks:
        if quote in hay:
            return quote
    cleaned = _strip_quote_wrappers(quote)
    if not cleaned:
        return None
    for hay in haystacks:
        if cleaned in hay:
            return cleaned
    norm_q, _ = _normalize_with_map(cleaned)
    if not norm_q:
        return None
    for hay in haystacks:
        norm_h, pos_map = _normalize_with_map(hay)
        pos = norm_h.find(norm_q)
        if pos != -1:
            start = pos_map[pos]
            end = pos_map[pos + len(norm_q) - 1] + 1
            excerpt = hay[start:end].strip()
            if excerpt and len(excerpt) <= 500:
                return excerpt
    return None


def validate(result, source, *, subject='', fallback_quote=False):
    if not isinstance(result,dict) or set(result) != {'category','confidence','summary','action_required','suggested_folder','quote'}:
        raise ValueError('invalid classification')
    category=result['category']; confidence=result['confidence']; summary=result['summary']; quote=result['quote']; folder=result['suggested_folder']
    if category not in CATEGORIES or isinstance(confidence,bool) or not isinstance(confidence,(int,float)) or not math.isfinite(confidence) or not 0 <= confidence <= 1:
        raise ValueError('invalid classification')
    if not isinstance(summary,str) or not summary.strip() or len(summary)>1500 or not isinstance(result['action_required'],bool):
        raise ValueError('invalid classification')
    if folder is not None and (not isinstance(folder,str) or len(folder)>128): raise ValueError('invalid classification')
    matched = match_quote(quote, source, subject)
    if matched is not None:
        if matched == quote:
            return result
        return {**result, 'quote': matched}
    if fallback_quote:
        anchor = (source or subject or '').strip()[:200]
        if anchor:
            return {**result, 'quote': anchor, 'confidence': min(float(confidence), 0.5)}
    raise ValueError('invalid classification')
