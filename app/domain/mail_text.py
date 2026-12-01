"""Bounded text extraction from untrusted HTML or plain mail."""
from html.parser import HTMLParser
import re

MAX_TEXT = 12000


class TextParser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.parts=[]; self.hidden=0
    def handle_starttag(self, tag, attrs):
        if tag.lower() in ('script','style','head'): self.hidden += 1
        elif not self.hidden and tag.lower() in ('p','div','br','li','tr'): self.parts.append('\n')
    def handle_endtag(self, tag):
        if tag.lower() in ('script','style','head') and self.hidden: self.hidden -= 1
        elif not self.hidden and tag.lower() in ('p','div','li','tr'): self.parts.append('\n')
    def handle_data(self, data):
        if not self.hidden: self.parts.append(data)


def clean_text(body):
    if not isinstance(body,str) or not body.strip(): return ''
    raw=body[:500000]
    if re.search(r'<(?:html|body|div|p|br|table|script|style|img)\b',raw,re.I):
        p=TextParser();p.feed(raw);raw=''.join(p.parts)
    raw=re.sub(r'[\u00ad\u034f\u200b-\u200f\u202a-\u202e\u2060-\u206f\ufeff]', '', raw)
    return re.sub(r'\s+', ' ', raw).strip()[:MAX_TEXT]
