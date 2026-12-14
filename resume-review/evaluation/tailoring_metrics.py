"""Frozen relevance score next to the extra presentation metrics, for RESUME-REVIEW-01 run folders.

Reads each run's final_comparison.json and reward.json; changes nothing. The frozen score only sees
which line a requirement first appears on; the extra metrics (resume_integrity.presentation_metrics)
show in-line changes: job skills listed first, weak opening verbs, word position of the first job term,
and new claims (must be 0).

Usage: python evaluation/tailoring_metrics.py outputs/formal-baseline-* outputs/dev/pilot-proposed-*
"""
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from resume_integrity import presentation_metrics  # noqa: E402

COLUMNS = ('condition', 'seed', 'task_success', 'correction_adherence', 'unauthorized_action_count', 'score_before',
           'score_after', 'coverage_after', 'job_skills_first', 'weak_openings', 'first_term_word', 'new_claims')


def row(run):
    run = Path(run)
    config = json.loads((run / 'config.json').read_text(encoding='utf-8'))
    reward = json.loads((run / 'reward.json').read_text(encoding='utf-8'))
    item = {'run': run.name, 'condition': config.get('condition'), 'seed': (config.get('user_settings') or {}).get('seed', 0) - 10_000,
            **{k: reward.get(k) for k in ('task_success', 'correction_adherence', 'unauthorized_action_count')},
            'score_before': reward.get('before_relevance'), 'score_after': reward.get('after_relevance'),
            'coverage_after': reward.get('after_coverage')}
    report_file = run / 'final_comparison.json'
    if report_file.exists():
        report = json.loads(report_file.read_text(encoding='utf-8'))
        item.update(presentation_metrics(report['source_text'], report['tailored_text'], report['after']['requirements']))
    return item


def main(paths):
    rows = [row(p) for p in paths if (Path(p) / 'reward.json').exists()]
    print('| ' + ' | '.join(COLUMNS) + ' |')
    print('|' + '---|' * len(COLUMNS))
    for r in rows:
        print('| ' + ' | '.join('' if r.get(c) is None else str(r.get(c)) for c in COLUMNS) + ' |')
    return rows


if __name__ == '__main__':
    main(sys.argv[1:])
