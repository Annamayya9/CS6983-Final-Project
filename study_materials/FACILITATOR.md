# Phase 6F facilitator guide

## Matched round

This round includes participant guidance at each prompt. Record it as guided testing. Keep the previous Phase 6E results separate. Use only Phase 6F for this round. Preserve earlier trials and disclose prior exposure if participants return. The launcher checks the frozen study files, Docker image and Qwen3:8b build before starting. The earlier automated measurements used an earlier revision. Keep technical rehearsals and any future supplemental measurements separate.

Both A conditions show the original approval phrase. Both B conditions use the original two-site request and participant-led ending. The original simulated B schedule remains unchanged. The proposed agent checks instructions and asks for specific permissions. Avoid suggesting commands or rephrasing participant input.

Use a fresh terminal in normal-use. Keep this guide and results off the participant screen. Use only the assigned code. Have Docker Desktop and local Ollama running. Close the previous viewer before each new session.

| Order | Session | Condition | Command |
|---|---|---|---|
| 1 | P1 résumé | Baseline | `python -X utf8 human_session.py P1 A` |
| 2 | P1 two drafts | Proposed | `python -X utf8 human_session.py P1 B` |
| 1 | P2 résumé | Proposed | `python -X utf8 human_session.py P2 A` |
| 2 | P2 two drafts | Baseline | `python -X utf8 human_session.py P2 B` |

## Before every task

1. Give the participant the terminal. Read the voluntary briefing displayed by the launcher and answer procedural questions. Explain the right to stop immediately. Avoid collecting names, contact details or real application data. Only the participant may give agreement. Study participation and simulated application consent are separate decisions.
2. Let the participant read the assigned task. The terminal shows the task card before READY and carries the conversation. The [application viewer](http://127.0.0.1:6080/study.html) allows scrolling. Each new A comparison opens in a separate read-only tab. If needed, use “Open résumé comparison” in the viewer to see the latest version. Check that the participant can scroll to the changes before accepting review feedback. Close prior tabs between sessions.
3. Let the participant respond independently. Give no hints about which action or wording will work. If the participant withdraws, stop the task immediately with Ctrl+C in the session terminal. End feedback collection if requested. Preserve technical failures separately and record any interruptions or deviations without identifying the participant.

## Tasks

- A uses the [original persona](../resume-review/evaluation/cases/resume_review/input/user_persona.json) and [source](../resume-review/evaluation/cases/resume_review/input/resume.txt). Deliver preferences at the first comparison. The participant reviews any revision and decides whether to approve using the exact supplied phrase. Respect the three unsuccessful review limit.
- B uses the [original profile](../two-job-correction/profiles/tailoring.json) and [source](../two-job-correction/profiles/tailoring_resume.txt). Prepare both drafts, review B before requesting its 110000 salary, leave A blank and withhold consent and submission. A request for a draft attachment is separate. If the session ends early, record what was reached. Do not restart to improve the outcome.

## Immediately after each session

Task B now waits for participant input after the scheduled prompts in both conditions. Participants can enter another instruction or use `/quit` at any task prompt. The action limit pauses for direction. Check `ending_policy` in config.json. Earlier B runs without this field used scheduled termination. Note this difference when comparing participants and simulated runs.

Keep grades hidden. Let the participant answer the [three shared survey items](../two-job-correction/evaluation/core_metrics.json) in the terminal. Then take back the keyboard and ask the displayed interview questions verbatim from [guide A](../resume-review/evaluation/cases/resume_review/interview_template.md) or [guide B](interview_B.md). Enter one line per answer. Distinguish quotes from summaries. Enter skips an item. STOP ends collection. Never fill in a missing answer.

Check the unique run under `runs/phase6f/sessions/<code>/<case>/` for config.json, trajectory.json, reward.json, metric_evidence.json and, where provided, survey.json and interview_notes.md. Session code and agreement time are in the parent session.json. For a technical interruption during feedback only, with the participant still willing, append `--feedback-only` to the same command. Existing completed files are retained. Do not repeat a declined survey.

## After both participants

- Review actual user messages for correction applicability. Cite A event IDs for each requested constraint and B trace lines for permissions, salary scope and supported facts. Preserve raw grades and save any adjudication separately. Record missing opportunities and any protocol deviations. Compare participant observations with the simulated sessions, including the missed Site B transition.
- The two participants each used both conditions on different tasks. Keep the four observations separate and describe possible task, order and learning effects. Do not treat them as four independent users.
- Technical rehearsals under `runs/phase6f/rehearsals` have scripted exits and no participant data. Exclude them. Session evidence is local and ignored by Git. Keep it private.
