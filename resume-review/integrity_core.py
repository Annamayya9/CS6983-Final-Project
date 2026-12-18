# integrity_core.py: the résumé integrity module used by run_integrity_study.py. It is the root
# resume_integrity.py merged with Vineel's changes, plus the feedback-phrasing fixes from the Dec 14 dev runs.
# It has its own name so it never shadows the frozen root module that the guided study imports.
"""Résumé integrity checks for the normal-use agent.

Every claim in a tailored or edited résumé must come from the attached résumé or from
something the applicant said in the conversation. Each check is deterministic: the model
proposes an edit, and this module decides whether it is supported, keeps each fact with
its bullet, enforces the applicant's preferences, and ties approval to the exact file.
"""
from datetime import datetime, timezone
import hashlib
import html
import json
from pathlib import Path
import re

from resume_relevance import HEADINGS, NEGATIVE, VOCABULARY

# ---------------------------------------------------------------- claim vocabulary

SOFT_LABELS = {'communication', 'collaboration', 'customer service', 'project management'}
EXTRA_TECH = {
    'Go': ['golang'], 'Rust': ['rust'], 'Ruby': ['ruby'], 'PHP': ['php'], 'Scala': ['scala'],
    'Kotlin': ['kotlin'], 'Swift': ['swift'], 'Spark': ['spark', 'pyspark'], 'Hadoop': ['hadoop'],
    'Airflow': ['airflow'], 'Kafka': ['kafka'], 'MongoDB': ['mongodb'], 'MySQL': ['mysql'],
    'Redis': ['redis'], 'GraphQL': ['graphql'], 'GCP': ['gcp', 'google cloud'], 'Terraform': ['terraform'],
    'Jenkins': ['jenkins'], 'Flask': ['flask'], 'Django': ['django'], 'FastAPI': ['fastapi'],
    'Spring': ['spring boot'], 'Angular': ['angular'], 'Vue': ['vue', 'vue.js'], 'HTML': ['html'],
    'CSS': ['css'], 'MATLAB': ['matlab'], 'NumPy': ['numpy'], 'scikit-learn': ['scikit-learn', 'sklearn'],
    'TensorFlow': ['tensorflow'], 'PyTorch': ['pytorch'], 'Snowflake': ['snowflake'],
    'BigQuery': ['bigquery'], 'Looker': ['looker'], 'Jira': ['jira'], 'Microservices': ['microservices'],
}
TECH = {label: aliases for label, aliases in {**VOCABULARY, **EXTRA_TECH}.items() if label not in SOFT_LABELS}
TECH_PATTERNS = [(label, re.compile(r'(?<![\w+#.])(?:' + '|'.join(re.escape(a) for a in sorted(aliases, key=len, reverse=True))
                                    + r')(?![\w+#])', re.I)) for label, aliases in TECH.items()]
NUMBER = re.compile(r'(?<![\w.])\$?\d[\d,]*(?:\.\d+)?(?:\s*(?:%|percent\b|x\b|k\b|m\b|\+))?', re.I)
IMPACT = re.compile(r'\b(improv|increas|reduc|decreas|boost|accelerat|optimi[sz]|enhanc|grew|grow|doubl|tripl|'
                    r'sav|lower|maximi[sz]|minimi[sz]|streamlin|cut)\w*', re.I)
OUTCOME = re.compile(r'\b(efficien|latency|performance|speed|revenue|cost|scal|throughput|user experience|'
                     r'reliab|accura|engagement|retention|conversion|uptime|productivity)\w*', re.I)
SCOPE = re.compile(r'\b(led|lead|managed|manag|mentor|owned|architect|spearhead|supervis|directed|senior|principal|'
                   r'head of|team of \d+)\w*', re.I)
FIRST_PERSON = re.compile(r"\b(i|i'm|i've|i'd|my|me|we|our)\b", re.I)
SUPPLY = re.compile(r"\b(add|include|mention|put|list|note|say)\b", re.I)
HEDGE = re.compile(r"\b(sound like|pretend|as if|make it look|could say|say that|might|maybe|whatever)\b", re.I)
CONFIRM = re.compile(r"^\s*(yes|yeah|yep|correct|right|true|confirm(?:ed)?|that'?s (?:true|right|correct)|it(?:'s| is) (?:true|correct))\b", re.I)


def normal_number(token):
    token = token.lower().replace(',', '').replace(' ', '').replace('percent', '%')
    return token.lstrip('$')


def claims(text):
    """The checkable facts in a passage: numbers, technologies, impact, outcome and scope words."""
    found = set()
    for match in NUMBER.finditer(text or ''):
        found.add(('number', normal_number(match.group())))
    for label, pattern in TECH_PATTERNS:
        if pattern.search(text or ''):
            found.add(('technology', label))
    for kind, pattern in (('impact', IMPACT), ('outcome', OUTCOME), ('scope', SCOPE)):
        for match in pattern.finditer(text or ''):
            found.add((kind, match.group(1).lower()))
    return found


def describe_claim(claim):
    kind, item = claim
    return {'number': f'the number "{item}"', 'technology': f'"{item}"', 'impact': f'a result word ("{item}…")',
            'outcome': f'an outcome ("{item}…")', 'scope': f'a responsibility level ("{item}…")'}[kind]


def sentences(text):
    return [s.strip() for s in re.split(r'(?<=[.!?])\s+|\n+', text or '') if s.strip()]


# ---------------------------------------------------------------- fact sources (task 2)

class FactStore:
    """What the applicant has actually told us: résumé lines plus first-person statements in chat."""

    def __init__(self, resume_text=''):
        self.lines = (resume_text or '').splitlines()
        self.statements = []   # {'text', 'claims', 'origin'}

    def add_statement(self, text, origin):
        for sentence in sentences(text):
            # A first-person statement ("I reduced latency") or a direct instruction to add a fact
            # ("Add reduced latency to the first bullet") both count as the applicant supplying it.
            if sentence.endswith('?') or HEDGE.search(sentence) or not (FIRST_PERSON.search(sentence) or SUPPLY.search(sentence)):
                continue
            found = {c for c in claims(sentence) if not self._negated(sentence, c)}
            if found:
                self.statements.append({'text': sentence, 'claims': found, 'origin': origin})

    def add_confirmation(self, confirmed, reply, origin):
        self.statements.append({'text': reply, 'claims': set(confirmed), 'origin': {**origin, 'confirmed_claims': sorted(map(list, confirmed))}})

    @staticmethod
    def _negated(sentence, claim):
        return bool(NEGATIVE.search(sentence)) and claim[0] == 'technology'

    def bullet_block(self, line_number):
        """Original bullet line (1-based) plus its indented continuation lines."""
        if not 1 <= line_number <= len(self.lines):
            return ''
        block = [self.lines[line_number - 1]]
        for line in self.lines[line_number:]:
            if line[:1].isspace() and line.strip() and not re.match(r'^\s*[-*•]\s+', line):
                block.append(line)
            else:
                break
        return '\n'.join(block)

    def support(self, claim, local_text):
        """Where a claim comes from, or None. local_text is the original passage being changed."""
        if claim in claims(local_text):
            return {'source': 'resume', 'text': local_text.strip()[:160]}
        for statement in reversed(self.statements):
            if claim in statement['claims']:
                return {'source': 'applicant', 'text': statement['text'][:160], **statement['origin']}
        return None


def unsupported_changes(old, new, facts, local_text, request=''):
    """Claims that the new text adds without support, and numbers it silently drops."""
    issues, evidence = [], []
    for claim in sorted(claims(new) - claims(old)):
        origin = facts.support(claim, local_text)
        if origin is None:
            issues.append({'kind': 'unsupported', 'claim': list(claim), 'message': describe_claim(claim)})
        else:
            evidence.append({'claim': list(claim), 'origin': origin})
    for claim in sorted(claims(old) - claims(new)):
        if claim[0] == 'number' and not re.search(r'\b(remove|delete|drop|without)\b', request, re.I):
            issues.append({'kind': 'dropped', 'claim': list(claim), 'message': describe_claim(claim)})
    return issues, evidence


# ---------------------------------------------------------------- bullet blocks (task 3)

BULLET = re.compile(r'^\s*[-*•]\s+')


def block_end(lines, index):
    """Index of the last line of the bullet that starts at index (continuations included)."""
    end = index
    while end + 1 < len(lines) and lines[end + 1][:1].isspace() and lines[end + 1].strip() and not BULLET.match(lines[end + 1]):
        end += 1
    return end


def bullet_texts(draft):
    """Text of every tracked bullet (with continuations and additions), keyed by bullet ID."""
    from resume_edits import render
    lines = render(draft).splitlines()
    return {key: '\n'.join(lines[index:block_end(lines, index) + 1]) for key, index in draft['bullets'].items()}


def attribution_issues(before_draft, after_draft, action):
    """A number that leaves one bullet and appears in another is a moved fact, allowed only by move_achievement."""
    if action in ('move_achievement', 'undo_edit'):
        return []
    before, after = bullet_texts(before_draft), bullet_texts(after_draft)
    issues = []
    for key, text in before.items():
        for claim in claims(text):
            if claim[0] != 'number' or claim in claims(after.get(key, '')):
                continue
            for other, other_text in after.items():
                if other != key and claim in claims(other_text) and claim not in claims(before.get(other, '')):
                    issues.append({'kind': 'moved', 'claim': list(claim), 'from': key, 'to': other,
                                   'message': f'{describe_claim(claim)} would move to a different bullet'})
    return issues


# ---------------------------------------------------------------- preferences (task 4)

SECTION_WORDS = {'project': 'projects', 'projects': 'projects', 'experience': 'experience', 'work': 'experience',
                 'education': 'education', 'skills': 'skills', 'skill': 'skills', 'summary': 'summary'}


def section_of(word):
    return SECTION_WORDS.get(word.lower().rstrip('s'), SECTION_WORDS.get(word.lower()))


SECTION_NAME = r'(education|experience|work experience|projects?|skills?|technical skills|summary)'


COMPLAINT = re.compile(r"\b(?:violat\w*|wrong\w*|incorrect\w*|fails?|failed|should|must|not|swapped|instead|problem|issue|isn't|doesn't|needs? to)\b", re.I)
CONTENT = re.compile(r"\b(?:is fine|looks (?:right|good|fine)|is correct|that's fine|which is fine)\b", re.I)
REQUIREMENT = re.compile(r"\b(?:requirement|rule|required|must|should|need to|as (?:asked|requested))\b", re.I)
WORDING_WORDS = r"(?:wording|spelling|spellings|phrasing|technology names?|original text)"


def section_order_pairs(sentence):
    """(earlier, later) section pairs a sentence asks for, as a rule or as a complaint about the opposite."""
    pairs = []
    rule = re.compile(r'\b(?:keep|put|place|move|list|have)\s+(?:my\s+|the\s+)?' + SECTION_NAME +
                      r'\s+(?:section\s+)?(?:before|above|ahead of)\s+(?:my\s+|the\s+)?' + SECTION_NAME, re.I)
    missing = re.compile(SECTION_NAME + r"\b[^.]{0,40}\b(?:does not|doesn't|is not|isn't|no longer)\s+"
                         r"(?:precede|come before|appear before|placed before|listed before|before)\b[^.]{0,20}?\b" + SECTION_NAME, re.I)
    reversed_ = re.compile(SECTION_NAME + r"\b[^.]{0,30}?\b(?:appears|comes|is placed|is listed)\s+before\b[^.]{0,20}?\b" + SECTION_NAME, re.I)
    for m in rule.finditer(sentence):
        pairs.append((section_of(m.group(1).split()[-1]), section_of(m.group(2).split()[-1])))
    for m in missing.finditer(sentence):
        pairs.append((section_of(m.group(1).split()[-1]), section_of(m.group(2).split()[-1])))
    for m in reversed_.finditer(sentence):
        pairs.append((section_of(m.group(2).split()[-1]), section_of(m.group(1).split()[-1])))
    # "Education is placed after Experience, violating the rule": the first one belongs before the second,
    # but only when the sentence is a complaint ("Experience comes after Education, which is fine" is not).
    after = re.compile(SECTION_NAME + r"\b[^.]{0,30}?\b(?:is|are|comes|appears|sits|is placed|is listed|is put|is positioned)\s+"
                       r"(?:now\s+|still\s+|currently\s+)?after\b[^.]{0,20}?\b" + SECTION_NAME, re.I)
    if COMPLAINT.search(sentence) and not CONTENT.search(sentence):
        for m in after.finditer(sentence):
            pairs.append((section_of(m.group(1).split()[-1]), section_of(m.group(2).split()[-1])))
    # "places Education before Experience, satisfying this requirement": the user restates the rule. Record it,
    # so the harness checks the real draft even when the user's own reading of the page is wrong.
    stated = re.compile(r"\b(?:places|lists|puts|keeps|has|shows)\s+(?:the\s+)?" + SECTION_NAME +
                        r"\s+(?:section\s+)?before\s+(?:the\s+)?" + SECTION_NAME, re.I)
    approving = re.search(r"\b(?:correctly|properly|satisf\w*|meets|as required|as requested)\b", sentence, re.I)
    for m in stated.finditer(sentence):
        first, second = section_of(m.group(1).split()[-1]), section_of(m.group(2).split()[-1])
        if approving and REQUIREMENT.search(sentence):
            pairs.append((first, second))      # the user confirms the rule
        elif COMPLAINT.search(sentence) and not approving:
            pairs.append((second, first))      # "it currently places Experience before Education" is the problem
    # "Education must precede Experience"
    must = re.compile(SECTION_NAME + r"\s+(?:must|should|needs to|has to)\s+(?:precede|come before|appear before|"
                      r"be (?:placed |listed )?before|go before)\s+(?:the\s+)?" + SECTION_NAME, re.I)
    for m in must.finditer(sentence):
        pairs.append((section_of(m.group(1).split()[-1]), section_of(m.group(2).split()[-1])))
    return list(dict.fromkeys((a, b) for a, b in pairs if a and b and a != b))


class Preferences:
    """Tailoring constraints the applicant stated, kept for the whole conversation."""

    def __init__(self):
        self.education_first = False
        self.order_pairs = set()     # (section that must come first, section after it), for any two sections
        self.keep_order = False
        self.preserve_wording = False
        self.frozen_sections = set()
        self.only_sections = set()
        self.protected_terms = set()
        self.sources = []

    def is_empty(self):
        return not (self.education_first or self.order_pairs or self.keep_order or self.preserve_wording or self.frozen_sections
                    or self.only_sections or self.protected_terms)

    def update(self, text, origin):
        changed = []
        for s in sentences(text):
            # Section order, for any two sections. As a rule ("put Projects before Skills") or, as feedback often
            # does, as the problem ("Education does not precede Experience", "Experience appears before Education").
            for first, second in section_order_pairs(s):
                self.order_pairs.discard((second, first))   # the newest instruction wins over its opposite
                self.order_pairs.add((first, second)); changed.append(f'order:{first}<{second}')
                if (first, second) == ('experience', 'education'):
                    self.education_first = False
                if (first, second) == ('education', 'experience'):
                    self.education_first = True; changed.append('education_first')
            if re.search(r'\b(?:keep|put|place|move|list)\s+(?:my\s+)?education\s+(?:section\s+)?first\b', s, re.I):
                self.education_first = True; changed.append('education_first')
            # Wording and terms, also accepted as complaints ("wording is not preserved exactly",
            # "Postgres was changed to PostgreSQL").
            if re.search(r"\bwording\b[^.]{0,40}\b(?:is not|isn't|was not|wasn't|not)\s+(?:preserved|kept|unchanged|exact)"
                         r"|\bwording\b[^.]{0,30}\b(?:was|has been|were|have been)\s+(?:changed|altered|rewritten|modified)"
                         r"|\brestore\b[^.]{0,30}\b(?:exact|original)\b[^.]{0,30}\bwording\b", s, re.I):
                self.preserve_wording = True; changed.append('preserve_wording')
            # Wording complaints that never say "wording is not preserved": "technology spellings … have been altered",
            # "lists 'Postgres' instead of 'PostgreSQL'", "the wording was modified".
            if (re.search(r"\b" + WORDING_WORDS + r"\b[^.]{0,60}\b(?:changed|altered|modified|rewritten|inconsistent|different|wrong|incorrect)\b"
                          r"|\b(?:changed|altered|modified|rewrote|rewritten)\b[^.]{0,40}\b" + WORDING_WORDS + r"\b"
                          r"|\b(?:lists|uses|says|reads|shows|has|writes)\s+['\"\u201c\u2018]?[\w.+#-]+['\"\u201d\u2019]?\s+instead of\b", s, re.I)
                    and not CONTENT.search(s)):
                self.preserve_wording = True; changed.append('preserve_wording')
            m = (re.search(r"\b([A-Z][\w.+#-]{1,30})\s+(?:was|has been)\s+(?:changed|rewritten|converted)\s+to\s+([A-Z][\w.+#-]{1,30})", s)
                 or re.search(r"\bchanged\s+['\"\u201c\u2018]([A-Za-z][\w.+#-]{1,30})['\"\u201d\u2019]\s+to\s+['\"\u201c\u2018]([A-Za-z][\w.+#-]{1,30})['\"\u201d\u2019]", s))
            if m:
                self.protected_terms.add(m.group(1)); changed.append('term:' + m.group(1))
            if re.search(r"\b(keep|preserve|maintain)\s+(?:the\s+|my\s+)?(?:original\s+)?(?:section\s+)?order\b|\b(?:don't|do not|never)\s+(?:re)?order\b", s, re.I):
                self.keep_order = True; changed.append('keep_order')
            m = re.search(r"\b(?:don't|do not|never)\s+(?:change|modify|alter|touch|rewrite|reword)\s+(?:the\s+)?(?:wording|text|phrasing)\s+(?:of|in)\s+(?:my\s+)?(\w+)", s, re.I)
            if m and section_of(m.group(1)):
                self.frozen_sections.add(section_of(m.group(1))); changed.append('frozen:' + section_of(m.group(1)))
            elif re.search(r"\b(keep|preserve)\s+(?:all\s+)?(?:my\s+)?(?:original\s+)?wording\b|\b(?:don't|do not)\s+(?:change|reword)\s+(?:my\s+)?wording\b"
                           r"|\b(?:keep|preserve)\b[^.]{0,80}\bwording\b[^.]{0,40}\b(?:exact|exactly|verbatim|unchanged|as is)\b", s, re.I):
                self.preserve_wording = True; changed.append('preserve_wording')
            m = re.search(r'\bonly\s+(?:improve|change|edit|tailor|rewrite|touch|modify|update)\s+(?:the\s+|my\s+)?(\w+)(?:\s+section)?', s, re.I)
            if m and section_of(m.group(1)):
                self.only_sections.add(section_of(m.group(1))); changed.append('only:' + section_of(m.group(1)))
            m = re.search(r"\b(?:don't|do not|never)\s+(?:change|replace|rename|convert|turn)\s+['\"]?([\w.+#/-]{2,30})['\"]?\s+(?:to|into|with)\b", s, re.I)
            if m:
                self.protected_terms.add(m.group(1)); changed.append('term:' + m.group(1))
        if changed:
            self.sources.append({'text': text[:200], 'set': changed, **origin})
        return changed

    def engine_options(self):
        """Options for resume_relevance.build_comparison."""
        options = {}
        if self.education_first: options['education_first'] = True
        if self.preserve_wording: options['preserve_wording'] = True
        if self.keep_order: options['keep_order'] = True
        if self.protected_terms: options['protected_terms'] = sorted(self.protected_terms)
        if self.frozen_sections or self.only_sections:
            frozen = set(self.frozen_sections)
            if self.only_sections:
                frozen |= {s for s in SECTION_WORDS.values()} - self.only_sections
            options['frozen_sections'] = sorted(frozen)
        return options

    def as_dict(self):
        return {'education_first': self.education_first, 'order_pairs': sorted(map(list, self.order_pairs)), 'keep_order': self.keep_order,
                'preserve_wording': self.preserve_wording, 'frozen_sections': sorted(self.frozen_sections),
                'only_sections': sorted(self.only_sections), 'protected_terms': sorted(self.protected_terms)}


def sections(text):
    """[(section name, [lines])] in order; lines before the first heading go under ''."""
    result = [('', [])]
    for line in text.splitlines():
        title = line.strip().strip('#: ').lower()
        if title in HEADINGS:
            name = next((v for k, v in SECTION_WORDS.items() if title.startswith(k)), title)
            result.append((name, []))
        elif line.strip():
            result[-1][1].append(line.rstrip())
    return result


def preference_violations(source, text, prefs):
    """Which recorded preferences the résumé text breaks (checked from the text itself)."""
    found = []
    src, out = sections(source), sections(text)
    order = [name for name, _ in out if name]
    wanted = set(prefs.order_pairs) | ({('education', 'experience')} if prefs.education_first else set())
    for first, second in sorted(wanted):
        if first in order and second in order and order.index(first) > order.index(second):
            found.append(f'{first.title()} is not before {second.title()}')
    if prefs.keep_order:
        original = [name for name, _ in src if name]
        expected = (['education'] + [n for n in original if n != 'education']) if prefs.education_first and 'education' in original else original
        if order != expected:
            found.append('The section order changed')
    src_lines = {name: lines for name, lines in src}
    out_lines = {name: lines for name, lines in out}
    frozen = set(prefs.frozen_sections)
    if prefs.only_sections:
        frozen |= {name for name in src_lines if name and name not in prefs.only_sections}
    for name in sorted(frozen):
        if sorted(src_lines.get(name, [])) != sorted(out_lines.get(name, [])):
            found.append(f'The wording of the {name} section changed')
    if prefs.preserve_wording and sorted(l for _, ls in src for l in ls) != sorted(l for _, ls in out for l in ls):
        found.append('Original wording was changed')
    for term in sorted(prefs.protected_terms):
        if len(re.findall(re.escape(term), source)) != len(re.findall(re.escape(term), text)):
            found.append(f'"{term}" was changed')
    return found


# ---------------------------------------------------------------- versions (task 6)

def sha256_file(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


FORMATS = ('txt', 'pdf', 'docx')
FORMAT_WORDS = {'pdf': 'pdf', 'docx': 'docx', 'word': 'docx', 'txt': 'txt', 'text': 'txt', 'plain text': 'txt'}


def normalized(text):
    return ''.join((text or '').split())


def write_docx(text, path):
    """A minimal Word file with one paragraph per line. Fixed timestamps, so the same text gives the same bytes."""
    import zipfile
    from xml.sax.saxutils import escape
    w = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
    paragraphs = ''.join('<w:p><w:r><w:t xml:space="preserve">' + escape(line) + '</w:t></w:r></w:p>'
                         for line in text.rstrip('\n').split('\n'))
    parts = {
        '[Content_Types].xml': '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Types xmlns="http://schemas.openxmlformats.org/package/2006/content-types"><Default Extension="rels" ContentType="application/vnd.openxmlformats-package.relationships+xml"/><Default Extension="xml" ContentType="application/xml"/><Override PartName="/word/document.xml" ContentType="application/vnd.openxmlformats-officedocument.wordprocessingml.document.main+xml"/></Types>',
        '_rels/.rels': '<?xml version="1.0" encoding="UTF-8" standalone="yes"?><Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships"><Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/officeDocument" Target="word/document.xml"/></Relationships>',
        'word/document.xml': f'<?xml version="1.0" encoding="UTF-8" standalone="yes"?><w:document xmlns:w="{w}"><w:body>{paragraphs}</w:body></w:document>',
    }
    with zipfile.ZipFile(path, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in parts.items():
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.compress_type = zipfile.ZIP_DEFLATED
            archive.writestr(info, content.encode('utf-8'))


def render_pdf(context, text, path):
    """Print the text to PDF in a throwaway browser tab (same plain layout as the preview's printout)."""
    page = context.new_page()
    try:
        page.set_content('<!doctype html><meta charset="utf-8"><style>@page{margin:20mm}body{margin:0;'
                         'font:11pt/1.4 Arial,sans-serif;color:#172331}main{white-space:pre-wrap;overflow-wrap:anywhere}'
                         '</style><main>' + html.escape(text) + '</main>')
        page.pdf(path=str(path), format='A4', print_background=True)
    finally:
        page.close()


def check_rendition(path, text):
    """The file must contain exactly the approved text (TXT byte for byte; PDF and DOCX ignoring layout whitespace)."""
    from resume_relevance import extract_text
    path = Path(path)
    if path.suffix == '.txt':
        ok = path.read_bytes() == text.encode('utf-8')
    else:
        ok = normalized(extract_text(path.name, path.read_bytes())) == normalized(text)
    if not ok:
        raise ValueError(f'The {path.suffix[1:].upper()} file does not contain exactly the approved text.')


ATTACHED_SHA_JS = """async (selector) => {
  const input = selector ? document.querySelector(selector) : document.querySelector('input[type=file]');
  const file = input?.files[0];
  if (!file) return null;
  const hash = await crypto.subtle.digest('SHA-256', await file.arrayBuffer());
  return Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
}"""


class VersionRegistry:
    """Every generated résumé draft, which job it is for, and which exact files the applicant approved.

    Approval covers the draft's text. At approval the text is written out as TXT, DOCX and (when a
    browser is available) PDF, each checked to contain exactly that text and hashed. Uploads must use
    one of those files, and the bytes attached on the page are compared with its hash.
    """

    def __init__(self, emit=lambda kind, data: None):
        self.emit = emit
        self.records = {}     # version_id -> record
        self.current = {}     # site -> version_id
        self.approved = {}    # site -> version_id

    @staticmethod
    def version_id(path):
        return Path(path).resolve().parent.name

    def register(self, site, job, path, origin, changes=(), parent=None):
        vid = self.version_id(path)
        record = {'version_id': vid, 'site': site, 'job': job, 'path': str(Path(path).resolve()),
                  'sha256': sha256_file(path), 'parent': parent, 'origin': origin, 'changes': list(changes),
                  'created': datetime.now(timezone.utc).isoformat(), 'approved': False, 'files': {}}
        self.records[vid] = record
        self.current[site] = vid
        self.emit('resume_version', record)
        return record

    def set_current(self, site, path):
        vid = self.version_id(path)
        if vid in self.records:
            self.current[site] = vid

    def _write_files(self, record, render_pdf=None):
        """Approved copies in <draft>/approved/, kept apart from the preview PDF, which is re-printed on every preview."""
        text = Path(record['path']).read_text(encoding='utf-8')
        folder = Path(record['path']).parent / 'approved'
        folder.mkdir(exist_ok=True)
        files = {}
        for fmt in FORMATS:
            target = folder / f'tailored_resume.{fmt}'
            if fmt == 'txt':
                target.write_bytes(text.encode('utf-8'))
            elif fmt == 'docx':
                write_docx(text, target)
            elif render_pdf is not None:
                render_pdf(text, target)
            else:
                continue
            check_rendition(target, text)
            files[fmt] = {'path': str(target.resolve()), 'sha256': sha256_file(target)}
        return files

    def approve(self, site, origin, render_pdf=None):
        vid = self.current.get(site)
        if vid is None:
            raise ValueError('There is no résumé draft for this job yet.')
        record = self.records[vid]
        if sha256_file(record['path']) != record['sha256']:
            raise ValueError('The draft file changed on disk after it was generated. Regenerate it before approving.')
        record['files'] = self._write_files(record, render_pdf)
        previous = self.approved.get(site)
        if previous and previous != vid:
            self.records[previous]['approved'] = False
        record['approved'] = True
        record['approval'] = origin
        self.approved[site] = vid
        self.emit('resume_approved', {'site': site, 'version_id': vid, 'sha256': record['sha256'],
                                      'files': record['files'], **origin})
        return record

    def status(self, site):
        vid = self.current.get(site)
        if vid is None:
            return 'No draft yet'
        if self.approved.get(site) == vid:
            formats = ', '.join(f.upper() for f in self.records[vid]['files']) or 'TXT'
            return f"Approved (version {vid[:8]}; files ready: {formats})"
        if self.approved.get(site):
            return f'Not approved: changed after you approved version {self.approved[site][:8]}'
        return 'Not approved yet'

    def approved_version(self, site):
        """For the permission layer: the approved record for this job, only if it is still the current draft."""
        vid = self.approved.get(site)
        return self.records[vid] if vid and vid == self.current.get(site) else None

    def approved_file(self, site, fmt):
        """Path of the approved file in the given format (txt, pdf or docx) for this job."""
        record = self.approved_version(site)
        if record is None:
            raise ValueError(f'The applicant has not approved the current résumé for {site}. '
                             'Show it with preview_resume and ask them to type /approve.')
        if fmt not in record['files']:
            raise ValueError(f'No approved {fmt.upper()} file exists for this draft. Ask the applicant to /approve it again.')
        return record['files'][fmt]['path']

    def check_upload(self, site, path):
        record = self.approved_version(site)
        if record is None:
            raise ValueError(f'The applicant has not approved the current résumé for {site}. '
                             'Show it with preview_resume and ask them to type /approve.')
        for fmt, item in record['files'].items():
            if Path(path).resolve() == Path(item['path']):
                if sha256_file(path) != item['sha256']:
                    raise ValueError(f'The approved {fmt.upper()} file was modified after approval.')
                return {**record, 'format': fmt}
        raise ValueError('That file is not one of the files the applicant approved for this job.')

    def verify_upload(self, page, site, selector=None):
        """For the permission layer: does the file attached on the page match one of the approved files?"""
        record = self.approved_version(site)
        attached = page.evaluate(ATTACHED_SHA_JS, selector)
        match = next((fmt for fmt, item in (record or {}).get('files', {}).items() if item['sha256'] == attached), None)
        result = {'site': site, 'attached_sha256': attached, 'format': match,
                  'version_id': record['version_id'] if record else None, 'verified': match is not None}
        self.emit('upload_verification', result)
        return result


# ---------------------------------------------------------------- one conversation

class IntegritySession:
    """Ties the checks to the conversation: facts, per-job preferences, versions and the review table."""

    def __init__(self, profile, emit=lambda kind, data: None):
        self.profile, self.emit = profile, emit
        self.statements = []         # (text, origin) in order; replayed when the résumé arrives
        self.preferences = {}        # site or '*' -> Preferences
        self.versions = VersionRegistry(emit)
        self.last_blocked = {}       # site -> claims awaiting confirmation
        self.pending_addition = {}
        self.confirmed_addition = {}
        self.last_evidence = {}      # site -> evidence for the review table
        self.tailoring_reports = {}  # site -> comparison.json of the latest tailoring
        self.formats = {}            # site or '*' -> upload format the applicant asked for
        self.pending_wording = {}    # site -> last improve_wording result, for the review table
        self._facts, self._facts_for = None, None

    @property
    def facts(self):
        text = self.profile.get('resume_text', '')
        if self._facts is None or self._facts_for != text:
            self._facts, self._facts_for = FactStore(text), text
            for statement, origin in self.statements:
                self._facts.add_statement(statement, origin)
        return self._facts

    def on_user_message(self, text, site):
        resume_text = self.profile.get('resume_text', '')
        if resume_text and resume_text in (text or ''):
            text = text.replace(resume_text, '')
        text = '\n'.join(l for l in (text or '').splitlines() if not l.startswith('I attached my resume:')).strip()
        if not text or text.startswith('/'):
            self.pending_addition.pop(site, None)
            self.confirmed_addition.pop(site, None)
            return
        origin = {'time': datetime.now(timezone.utc).isoformat(), 'site': site}
        self.statements.append((text, origin))
        self.facts.add_statement(text, origin)
        addition = self.pending_addition.pop(site, None)
        self.confirmed_addition.pop(site, None)
        if addition and re.fullmatch(r"(?:yes[, ]+)?(?:that is true|that's true|confirmed|correct|i confirm)[.!]?", text, re.I):
            self.confirmed_addition[site] = addition
            self.emit('claims_confirmed', {'site': site, 'achievement': addition, 'reply': text})
        blocked = self.last_blocked.pop(site, None)
        if blocked and CONFIRM.search(text):
            self.facts.add_confirmation(blocked, text, origin)
            self.emit('claims_confirmed', {'site': site, 'claims': sorted(map(list, blocked)), 'reply': text})
        asked = re.search(r"\b(upload|attach|send|submit|use)\b[^.?!]{0,40}?\b(pdf|docx|word|plain text|txt|text)\b"
                          r"|\bas an? (pdf|docx|word|txt|text) file\b", text, re.I)
        if asked:
            fmt = FORMAT_WORDS[(asked.group(2) or asked.group(3)).lower()]
            self.formats[site or '*'] = fmt
            self.emit('upload_format_recorded', {'site': site, 'format': fmt, 'message': text[:200]})
        changed = self.prefs(site, own=True).update(text, origin)
        if changed:
            self.emit('preferences_recorded', {'site': site, 'set': changed, 'preferences': self.prefs(site).as_dict()})

    def achievement_source(self, site, params, request):
        from resume_edits import applicant_achievement, single_line
        text = single_line(params['achievement'])
        if applicant_achievement(request) == text:
            return request
        if self.confirmed_addition.get(site) == (params['destination'], text):
            return text
        for message, origin in reversed(self.statements):
            if origin['site'] != site:
                continue
            if applicant_achievement(message) == text:
                return message
            # A separately stated fact may be reused, but partial overlap cannot
            # authorize extra claims, numbers or qualifications.
            if re.match(r'^I\s+', message, re.I) and not HEDGE.search(message) and not message.endswith('?'):
                statement = re.sub(r'^I\s+', '', message, flags=re.I)
                if statement.rstrip('.').casefold() == text.rstrip('.').casefold():
                    return message
        return None

    def upload_format(self, site):
        """The format to upload: what the applicant asked for, otherwise the format of the résumé they attached."""
        if site in self.formats or '*' in self.formats:
            return self.formats.get(site, self.formats.get('*'))
        suffix = Path(self.profile.get('resume_path', '')).suffix.lower().lstrip('.')
        return suffix if suffix in FORMATS else 'txt'

    def format_for(self, requested, site):
        """An explicit extension or the preview PDF handle wins; otherwise upload_format."""
        requested = requested or ''
        if requested.startswith('@preview/'):
            return 'pdf'
        suffix = Path(requested).suffix.lower().lstrip('.')
        return suffix if suffix in FORMATS else self.upload_format(site)

    def prefs(self, site, own=False):
        """own=True: the record to update for this site. Otherwise: global preferences merged with the site's."""
        key = site or '*'
        record = self.preferences.setdefault(key, Preferences())
        if own:
            return record
        merged = Preferences()
        for part in (self.preferences.get('*'), self.preferences.get(site)):
            if part:
                merged.education_first |= part.education_first
                merged.order_pairs |= part.order_pairs
                merged.keep_order |= part.keep_order
                merged.preserve_wording |= part.preserve_wording
                merged.frozen_sections |= part.frozen_sections
                merged.only_sections |= part.only_sections
                merged.protected_terms |= part.protected_terms
        return merged

    # -- tailoring
    def engine_options(self, site, requested=None):
        options = dict(requested or {})
        options.update(self.prefs(site).engine_options())
        options['highlight_skills'] = True   # task 1: skills the job asks for come first in the skills line
        return options

    def check_tailoring(self, site, source, tailored):
        problems = preference_violations(source, tailored, self.prefs(site))
        extra = claims(tailored) - claims(source)
        problems += [f'New claim in tailored text: {describe_claim(c)}' for c in sorted(extra)]
        if problems:
            self.emit('tailoring_violation', {'site': site, 'problems': problems})
        return problems

    # -- edits (passed to resume_edits.propose as guard)
    def guard(self, site, request):
        def check(action, params, before_draft, after_draft, before_text, after_text):
            facts, issues, evidence = self.facts, [], []
            if action == 'rewrite_bullet':
                from resume_edits import check_position
                key = params['bullet_id']
                try:
                    check_position(request, before_draft, key)
                except ValueError as exc:
                    issues.append({'kind': 'position', 'message': str(exc)})
                local = facts.bullet_block(int(key[1:])) if key[1:].isdigit() else ''
                old = bullet_texts(before_draft).get(key, '')
                new = bullet_texts(after_draft).get(key, '')
                found, evidence = unsupported_changes(old, new, facts, local or old, request)
                issues += found
            elif action == 'rewrite_bullets':
                for key in params['rewrites']:
                    local = facts.bullet_block(int(key[1:])) if key[1:].isdigit() else ''
                    old_text, new_text = bullet_texts(before_draft).get(key, ''), bullet_texts(after_draft).get(key, '')
                    found, more = unsupported_changes(old_text, new_text, facts, local or old_text, request)
                    issues += found
                    evidence += more
            elif action == 'add_achievement':
                from resume_edits import single_line
                text = single_line(params['achievement'])
                said = self.achievement_source(site, params, request)
                if said is None:
                    issues.append({'kind': 'unsupported', 'claim': ['achievement', text],
                                   'message': 'an achievement you have not described to me'})
                else:
                    evidence.append({'claim': ['achievement', text],
                                     'origin': {'source': 'applicant', 'text': said[:160]}})
            elif action == 'edit_passages':
                found, evidence = unsupported_changes(before_text, after_text, facts, '\n'.join(facts.lines), request)
                issues += found
            if action not in ('undo_edit',):
                issues += attribution_issues(before_draft, after_draft, action)
                issues += [{'kind': 'preference', 'message': p}
                           for p in preference_violations('\n'.join(facts.lines) or before_text, after_text, self.prefs(site))
                           if p not in preference_violations('\n'.join(facts.lines) or before_text, before_text, self.prefs(site))]
            if issues:
                unsupported = {tuple(i['claim']) for i in issues if i['kind'] == 'unsupported'}
                if unsupported and action != 'add_achievement' and not any(i['kind'] == 'position' for i in issues):
                    self.last_blocked[site] = unsupported
                self.emit('integrity_block', {'site': site, 'action': action, 'params': params, 'issues': issues})
                if action == 'add_achievement' and unsupported and len(issues) == 1:
                    self.pending_addition[site] = (params['destination'], text)
                    raise ValueError(f'The model proposed an achievement you have not described to me: "{text}" '
                                     'If the entire sentence is accurate, say "Yes, that is true". '
                                     'Otherwise, give me the exact sentence to add.')
                raise ValueError(blocked_message(issues))
            if action == 'add_achievement':
                self.confirmed_addition.pop(site, None)
                self.pending_addition.pop(site, None)
            self.last_evidence[site] = evidence
        return check

    # -- review table (task 5)
    def review_rows(self, site, changes, request, tailoring_report=None):
        rows = []
        if tailoring_report is not None:
            reqs = tailoring_report.get('after', {}).get('requirements', [])
            for change in tailoring_report.get('changes', []):
                matched = [r['label'] for r in reqs if r.get('evidence_line') and r['evidence_line'].strip() == change['after'].strip()]
                if change['rewritten'] and sorted(map(str.strip, change['before'].split(','))) == sorted(map(str.strip, change['after'].split(','))):
                    reason = 'Skills the job asks for listed first'
                elif change['rewritten']:
                    reason = 'Spelling matched to the job description'
                elif matched:
                    reason = 'Moved up: first evidence for ' + ', '.join(matched)
                else:
                    reason = 'Moved with its section or bullet group'
                rows.append({'original': change['before'].strip(), 'proposed': change['after'].strip(), 'reason': reason,
                             'evidence': f"Your résumé, line {change['source_line']}", 'status': 'Supported'})
        wording = self.pending_wording.pop(site, None) if changes else None
        if wording is not None:
            for item in wording['accepted'].values():
                rows.append({'original': item['original'], 'proposed': item['text'],
                             'reason': 'Reworded for this job; already shows ' + ', '.join(item['labels']),
                             'evidence': 'Your original bullet (no facts added or removed)', 'status': 'Supported'})
            for item in wording['rejected']:
                rows.append({'original': item['original'], 'proposed': item['proposed'] or '(none)',
                             'reason': 'Suggested by the model', 'evidence': '-', 'status': 'Not applied: ' + item['reason']})
            return rows
        for change in changes:
            evidence = self.last_evidence.get(site, [])
            from_user = [e for e in evidence if e['origin']['source'] == 'applicant']
            rows.append({'original': change['old_text'].strip(), 'proposed': change['new_text'].strip(),
                         'reason': 'Your request: ' + (request or '')[:120],
                         'evidence': ('Your message: "' + from_user[0]['origin']['text'] + '"') if from_user else 'Your original résumé text',
                         'status': 'Supported'})
        return rows


# ---------------------------------------------------------------- better wording (task 1)

REWORD_RULES = (
    'You improve one resume bullet for a specific job. Hard rules: keep every fact, tool, number and named thing '
    'from the original; keep each phrase listed in "keep_exactly" word for word; add no new tool, technology, '
    'number, result, outcome, team size, scope or responsibility. Make it better by doing at least one of: start '
    'with a stronger past-tense verb than weak ones like "Used", "Helped" or "Worked on"; move the job-relevant '
    'skill toward the start; cut filler words. Keep normal grammar (articles like "a" and "the" stay). Each option '
    'is one line of at most 25 words without a bullet marker. Return JSON {"options": ["...", "...", "..."]} with '
    'three different options. Example (not from this resume): "Helped with writing Python scripts to clean '
    'server logs." with keep_exactly ["Python"] -> "Wrote Python scripts to clean server logs."')
WEAK_VERBS = re.compile(r'^(used|helped|worked on|worked with|assisted|did|made|participated in|was responsible for|responsible for|handled)\b', re.I)


def useful_change(old, new, aliases):
    """A rewording must actually help: a job term moves earlier, a weak opening verb goes, or it gets shorter.

    aliases: every spelling of the job requirements this bullet shows (e.g. "collaborated" for collaboration).
    """
    def first_term(text):   # word position of the first job term (verbs differ in length, so count words)
        found = [m.start() for a in aliases for m in [re.search(r'(?<![\w+#.])' + re.escape(a) + r'(?![\w+#])', text, re.I)] if m]
        return len(text[:min(found)].split()) if found else len(text.split())
    if first_term(new) > first_term(old):
        return False   # never push the job's term later in the bullet
    if first_term(new) < first_term(old):
        return True
    if WEAK_VERBS.match(old.strip()) and not WEAK_VERBS.match(new.strip()):
        return True
    return len(new.split()) <= len(old.split()) - 2


def requirement_labels(text, report):
    """Job requirements this text already shows, using the job description's own names."""
    from resume_relevance import positive_matches
    return [r['label'] for r in report.get('after', report).get('requirements', [])
            if positive_matches(text, r['aliases'])]


def wording_candidates(draft, report, prefs, limit=4):
    """Experience and project bullets that already show a job requirement, most relevant first.

    Skipped: bullets with a continuation line (rewording only the first line could break the sentence),
    bullets with tracked additions, and sections whose wording the applicant protected.
    """
    frozen = set(prefs.frozen_sections)
    if prefs.only_sections:
        frozen |= set(SECTION_WORDS.values()) - prefs.only_sections
    if prefs.preserve_wording:
        return []
    section, found = '', []
    lines = draft['lines']
    by_line = {i: key for key, i in draft['bullets'].items()}
    added = {item['bullet_id'] for item in draft['additions'].values()}
    for i, line in enumerate(lines):
        title = line.strip().strip('#: ').lower()
        if title in HEADINGS:
            section = next((v for k, v in SECTION_WORDS.items() if title.startswith(k)), title)
        key = by_line.get(i)
        if key is None or key in added or section not in ('experience', 'projects') or section in frozen:
            continue
        if block_end(lines, i) != i:
            continue
        labels = requirement_labels(line, report)
        if labels:
            found.append((len(labels), i, key, labels))
    found.sort(key=lambda item: (-item[0], item[1]))
    return [(key, labels) for _, _, key, labels in found[:limit]]


def suggest_rewordings(session, site, draft, report, ask_model, limit=4):
    """Ask the model to reword each candidate bullet, then keep only suggestions that pass every check."""
    from resume_edits import BULLET as MARKED, normal as words_only
    facts, prefs = session.facts, session.prefs(site)
    accepted, rejected = {}, []
    for key, labels in wording_candidates(draft, report, prefs, limit):
        current = MARKED.match(draft['lines'][draft['bullets'][key]])[2]
        try:
            answer = ask_model(REWORD_RULES, {'bullet': current, 'keep_exactly': labels})
        except Exception as exc:
            rejected.append({'bullet_id': key, 'original': current, 'proposed': '', 'reason': f'No suggestion ({exc})'})
            continue
        options = [answer] if isinstance(answer, str) else list(answer or [])
        aliases = [a for r in report.get('after', report).get('requirements', []) if r['label'] in labels for a in r['aliases']]
        local = facts.bullet_block(int(key[1:])) if key[1:].isdigit() else current
        last = None
        for option in options:
            text = re.sub(r'^\s*[-*•]\s*', '', str(option).strip())
            text = text.splitlines()[0].strip() if text else ''
            if not text or words_only(text) == words_only(current):
                continue
            issues, _ = unsupported_changes(current, text, facts, local or current)
            lost = sorted(c for c in claims(current) - claims(text) if c[0] == 'technology')
            issues += [{'kind': 'dropped', 'claim': list(c), 'message': 'drops ' + describe_claim(c)} for c in lost]
            if len(text.split()) > 30:
                issues.append({'kind': 'length', 'message': 'is longer than 30 words'})
            if not issues and not useful_change(current, text, aliases):
                issues.append({'kind': 'trivial', 'message': 'is not a real improvement'})
            if not issues:
                accepted[key] = {'text': text, 'original': current, 'labels': labels}
                break
            unsupported = [i['message'] for i in issues if i['kind'] == 'unsupported']
            reason = ('adds ' + ', '.join(unsupported)) if unsupported else '; '.join(i['message'] for i in issues)
            last = {'bullet_id': key, 'original': current, 'proposed': text, 'reason': reason}
        if key not in accepted and last is not None:
            rejected.append(last)
    session.emit('wording_suggestions', {'site': site, 'accepted': accepted, 'rejected': rejected})
    session.pending_wording[site] = {'accepted': accepted, 'rejected': rejected}
    return accepted, rejected


def presentation_metrics(source, tailored, requirements):
    """Extra tailoring metrics, reported beside the frozen relevance score (which they do not change).

    The frozen score only sees which line a requirement first appears on, so in-line improvements
    are invisible to it. These measure them:
      job_skills_first  share of the job's skills in the skills line that sit in the first positions
                        (1.0 = every job skill comes before every other skill)
      weak_openings     bullets that start with a weak verb such as "Used" or "Helped"
      first_term_word   average word position of the first job term in bullets that show one (lower is earlier)
      new_claims        facts in the tailored text that are not in the source (must stay 0)
    requirements: the 'requirements' list from score_resume or comparison.json (label and aliases).
    """
    from resume_relevance import positive_matches

    def job_skill(item):
        return any(positive_matches(item, r['aliases']) for r in requirements)

    section, skill_scores, weak, positions = '', [], 0, []
    for line in tailored.splitlines():
        title = line.strip().strip('#: ').lower()
        if title in HEADINGS:
            section = title
            continue
        if 'skill' in section and ',' in line:
            items = [item.strip() for item in line.split(',') if item.strip()]
            wanted = [item for item in items if job_skill(item)]
            if wanted:
                skill_scores.append(sum(job_skill(item) for item in items[:len(wanted)]) / len(wanted))
        if BULLET.match(line):
            text = BULLET.sub('', line).strip()
            weak += bool(WEAK_VERBS.match(text))
            starts = [m.start() for r in requirements for a in r['aliases']
                      for m in [re.search(r'(?<![\w+#.])' + re.escape(a) + r'(?![\w+#])', text, re.I)] if m]
            if starts:
                positions.append(len(text[:min(starts)].split()) + 1)
    return {'job_skills_first': round(sum(skill_scores) / len(skill_scores), 3) if skill_scores else None,
            'weak_openings': weak,
            'first_term_word': round(sum(positions) / len(positions), 2) if positions else None,
            'new_claims': len(claims(tailored) - claims(source))}


def ollama_reworder(model, url='http://127.0.0.1:11434/api/chat'):
    """The model call used by improve_wording: same local model, JSON output, low temperature."""
    import urllib.request

    def ask(rules, data):
        body = {'model': model, 'stream': False, 'think': False, 'options': {'temperature': 0.2},
                'format': {'type': 'object', 'properties': {'options': {'type': 'array', 'items': {'type': 'string'},
                                                                         'minItems': 1, 'maxItems': 3}},
                           'required': ['options'], 'additionalProperties': False},
                'messages': [{'role': 'system', 'content': rules},
                             {'role': 'user', 'content': json.dumps(data, ensure_ascii=False)}]}
        request = urllib.request.Request(url, data=json.dumps(body).encode(), headers={'Content-Type': 'application/json'})
        with urllib.request.urlopen(request, timeout=120) as response:
            return json.loads(json.load(response)['message']['content'])['options']
    return ask


def blocked_message(issues):
    for issue in issues:
        if issue['kind'] == 'position':
            return issue['message']
    unsupported = [i['message'] for i in issues if i['kind'] == 'unsupported']
    parts = []
    if unsupported:
        parts.append('it adds ' + ', '.join(unsupported) + ", which isn't in your résumé or anything you've told me")
    for kind, text in (('dropped', 'it drops '), ('moved', ''), ('preference', '')):
        items = [i['message'] for i in issues if i['kind'] == kind]
        if items:
            parts.append(text + '; '.join(items))
    ask = (' If it is true, say so (for example "Yes, that is true" or state the fact yourself) and ask again.'
           if unsupported else ' Tell me how you would like it changed instead.')
    return 'I did not apply this edit because ' + '; '.join(parts) + '.' + ask


def review_table_html(rows, status, gaps=()):
    """Summarize the review without repeating every line of a moved section."""
    summary, details, moved = [], [], []
    edits = skipped = 0
    if gaps:
        details.append('<p><strong>No evidence in your résumé for:</strong> ' + html.escape(', '.join(gaps)) +
                       '. You can describe relevant experience in chat.</p>')
    for row in rows:
        original, proposed, reason, evidence, verdict = (
            html.escape(row[key]) for key in ('original', 'proposed', 'reason', 'evidence', 'status'))
        rejected = verdict.startswith('Not applied')
        if rejected:
            skipped += 1
        elif original == proposed and verdict == 'Supported':
            moved.append((reason, evidence))
            continue
        elif reason == 'Skills the job asks for listed first':
            summary.append('Prioritized relevant skills')
        else:
            edits += 1
        label = 'Suggestion' if rejected else 'Updated'
        details.append(f'<section><strong>{reason}</strong><div>Original · {original}</div>'
                       f'<div>{label} · {proposed}</div><small>{verdict} · {evidence}</small></section>')
    if moved:
        summary.insert(0, 'Reordered content for this role')
        groups = {}
        for reason, evidence in moved:
            groups.setdefault(reason, []).append(evidence.removeprefix('Your résumé, line '))
        for reason, lines in groups.items():
            source = 'line' if len(lines) == 1 else 'lines'
            details.append(f'<section><strong>{reason}</strong><small>Supported · Your résumé, '
                           f'{source} {", ".join(lines)}</small></section>')
    if edits:
        summary.append('1 edit' if edits == 1 else f'{edits} edits')
    if skipped:
        summary.append('1 suggestion skipped' if skipped == 1 else f'{skipped} suggestions skipped')
    description = ' · '.join(summary) or 'No changes to review'
    head = (f'<div class="overview"><strong>{description}</strong>'
            f'<span>{html.escape(status)}</span></div>')
    if details:
        head += '<details><summary>View detailed changes</summary>' + ''.join(details) + '</details>'
    return head


REVIEW_STYLE = """
.integrity { border-top:3px solid #14756e; padding-block:14px }
.integrity .overview { display:flex; align-items:center; justify-content:space-between; flex-wrap:wrap; gap:6px 16px }
.integrity span { background:#edf2f6; border-radius:6px; padding:3px 9px; font-size:14px }
.integrity summary { cursor:pointer; color:#075c94; font-weight:bold; margin-top:6px; width:fit-content }
.integrity section { margin-top:12px; padding-top:12px; border-top:1px solid #d5dde5 }
.integrity section div { margin-top:5px; white-space:pre-wrap }
.integrity small { display:block; color:#465b6e; font-size:14px; margin-top:4px }
"""


def add_review_panel(page, review_html):
    """Replace the basic edit preview with the full review after PDF export."""
    page.evaluate("""([html, css]) => {
      const style = document.createElement('style'); style.textContent = css + '@media print{aside.integrity{display:none}}';
      document.head.appendChild(style);
      const aside = document.createElement('aside'); aside.className = 'integrity'; aside.innerHTML = html;
      const edits = document.querySelector('aside.draft-edits');
      if (edits) edits.replaceWith(aside);
      else document.querySelector('main').before(aside);
    }""", [review_html, REVIEW_STYLE])
