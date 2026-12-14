"""Extract only explicit profile evidence from the applicant's original resume."""
import re

from resume_relevance import HEADINGS


FIELDS = {
    'site-a': dict(name='full_name', email='email', education='education',
                   duration='experience_duration', experience='experience'),
    'site-b': dict(name='candidate_name', email='contact_email', education='qualification',
                   duration='work_duration', experience='work_history'),
}
LABELS = dict(name='Name', email='Email', education='Education',
              duration='Experience duration', experience='Work history')
WORK = {'experience', 'work experience', 'professional experience', 'work history',
        'employment history', 'relevant experience'}
SCHOOL = {'education', 'academic background', 'qualifications'}
SECTIONS = HEADINGS | WORK | SCHOOL | {'languages', 'references', 'publications', 'leadership'}
EMAIL = re.compile(r'[\w.+%-]+@[\w.-]+\.[a-zA-Z]{2,}')
DEGREE = re.compile(r'\b(?:bachelor|master|doctorate|associate|ph\.?d|[bm]\.?(?:s|a|sc|tech|ba|eng)|high school|diploma)\b', re.I)
DURATION = re.compile(r'\b\d+(?:\.\d+)?\s*(?:years?|yrs?)(?:\s*(?:and\s+)?\d+\s*(?:months?|mos?))?\b|\b\d+\s*(?:months?|mos?)\b', re.I)


def extract_profile(text):
    sections = {'header': []}
    current = sections['header']
    for raw in text.splitlines():
        line = raw.strip()
        if not line:
            continue
        title = line.strip('#: ').casefold()
        if title in SECTIONS:
            current = sections.setdefault(title, [])
        else:
            current.append(line)

    facts = {}
    header = sections['header']
    if header:
        name = re.split(r'[|•]', header[0])[0].strip()
        name = re.sub(r'^(?:full |legal )?name:\s*', '', name, flags=re.I)
        if (2 <= len(name.split()) <= 5
                and all(re.fullmatch(r"[^\W\d_][\w.'’-]*", part) for part in name.split())
                and not re.search(r'\b(resume|curriculum|vitae|engineer|developer|analyst|student|intern)\b', name, re.I)):
            facts['name'] = name
    emails = set(EMAIL.findall(text))
    if len(emails) == 1:
        facts['email'] = emails.pop()
    degrees = [line for title in SCHOOL for line in sections.get(title, []) if DEGREE.search(line)]
    if len(degrees) == 1:
        facts['education'] = degrees[0]
    experience = [line for title, lines in sections.items() if title in WORK for line in lines]
    if experience:
        facts['experience'] = '\n'.join(experience)
        headings = [line for line in experience if not line.startswith(('-', '*', '•'))]
        if len(headings) == 1:
            durations = DURATION.findall(headings[0])
            if len(durations) == 1 and not re.search(r'\d\s*[-–]\s*\d', headings[0]):
                facts['duration'] = durations[0]
    return facts


def wants_profile(request):
    """Offer a preview only on a direct application request. Never grant permission here."""
    text = request.casefold().replace('’', "'")
    # A restriction on sending a draft still allows a separate form-filling request.
    text = re.sub(r"\b(?:do not|don't|never|without|not)\s+(?:submit(?:ting)?|send(?:ing)?|upload(?:ing)?)\b", "", text)
    text = re.sub(r"\b(?:leave|keep) (?:it|(?:the |this |my )?(?:application|draft|form)) unsubmitted\b", "", text)
    if re.search(r"\b(?:never|not|don't|without|only|except|discuss|explain|why|before|skip|leave)\b", text):
        return False
    return bool(re.search(r'\b(?:apply|fill(?: out| in)? (?:the |this |my |that )?(?:application|form|profile))\b', text))
