"""Validate one job's proposed resume edits against the same saved draft."""
from dataclasses import dataclass
from pathlib import Path
import json
import re
import uuid


@dataclass(frozen=True)
class Revision:
    before: Path
    after: Path
    changes: list
    request: str
    undo_to: Path | None


def replace_all(text, changes):
    if not isinstance(changes, list) or not changes:
        raise ValueError('Supply at least one replacement.')
    spans = []
    for change in changes:
        if not isinstance(change, dict) or set(change) != {'old_text', 'new_text'}:
            raise ValueError('Each edit needs old_text and new_text.')
        old, new = change['old_text'], change['new_text']
        if old == new:
            raise ValueError('The proposed replacement is identical to the current text.')
        if not all(isinstance(s, str) and s.strip() for s in (old, new)):
            raise ValueError('Each edit must change a nonempty passage.')
        if text.count(old) != 1:
            raise ValueError('Each original passage must occur exactly once in the latest draft.')
        start = text.index(old)
        spans.append((start, start + len(old), new))
    end = len(text)
    for start, stop, replacement in sorted(spans, reverse=True):
        if stop > end:
            raise ValueError('Overlapping edits cannot be applied together.')
        text = text[:start] + replacement + text[stop:]
        end = start
    return text


def verify_pdf(path, text):
    from pypdf import PdfReader
    actual = ''.join(page.extract_text() or '' for page in PdfReader(path).pages)
    if ''.join(actual.split()) != ''.join(text.split()):
        raise ValueError('The PDF text differs from the proposed draft. The previous version is still active.')


BULLET = re.compile(r'^(\s*[-*\u2022]\s+)(.+)$')
EDIT_TOOLS = {
    'add_achievement': ('Append only the new applicant fact as one sentence to a bullet.',
                        {'destination': 'string', 'achievement': 'string'}),
    'move_achievement': ('Transfer one tracked addition unchanged. Its source is automatic.',
                         {'achievement_id': 'string', 'destination': 'string'}),
    'remove_achievement': ('Remove just one tracked addition.', {'achievement_id': 'string'}),
    'rewrite_bullet': ('Rephrase one base bullet without its marker or tracked additions.',
                       {'bullet_id': 'string', 'text': 'string'}),
    'undo_edit': ('Revert the last edit for this job.', {}),
    'improve_wording': ('Rephrase the most job-relevant bullets in the job\'s own terms. The harness writes '
                        'and checks every change against the resume; nothing new is added.', {}),
    'edit_passages': ('Replace non-bullet passages only.', {'changes': 'array'}),
}


def load_draft(path):
    path = Path(path)
    sidecar = path.with_name('draft.json')
    if sidecar.exists():
        draft = json.loads(sidecar.read_text(encoding='utf8'))
    else:
        report = json.loads(path.with_name('comparison.json').read_text(encoding='utf8'))
        # Source line IDs follow the same bullet through job-specific sorting and rewrites.
        draft = dict(lines=report['tailored_text'].splitlines(), bullets={}, additions={})
        for row in report['provenance']:
            if BULLET.match(row['after']):
                draft['bullets']['B' + str(row['source_line'])] = row['output_line'] - 1
    if render(draft) != path.read_text(encoding='utf8'):
        raise ValueError('The resume changed outside the editor. Please reopen the original draft.')
    return draft


def render(draft):
    lines = draft['lines'].copy()
    for item in draft['additions'].values():
        index = draft['bullets'][item['bullet_id']]
        # Append after the bullet's indented continuation lines, so a wrapped claim stays whole.
        while (index + 1 < len(lines) and lines[index + 1][:1].isspace() and lines[index + 1].strip()
               and not BULLET.match(lines[index + 1])):
            index += 1
        lines[index] += ' ' + item['text']
    return '\n'.join(lines) + '\n'


def groups(draft):
    by_line = {line: key for key, line in draft['bullets'].items()}
    result = []
    active = False
    for i, line in enumerate(draft['lines']):
        if i in by_line:
            if not active:
                result.append([])
            result[-1].append(by_line[i])
            active = True
        elif not line.strip() or not line[:1].isspace():
            active = False
    return result


def describe(draft):
    bullets = {}
    for group in groups(draft):
        for position, key in enumerate(group, 1):
            bullets[key] = dict(position=position, last=position == len(group),
                                base=draft['lines'][draft['bullets'][key]])
    return dict(bullets=bullets, additions=draft['additions'])


def normal(text):
    return ' '.join(re.findall(r'\w+', text.casefold()))


def single_line(value):
    if not value.strip() or len(value.splitlines()) != 1 or not normal(value):
        raise ValueError('Please supply one sentence for the bullet.')
    return BULLET.sub(r'\2', value.strip()).strip()


TARGET = re.compile(
    r'\b(?:(?:work )?experience |projects? )?'
    r'(?P<ordinal>first|second|third|fourth|fifth|last|final|\d+(?:st|nd|rd|th)?) '
    r'(?:(?:work )?experience |projects? )?(?:bullet(?: point)?|point)(?: (?:of|in|under) (?:my |the )?'
    r'(?:(?:work )?experience|projects?)(?: section)?)?\b', re.I)
PLACEMENT = re.compile(r'\b(?:to|in|at|on|into|under)\s+(?:(?:my|the)\s+)?' + TARGET.pattern, re.I)


ADDITION_VERBS = {'add', 'include', 'mention', 'insert', 'append', 'update', 'edit', 'change'}


def resume_edit_request(request):
    words = set(re.findall(r"[a-z]+", request.casefold()))
    return bool(words & {'bullet', 'bullets', 'point', 'points'} and
                words & (ADDITION_VERBS | {'rewrite', 'rephrase', 'move', 'remove', 'delete'}))


def applicant_achievement(request):
    """Extract supplied text only. Never take the proposed tool argument as applicant evidence."""
    text = request.strip()
    locations = list(PLACEMENT.finditer(text))
    if len(locations) > 1 or '\n' in text:
        return None
    # Preserve quoted wording verbatim, including any placement words inside the quote.
    text = text.replace('\u201c', '"').replace('\u201d', '"')
    command = r'(?:please )?(?:add|include|append|mention|insert)\b'
    quoted = re.fullmatch(r'([^"]*)"([^"]+)"([^"]*)', text)
    if quoted:
        instruction = PLACEMENT.sub('', quoted[1] + quoted[3]).strip(' ,:.!')
        if (re.match(command, instruction, re.I) and
                not re.search(r'\b(?:not|except|instead|remove|replace|pretend|maybe)\b|\?', instruction, re.I)):
            return single_line(quoted[2])
        return None
    # Anchor the evidence to the entire first-person statement. The model
    # cannot select a substring that drops a qualifier or adds a new claim.
    targets = list(TARGET.finditer(text))
    subject = re.search(r"\bI(?:['’]ve)?\s+", text, re.I)
    if subject and len(targets) == 1 and targets[0].end() <= subject.start():
        prefix = text[:subject.start()].casefold().replace('’', "'")
        # Only edit instructions and connecting words may precede the fact.
        # Other context (hypotheticals, exclusions, multiple tasks) needs review.
        words = set(TARGET.sub(' ', prefix).replace(',', ' ').replace(':', ' ').split())
        connectors = {'please', 'my', 'the', 'to', 'in', 'on', 'at', 'under', 'into', 'of',
                      'that', 'with', 'saying', 'say', 'reflect', 'show', 'include', 'and'}
        if not words & ADDITION_VERBS or words - ADDITION_VERBS - connectors:
            return None
        body = text[subject.start():]
    else:
        if locations:
            loc = locations[0]
            if text[:loc.start()].strip() and text[loc.end():].strip(' .!,'):
                if not re.fullmatch(command, text[:loc.start()].strip(), re.I):
                    return None
            text = (text[:loc.start()] + ' ' + text[loc.end():]).strip(' ,:')
        match = re.fullmatch(command + r'[ :]*(.+)', text, re.I)
        if not match:
            return None
        body = match[1].strip()
    fact = re.fullmatch(r"(?:that\s+)?I(?:['’]ve)?\s+(.+)", body, re.I)
    if not fact or re.search(r"\b(?:maybe|might|could|would|should|pretend|also add|bullet|please|submit|upload|attach)\b|[?;]", body, re.I):
        return None
    fact = fact[1].strip().rstrip('.! ').strip()
    if re.search(r'\.\s+|\b(?:and then|and move|and change|and remove|and make|and rewrite)\b', fact, re.I):
        return None
    if not fact:
        return None
    return fact[0].upper() + fact[1:] + '.'


def requested_bullets(request, draft):
    """Resolve displayed positions within the current draft, independent of model IDs."""
    targets = list(TARGET.finditer(request))
    if not targets:
        return None
    if len(targets) != 1:
        return []
    target = targets[0]
    word = target['ordinal'].lower()
    section = next((s for s in ('experience', 'project') if s in target[0].lower()), None)
    matches = []
    for group in groups(draft):
        if section:
            start = draft['bullets'][group[0]]
            heading = next((line.strip().lower() for line in reversed(draft['lines'][:start])
                            if line.strip().lower() in ('experience', 'work experience', 'professional experience',
                                                       'projects', 'project', 'education', 'skills')), '')
            if section not in heading:
                continue
        positions = dict(first=1, second=2, third=3, fourth=4, fifth=5, last=len(group), final=len(group))
        position = int(re.match(r'\d+', word)[0]) if word[0].isdigit() else positions[word]
        if 1 <= position <= len(group):
            matches.append(group[position - 1])
    return matches


def check_position(request, draft, destination):
    matches = requested_bullets(request, draft)
    if matches is not None and destination not in matches:
        raise ValueError('The proposed bullet does not match the position you requested. Please identify the bullet by its text.')


def ordinal_move(request, draft):
    """Cross-check explicit positions against the current order, never an ID suffix."""
    if not draft['additions']:
        return None
    if re.fullmatch(r'\s*(?:please )?(?:move|transfer|shift) (?:it|that|this)(?: please)?[.!? ]*', request, re.I):
        raise ValueError('Which bullet should receive the achievement?')
    if not re.search(r'\b(bullet|point)s?\b', request, re.I):
        return None
    if re.search(r"\b(why|explain|discuss|understand|understood|do not|don't|never)\b", request, re.I):
        return None
    words = re.findall(r'\b(first|second|third|fourth|fifth|last|final|\d+)(?:st|nd|rd|th)?\b', request.lower())
    forward = re.search(r'\b(from|remove)\b.*\bto\b', request, re.I)
    contrast = re.search(r'\b(not|instead of|rather than)\b', request, re.I)
    if len(words) == 1 and re.search(r'\b(move|transfer|shift|instead|mb|my bad)\b', request, re.I):
        if len(draft['additions']) != 1:
            raise ValueError('Which addition should I move? Please name the fact and its destination.')
        key, item = next(iter(draft['additions'].items()))
        group = next(g for g in groups(draft) if item['bullet_id'] in g)
        words.append(str(group.index(item['bullet_id']) + 1))
        contrast = True
        forward = False
    if not (forward or contrast) or not words:
        return None
    if len(words) != 2:
        raise ValueError('Which two bullets should I move the addition between?')
    src, dest = words if forward else words[::-1]
    matches = []
    for group in groups(draft):
        numbers = dict(first=1, second=2, third=3, fourth=4, fifth=5, last=len(group), final=len(group))
        a, b = (int(w) if w.isdigit() else numbers[w] for w in (src, dest))
        if 1 <= a <= len(group) and 1 <= b <= len(group) and a != b:
            for key, item in draft['additions'].items():
                if item['bullet_id'] == group[a-1]:
                    matches.append(dict(achievement_id=key, destination=group[b-1]))
    if len(matches) != 1:
        raise ValueError('Which added achievement and destination bullet do you mean? Please quote them.')
    return matches[0]


def apply_achievement(draft, action, params, request, guard):
    """Shared in-memory edit for the CLI and browser comparison workflow."""
    before = render(draft)
    bullets, additions = draft['bullets'], draft['additions']
    dest = params.get('destination')
    if action != 'remove_achievement' and dest not in bullets:
        raise ValueError('Which bullet should receive this achievement?')
    if action == 'add_achievement':
        supplied = applicant_achievement(request) if guard else None
        if guard:
            check_position(request, draft, dest)
        if supplied:
            params = dict(params, achievement=supplied)
        text = single_line(params['achievement'])
        if normal(text) in normal(before) or any(normal(line) in normal(text)
                                                for line in draft['lines'] if BULLET.match(line)):
            raise ValueError('This overlaps existing text. Should I move an existing achievement?')
        key = 'A' + uuid.uuid4().hex[:6]
        additions[key] = dict(text=text, bullet_id=dest)
    else:
        key = params['achievement_id']
        if key not in additions:
            raise ValueError('Which previously added achievement do you mean?')
        if action == 'remove_achievement':
            del additions[key]
        else:
            if additions[key]['bullet_id'] == dest:
                raise ValueError('That addition is already there. Which other bullet do you mean?')
            additions[key]['bullet_id'] = dest
    return params


def propose(path, action, params, request, previous=None, expected=None, guard=None):
    path = Path(path)
    draft = load_draft(path)
    before = render(draft)
    bullets, additions = draft['bullets'], draft['additions']
    if expected and (action != 'move_achievement' or params != expected):
        raise ValueError('The proposed move conflicts with the requested positions. Which bullet should receive it?')
    undo_to = path
    if action == 'undo_edit':
        if not previous or previous.after != path or not previous.undo_to:
            raise ValueError('There is no previous edit for this job.')
        draft = load_draft(previous.undo_to)
        undo_to = draft.get('parent')
        undo_to = path.parent.parent / undo_to / path.name if undo_to else None
        if undo_to and undo_to.resolve().parent.parent != path.resolve().parent.parent:
            raise ValueError('Undo must stay within this job.')
    elif action == 'edit_passages':
        updated = replace_all(before, params['changes']).splitlines()
        if len(updated) != len(draft['lines']):
            raise ValueError('Keep the existing line structure.')
        for i, (old, new) in enumerate(zip(before.splitlines(), updated)):
            if old != new:
                if i in bullets.values() or BULLET.match(new):
                    raise ValueError('Please identify the bullet and the change you want.')
                draft['lines'][i] = new
    elif action == 'rewrite_bullets':  # several checked rewrites from improve_wording, reviewed as one revision
        for key, value in params['rewrites'].items():
            if key not in bullets:
                raise ValueError('Which bullet should I rephrase?')
            i = bullets[key]
            text = single_line(value)
            if any(normal(text) == normal(draft['lines'][j]) for j in bullets.values() if i != j):
                raise ValueError('This would duplicate another bullet. Which wording should I use?')
            draft['lines'][i] = BULLET.match(draft['lines'][i])[1] + text
    elif action == 'rewrite_bullet':
        key = params['bullet_id']
        if key not in bullets:
            raise ValueError('Which bullet should I rephrase?')
        i = bullets[key]
        text = single_line(params['text'])
        if any(normal(text) == normal(draft['lines'][j]) for j in bullets.values() if i != j):
            raise ValueError('This would duplicate another bullet. Which wording should I use?')
        draft['lines'][i] = BULLET.match(draft['lines'][i])[1] + text
    elif action in ('add_achievement', 'move_achievement', 'remove_achievement'):
        params = apply_achievement(draft, action, params, request, guard)
    else:
        raise ValueError('Unknown resume operation.')
    updated = render(draft)
    for item in draft['additions'].values():
        if normal(updated).count(normal(item['text'])) != 1:
            raise ValueError('The achievement would be duplicated or lost. Please clarify the edit.')
    changes = [dict(old_text=a, new_text=b) for a, b in zip(before.splitlines(), updated.splitlines()) if a != b]
    if not changes or (action == 'move_achievement' and len(changes) != 2):
        raise ValueError('The proposed edit would not change the expected lines.')
    if guard is not None:  # resume_integrity: unsupported claims, attribution, preferences
        guard(action, params, load_draft(path), draft, before, updated)
    output = path.parent.parent / uuid.uuid4().hex / 'tailored_resume.txt'
    output.parent.mkdir()
    output.write_bytes(updated.encode('utf8'))
    draft['parent'] = undo_to.parent.name if undo_to else None
    output.with_name('draft.json').write_text(json.dumps(draft, ensure_ascii=False), encoding='utf8')
    return Revision(path, output, changes, request, undo_to)


def edit_choices(request, draft, move):
    """Limit destructive rewrites to explicit wording requests, while always allowing a reply."""
    if move:
        return True, {'move_achievement'}
    text = request.casefold()
    if re.search(r"\b(why|explain|discuss|understand|understood|do not change|don't change)\b", text):
        return True, set()
    if re.search(r'\b(undo|revert)\b', text):
        return True, {'undo_edit'}
    if re.search(r'\b(improve|strengthen|stronger|impressive|better|tailor (?:the )?wording|optimi[sz]e|punchier)\b', text) \
            and not re.search(r'\b(first|second|third|fourth|fifth|last|\d+(?:st|nd|rd|th))\b', text):
        return True, {'improve_wording'}
    if re.search(r'\b(rewrite|rephrase|reword|polish|shorten|rework|restate|replace)\b', text):
        return True, {'rewrite_bullet', 'edit_passages'}
    bullet = re.search(r'\b(bullets?|points?)\b', text)
    if draft['additions'] and (bullet or re.search(r'\b(it|that|achievement)\b', text)):
        if re.search(r'\b(move|transfer|shift|instead|rather than)\b', text):
            return True, {'move_achievement'}
        if re.search(r'\b(remove|delete|drop)\b', text):
            return True, {'remove_achievement'}
    if bullet and ADDITION_VERBS.intersection(re.findall(r'[a-z]+', text)):
        return True, {'add_achievement'}
    return False, set(EDIT_TOOLS) - {'rewrite_bullet', 'undo_edit'}
