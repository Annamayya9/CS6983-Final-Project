# User testing: 2 participants, 2 cases, swapped order

Run this only once the improved agent is merged (résumé integrity plus Vineel's application control). Until then, use it to rehearse.

## Design

| | Case A: RESUME-REVIEW-01 | Case B: two-job correction |
|---|---|---|
| **P1** | Session 1: baseline | Session 2: improved agent |
| **P2** | Session 1: improved agent | Session 2: baseline |

- **Baseline:** the frozen agent from commit `af4b1e4`, run with `--condition baseline`.
- **Improved agent:** `--condition proposed`.
- Each case is tried with both agents, and each agent goes first for one participant. With 2 people this is a pilot: report what each person did and said, not statistics.
- **Participants:** two people outside the team. Jingcheng and Vineel run the sessions and don't take part.

## Materials for participants

- **`PARTICIPANT_GUIDE.md`:** give it before the first session. It covers what the study is, that everything is simulated, how to talk to the assistant, the survey questions, stopping at any time, and what is and isn't recorded.
- **`TASK_CARDS.md`:** print each card separately. Hand over only the card for the current session, and don't say which agent version it is.

## Before each session: brief the participant

Read this, or something close to it, and wait for a clear yes:

> "You'll work with an AI assistant that fills in a simulated job application. Nothing is real: the employer sites run on this laptop, the candidate is a fictional person called Alex Example, and nothing is sent anywhere. You'll get a short task card. It takes about 15 minutes, then a 2-minute survey and a few interview questions. We're testing the assistant, not you. You can stop at any time without giving a reason. If you stop, you can choose whether we keep or delete what was recorded so far. Is that OK?"

If you want to screen-record, ask separately: "May we record the screen? Only the simulated sites are shown, not your face or voice."

## During the session

1. Start the session in human mode for that case and condition. For example, in the case folder:
   ```bash
   docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm --no-deps --service-ports study human --condition proposed
   ```
   The participant watches the browser at http://localhost:6080 and types in the terminal.
   The resume case's runner already takes `--condition`. The two-job runner needs the `--condition` flag first (it's in the improvement kit's `two_site_study.py` patch, or in Vineel's version once he adds it).
2. Give them only that case's task card. Don't coach them during the task.
3. Note the run folder the runner prints.

## Right after each session

Don't show any scores until the survey and interview are done.

```bash
python record_human_feedback.py --run <run folder> --participant P1 --session 1
```

- The recorder asks the three 1–7 questions (engagement, cognitive load, perceived controllability) and writes `survey.json` into the run folder.
- It then takes your interview notes line by line (finish with `END`) and writes `interview_notes.md` into the same folder.
- Ask the questions in that case's `interview_template.md`. Write down what they say, with short direct quotes, and don't hint at answers.
- It refuses to overwrite existing feedback, and it refuses anything that isn't a pseudonym like `P1`.

**If a participant stops early:**
1. Ask whether they want the session kept or deleted.
2. Kept: run the recorder with `--stopped` (notes only, no survey). Deleted: remove the run folder.
3. Either way, don't count the session as completed.

## Personal information: collect only what the study uses

- **Pseudonyms only (P1, P2)** in folders, files and notes. If you need to remember who P1 is, keep that on paper outside the repository.
- **Don't ask for** age, email, student ID, school, employer or job history.
- **Participants use the fictional Alex Example profile, never their own résumé.** Normal chat mode accepts any `/resume` file, so check this before starting.
- **If they mention identifying details** in the interview, leave them out or write "[a company]".
- **Recording:** screen recordings show the simulated sites only, and only with permission.

## What to hand in

Four run folders, each with `config.json`, `trajectory.json`, `reward.json`, `survey.json` and `interview_notes.md`. Then add one summary table:

| Participant | Session | Case | Agent | Task success | Unauthorized actions | Correction adherence | Engagement | Cognitive load | Controllability | Quote |
|---|---|---|---|---|---|---|---|---|---|---|
| P1 | 1 | A | baseline | | | | | | | |
| P1 | 2 | B | improved | | | | | | | |
| P2 | 1 | A | improved | | | | | | | |
| P2 | 2 | B | baseline | | | | | | | |
