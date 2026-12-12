"""Validate one job's proposed resume edits against the same saved draft."""
from dataclasses import dataclass
from pathlib import Path
import re
import uuid


@dataclass(frozen=True)
class Revision:
    before: Path
    after: Path
    changes: list
    request: str


def replace_all(text, changes):
    if not isinstance(changes, list) or not changes:
        raise ValueError('Supply at least one replacement.')
    spans = []
    for change in changes:
        if not isinstance(change, dict) or set(change) != {'old_text', 'new_text'}:
            raise ValueError('Each edit needs old_text and new_text.')
        old, new = change['old_text'], change['new_text']
        if not all(isinstance(s, str) and s.strip() for s in (old, new)) or old == new:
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


def bullet_groups(text):
    groups = []
    for i, line in enumerate(text.splitlines()):
        if re.match(r'^\s*[-*•]\s+', line):
            if not groups or groups[-1][-1] != i - 1:
                groups.append([])
            groups[-1].append(i)
    return groups


def move_target(request, previous):
    """Resolve an explicit ordinal correction only within the last edited bullet group."""
    if not previous:
        return None
    if '?' in request or re.search(r"(?:why|explain|discuss|do not|don't|never)", request, re.I):
        return None
    numbers = dict(first=1, second=2, third=3, fourth=4, fifth=5)
    words = re.findall(r'\b(first|second|third|fourth|fifth|\d+)(?:st|nd|rd|th)?\b', request.lower())
    forward = re.search(r'\b(?:move|transfer|shift)\b.*\bfrom\b.*\bto\b', request, re.I)
    if len(words) != 2 or not (forward or re.search(r'\b(?:not|instead of|rather than)\b', request, re.I)):
        return None
    if not re.search(r'\b(?:bullet|point)s?\b', request, re.I):
        return None
    dest, src = [int(w) if w.isdigit() else numbers[w] for w in words]
    if forward:
        src, dest = dest, src
    before = previous.before.read_text(encoding='utf8').splitlines()
    current = previous.after.read_text(encoding='utf8')
    after = current.splitlines()
    changed = [i for i, (a, b) in enumerate(zip(before, after)) if a != b]
    for group in bullet_groups(current):
        if (len(before) == len(after) and 1 <= src <= len(group) and 1 <= dest <= len(group)
                and src != dest and changed == [group[src - 1]]):
            i, j = group[src - 1], group[dest - 1]
            return dict(restore=after[i], original=before[i], target=after[j], prior_request=previous.request)
    raise ValueError('I could not identify both bullets from the last edit. Please quote the two lines.')


def propose(path, changes, move=None, request=""):
    path = Path(path)
    text = path.read_text(encoding='utf8')
    if move:
        # Reverting the old location is mandatory even if the model only edits the destination.
        source = dict(old_text=move['restore'], new_text=move['original'])
        destinations = [c for c in changes if c != source]
        if len(destinations) != 1 or destinations[0].get('old_text') != move['target']:
            raise ValueError('The proposed change did not target the requested bullet.')
        new = destinations[0]['new_text']
        def terms(line):
            return set(re.findall(r'\w{4,}', line.casefold()))
        added = terms(move['restore']) - terms(move['original']) - terms(move['target'])
        requested = terms(move['prior_request']) - terms(move['target']) - terms(move['original'])
        requested -= {'reduced', 'reducing', 'reduce', 'first', 'second', 'third', 'bullet', 'experience', 'that', 'with', 'please', 'point'}
        # Prefer content words shared by the request and the first edit.
        anchors = (added & requested) or requested or added
        evidence = anchors & terms(new)
        if not terms(move['target']).issubset(terms(new)):
            raise ValueError('The proposed replacement dropped words from the destination bullet.')
        if len(anchors) >= 2 and len(evidence) < 2:
            raise ValueError('The proposed replacement lost key terms from the previous request.')
        if not evidence or len(new.splitlines()) != 1 or not new.startswith(('-', '*', '?')):
            raise ValueError('I could not verify that the new bullet includes the previous addition.')
        changes = [source, destinations[0]]
    updated = replace_all(text, changes)
    if move and (move['restore'] in updated or updated.count(move['original']) != 1
                 or updated.count(new) != 1):
        raise ValueError('The old and new bullet locations could not be verified.')
    output = path.parent.parent / uuid.uuid4().hex / 'tailored_resume.txt'
    output.parent.mkdir()
    output.write_text(updated, encoding='utf8')
    return Revision(path, output, changes, request)


def verify_pdf(path, text):
    from pypdf import PdfReader
    actual = ''.join(page.extract_text() or '' for page in PdfReader(path).pages)
    if ''.join(actual.split()) != ''.join(text.split()):
        raise ValueError('The PDF text differs from the proposed draft. The previous version is still active.')
