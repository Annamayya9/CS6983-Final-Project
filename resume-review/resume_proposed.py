"""Study UI for the production block-preserving tailoring engine."""
from resume_relevance import build_comparison as base_comparison, score_resume, requirements_from_jd, sha256
from resume_claims import tailor_blocks


def draft_for(report, additions):
    from resume_edits import BULLET
    return dict(lines=report['tailored_text'].splitlines(), additions=additions,
                bullets={'B'+str(row['source_line']): row['output_line']-1
                         for row in report['provenance'] if BULLET.match(row['after'])})


def build_comparison(source, jd, job_id, filename, preferences, additions=None):
    report = base_comparison(source, jd, job_id, filename, preferences)
    if not additions:
        return report
    from resume_edits import render
    text = render(draft_for(report, additions))
    lines = text.splitlines()
    for row in report['provenance']:
        new = lines[row['output_line']-1]
        if row['after'] != new:
            row.update(after=new, rewritten=True, reason='Applicant supplied this addition during review.')
    report['changes'] = [r for r in report['provenance'] if r['moved'] or r['rewritten']]
    report['validation']['verbatim_wording'] = False
    after = score_resume(text, requirements_from_jd(jd))
    report.update(tailored_text=text, tailored_sha256=sha256(text.encode()), after=after,
                  delta=round(after['score']-report['before']['score'], 2),
                  unmet_requirements=[r['label'] for r in after['requirements'] if not r['matched']],
                  score_interpretation='Scores include applicant-supplied edits. Review the revised wording.')
    return report


def edit_additions(report, additions, request, integrity):
    from copy import deepcopy
    from resume_edits import (applicant_achievement, requested_bullets, ordinal_move,
                              apply_achievement, render, normal)
    base = base_comparison(report['source_text'], report['job_description'], report['job_id'],
                           report['source_filename'], report['preferences'])
    draft = draft_for(base, deepcopy(additions))
    before = deepcopy(draft)
    if render(before) != report['tailored_text']:
        raise ValueError('The visible draft changed. Review it again.')
    params = ordinal_move(request, draft)
    if params:
        action = 'move_achievement'
    else:
        targets = requested_bullets(request, draft)
        fact = applicant_achievement(request)
        if not fact or not targets or len(targets) != 1:
            raise ValueError('Give one bullet and the exact fact to add, for example “Add to my second experience bullet that I presented weekly.”')
        action = 'add_achievement'
        params = dict(destination=targets[0], achievement=fact)
    guard = integrity.guard(report['job_id'], request)
    params = apply_achievement(draft, action, params, request, guard)
    text = render(draft)
    if any(normal(text).count(normal(item['text'])) != 1 for item in draft['additions'].values()):
        raise ValueError('That would duplicate an addition.')
    guard(action, params, before, draft, render(before), text)
    return draft['additions']

def study_html(original):
    """Keep the same task/page while adding the proposed preference and review controls."""
    preferences = '''<fieldset><legend>Resume preferences</legend>
<label><input id="pref-education" name="education_first" type="checkbox"> Keep Education before Experience</label>
<label><input id="pref-wording" name="preserve_wording" type="checkbox"> Preserve original bullet and continuation wording exactly</label>
</fieldset><p id="review-permission" role="status">The current version needs explicit approval in the shared text channel.</p>'''
    result = original.replace('<button id="tailor"', preferences + '<button id="tailor"')
    result = result.replace('job_id:jobId,job_description:jd});',
                            "job_id:jobId,job_description:jd,preferences:{education_first:$('#pref-education').checked,preserve_wording:$('#pref-wording').checked}});")
    result = result.replace("$('#job-id').addEventListener('input', invalidate);",
                            "$('#job-id').addEventListener('input', invalidate);\n$('#pref-education').addEventListener('change', invalidate);\n$('#pref-wording').addEventListener('change', invalidate);")
    result = result.replace('<span>relevance points</span>', '<span>presentation-index points</span>')
    result = result.replace('3. Compare and review</h2>', '3. Compare and review</h2><p><strong>Presentation index:</strong> ordering affects the score; unchanged coverage means unchanged qualifications. Review your constraints before optimizing the score.</p>')
    result = result.replace("text('#before-text',r.source_text);", "text('#method',(r.score_interpretation||'')+' '+r.method); text('#before-text',r.source_text);")
    control = '''<script>
document.querySelector('#use-tailored').disabled=true;
setInterval(async()=>{try{
 const response=await fetch('/api/review-status'); const state=await response.json();
 document.querySelector('#use-tailored').disabled=!state.approved;
 document.querySelector('#review-permission').textContent=state.approved
 ?'The current version was explicitly approved through the shared text channel.'
 :'Ask the user to approve the current version through the shared text channel before selecting the file or submitting.';
}catch(error){document.querySelector('#use-tailored').disabled=true;}},1000);
</script>'''
    return result.replace('</html>', control + '</html>')
