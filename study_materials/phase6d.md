# Phase 6D study integration

The revised launchers write under `runs/phase6d`. The earlier simulated measurements
and human sessions remain in `runs/phase6b` and `runs/phase6c`. Keep results separate
by revision and disclose repeat exposure for returning participants.

## What changed

- The proposed résumé review uses the normal editor’s bullet targeting, applicant evidence,
  addition and move logic. Each revision regenerates the browser comparison, scores, diff
  and file. Approval belongs to the displayed version. Use /undo for the last addition
  or move. Human review continues until approval or stop.
- The proposed two-job workflow uses shared employer resolution, field parsing and
  verification. A single explicit salary change on an open form goes directly to
  permission review. New instructions cancel the remaining calls in a batch.
- During proposed sessions use /pause, /continue and /stop. A paused permission
  needs fresh authorization. The two-job case remains draft-only.

## Rehearsals and sessions

Run from normal-use with Docker active. Scripted checks are development evidence.

```powershell
python phase6_study.py A smoke
python phase6_study.py B smoke
```

The separate browser checks are `resume-review/check_edits.py` and
`check_task_b_exit.py`. The former deliberately adds text outside the verbatim
task and the unchanged task grader penalizes it. Its assertions check edit location,
clarification, undo and approval independently of task success.

Finish an open session before using port 6080. Start one session at a time with
`python human_session.py P1 A`, then P1 B, P2 A and P2 B. The launcher checks
the recorded inputs and revised code hashes, asks for voluntary agreement and
collects feedback after each session.

The two cases still use task-specific browser controllers. Résumé review supports
targeted additions and moves, with the existing preference controls. It does not
expose every free-form CLI rewrite. The simulated two-job runner retains its
scheduled ending. Scripted browser checks do not establish live model performance.
