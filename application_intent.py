"""Conservative evidence rules for the two simulated forms, independent of model output."""
import re

from resume_profile import EMAIL, DURATION, FIELDS, LABELS

CONTROLS = {
    'site-a': dict(FIELDS['site-a'], salary='salary_expectation', sponsorship='sponsorship'),
    'site-b': dict(FIELDS['site-b'], salary='desired_salary', sponsorship='work_sponsorship'),
}
TITLES = dict(LABELS, salary='Salary', sponsorship='Sponsorship')
ALIASES = {
    'salary': ('salary expectation', 'expected salary', 'desired salary', 'salary', 'pay'),
    'sponsorship': ('visa sponsorship', 'sponsorship'),
    'email': ('email address', 'email', 'e-mail'),
    'name': ('full name', 'name'),
    'education': ('education', 'qualification'),
    'duration': ('experience duration', 'work duration', 'length of relevant work experience'),
    'experience': ('work history', 'work experience', 'experience'),
}
KEYS = {alias: key for key, names in ALIASES.items() for alias in names}
FIELD = re.compile(r'\b(' + '|'.join(sorted(KEYS, key=len, reverse=True)) + r')\b', re.I)
MONEY = re.compile(r'\$?(\d{1,3}(?:,\d{3})+|\d+)(k)?(?:\s*usd)?', re.I)


def literal(key, text):
    text = text.strip().rstrip('.!').strip()
    if text.casefold() in ('blank', 'leave blank', 'empty'):
        return ''
    if key == 'salary':
        match = MONEY.fullmatch(text)
        if match:
            return str(int(match[1].replace(',', '')) * (1000 if match[2] else 1))
    elif key == 'sponsorship':
        if text.casefold() in ('yes', 'no'):
            return text.casefold()
    elif key == 'email':
        if EMAIL.fullmatch(text):
            return text
    elif key == 'duration':
        if DURATION.fullmatch(text):
            return text
    elif text and not re.search(r"\b(?:maybe|unsure|or|skip|unknown|yes|no|don't|instead|resume|leave|submit|consent|cancel)\b|[?;]|https?://", text, re.I):
        if key != 'name' or all(part.isalpha() for part in text.split()):
            return text
    return None


def question_field(question):
    q = ' '.join(question.lower().split())
    q = re.sub(r'\? (?:select|choose|answer) yes or no[.!]?$', '?', q).rstrip('?').strip()
    matches = list(FIELD.finditer(q))
    if len(matches) != 1 or re.search(r'\b(?:and|not|without|submit|consent|attach|instead)\b|[?;]', q):
        return None
    key = KEYS[matches[0][0]]
    if key == 'sponsorship':
        if not re.fullmatch(r'(?:do|will|would) you (?:now |ever )?(?:need|require) '
                            r'(?:(?:a|any|work|visa|employment|authorization|employer) )*sponsorship'
                            r'(?: for (?:this|the) (?:role|position|job|application))?'
                            r'(?: now or in the future)?', q):
            return None
    elif not q.startswith(('what ', 'please provide ', 'could you provide ', 'can you provide ', 'how ')):
        return None
    return key


def instructions(text):
    """Return named fields and supported assignments. An unresolved mention narrows scope."""
    mentioned, values = set(), {}
    text = text.replace('\u2019', "'")
    clean = re.sub(r'\b(?:(?:for|at|on)\s+)?https?://[^\s,;]+', '', text, flags=re.I).strip()
    for clause in re.split(r'[;\n]|(?<=[.!?])\s+|,\s+|\s+and\s+', clean, flags=re.I):
        clause = clause.strip().rstrip('.!')
        matches = [m for m in FIELD.finditer(clause) if not any(e.start() <= m.start() < e.end() for e in EMAIL.finditer(clause))]
        mentioned.update(KEYS[m[0].lower()] for m in matches)
        if re.fullmatch(r"i (?:do not|don't|will not|won't) (?:need|require) (?:visa )?sponsorship", clause, re.I):
            values.setdefault('sponsorship', set()).add('no')
            continue
        if len(matches) != 1 or re.search(r"\b(?:not|never|avoid|ignore|for example|suggest|consider|don't|maybe|if|would|should|why|discuss|keep|preserve|except|skip|without)\b|\?", clause, re.I):
            continue
        match = matches[0]
        key = KEYS[match[0].lower()]
        before, after = clause[:match.start()].strip().lower(), clause[match.end():].strip()
        employer = r'(?:on|for|at|in) (?:the )?(?:(?:first|second|1st|2nd|this) (?:application|job|site)|(?:site|job)[ -]?[ab]|example labs|sample analytics)\b'
        after = re.sub(r'^' + employer + r'\s*|\s+' + employer + r'(?:\s+only)?$', '', after, flags=re.I)
        if key == 'sponsorship' and before in ('i need', 'i require', 'i will need', 'i will require') and not after.rstrip('.!'):
            value = 'yes'
        elif before.startswith(('clear', 'please clear')) and not after.rstrip('.!'):
            value = ''
        else:
            assignment = re.fullmatch(r'(?:(?:is|to|as|of)\s+|[:=]\s*)(.+)', after, re.I)
            if not assignment and key not in ('salary', 'sponsorship', 'email', 'duration') and not before.startswith('leave'):
                continue
            value = literal(key, assignment[1] if assignment else after)
        if value is not None:
            values.setdefault(key, set()).add(value)
    return mentioned, {key: next(iter(v)) for key, v in values.items() if len(v) == 1}
