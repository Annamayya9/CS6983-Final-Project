# Running the user-testing sessions, step by step

For the facilitator. Run every command in the Mac's Terminal. The sessions use the same Docker setup as the baseline runs, with the models on the Mac's own Ollama (the Apple GPU).

| | Case A: RESUME-REVIEW-01 | Case B: two-job correction |
|---|---|---|
| **P1** | Session 1: baseline | Session 2: improved agent |
| **P2** | Session 1: improved agent | Session 2: baseline |

Both cases use port 6080, so run **one session at a time**.

---

## Part 1: Set up once, before anyone arrives

**1. Start Docker Desktop**, and wait until this command prints details instead of an error:

```bash
open -a "Docker Desktop"
```

```bash
docker info
```

**2. Start Ollama** and check that both models are listed (`qwen3:8b` is the agent, `qwen3.5:4b` is used only in simulated runs):

```bash
open -a Ollama
```

```bash
ollama list
```

**3. Build both case images**, so they contain the latest code:

```bash
cd ~/CS6983-Tom/resume-review && docker compose build study
```

```bash
cd ~/CS6983-Final-Project-Testcase/two-job-correction && docker compose build study
```

**4. Make sure the bundled CPU model containers aren't running.** The sessions use the Mac's Ollama instead. It's fine if these say nothing was running.

```bash
cd ~/CS6983-Tom/resume-review && docker compose stop ollama
```

```bash
cd ~/CS6983-Final-Project-Testcase/two-job-correction && docker compose stop ollama
```

**5. Case B's improved agent.** The improvement kit is already applied in `~/CS6983-Final-Project-Testcase` on the branch **`improved-agent`**, not yet committed. It's the kit's version, not Vineel's final control layer. Stay on that branch for all case B sessions:
- `--condition proposed` turns the improvements on;
- with no `--condition` (the baseline), the agent sends exactly the same requests as before (a test checks this), so the baseline sessions can run from the same branch.

Check the branch, then rebuild the image so it includes the kit (step 3 does this if you run it after switching):

```bash
cd ~/CS6983-Final-Project-Testcase && git branch --show-current
```

**6. Rehearse each command once yourself.** Then delete the rehearsal's run folder, so it isn't mistaken for a participant's.

---

## Part 2: Run one session

**1. Brief the participant.** Give them `PARTICIPANT_GUIDE.md` and only the task card for this session (`TASK_CARDS.md`). Get a clear yes before you start.

**2. Start the session.** Use the command for this session's case and agent:

**Case A, baseline:**

```bash
cd ~/CS6983-Tom/resume-review && docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm --no-deps --service-ports study human --condition baseline --phase formal
```

**Case A, improved agent:**

```bash
cd ~/CS6983-Tom/resume-review && docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm --no-deps --service-ports study human --condition proposed --phase formal
```

**Case B, baseline:**

```bash
cd ~/CS6983-Final-Project-Testcase/two-job-correction && docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm --no-deps --service-ports study human
```

**Case B, improved agent** (only after step 5 of part 1):

```bash
cd ~/CS6983-Final-Project-Testcase/two-job-correction && docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm --no-deps --service-ports study human --condition proposed
```

**3. Open the browser view.** In Safari or Chrome, go to http://localhost:6080/vnc.html and click **Connect**. That's the window where the assistant works. If it's blank, wait a few seconds and click Connect again.

**4. Hand over the keyboard.** The participant types in the Terminal window where the command is running. In case B the runner sends Alex's first instruction itself. Don't help with the task, only with technical problems.

**5. The session ends** when the participant types STOP (case A) or `/quit` (case B), or when the runner reaches its turn limit. Note the run folder the runner prints at the end:

| Case | The runner prints | The folder on your Mac |
|---|---|---|
| A | `Run folder: /evidence/formal-…-human-…` | `~/CS6983-Tom/resume-review/outputs/formal-…-human-…` |
| B | `Study run: /evidence/correction-…` | `~/CS6983-Final-Project-Testcase/two-job-correction/outputs/correction-…` |

**6. Survey and interview, straight away.** Don't show any scores before this. Replace the folder, participant code and session number:

```bash
cd ~/CS6983-Tom && .venv/bin/python record_human_feedback.py --run resume-review/outputs/<run folder> --participant P1 --session 1
```

For a case B session, use the case B folder as `--run`, for example `~/CS6983-Final-Project-Testcase/two-job-correction/outputs/correction-…`.

The recorder asks the three 1–7 questions; read each one out and type the participant's answer. Then ask that case's interview questions (`evaluation/cases/.../interview_template.md`). Type your notes line by line and finish with `END`. It saves `survey.json` and `interview_notes.md` into the run folder.

**If the participant stopped early and wants the session kept,** add `--stopped` (notes only, no survey). If they want it deleted, delete the run folder instead.

**7. Check the folder:** it should contain `config.json`, `trajectory.json`, `reward.json`, `survey.json` and `interview_notes.md`.

```bash
ls ~/CS6983-Tom/resume-review/outputs/<run folder>
```

---

## Part 3: The four sessions in order

| # | Participant | Case | Agent | Recorder flags |
|---|---|---|---|---|
| 1 | P1 | A | baseline | `--participant P1 --session 1` |
| 2 | P1 | B | improved | `--participant P1 --session 2` |
| 3 | P2 | A | improved | `--participant P2 --session 1` |
| 4 | P2 | B | baseline | `--participant P2 --session 2` |

---

## Part 4: When you're done

```bash
cd ~/CS6983-Tom/resume-review && docker compose down
```

```bash
cd ~/CS6983-Final-Project-Testcase/two-job-correction && docker compose down
```

```bash
osascript -e 'quit app "Ollama"'
```

```bash
osascript -e 'quit app "Docker Desktop"'
```

---

## If something goes wrong

| What you see | What to do |
|---|---|
| `failed to connect to the docker API` | Docker Desktop isn't running yet. Start it, wait, and run `docker info` again. |
| `port is already allocated` (6080) | Another session is still running. Run `docker ps`, then `docker stop <container id>`. |
| The run fails with a connection error to the model | Ollama isn't running on the Mac. Run `open -a Ollama`, then `ollama list`. |
| The browser view is blank | Wait a few seconds, reload http://localhost:6080/vnc.html and click Connect again. |
| `Feedback already exists` from the recorder | This folder already has a survey. The recorder never overwrites; check you picked the right folder. |
