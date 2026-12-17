# Keeping applicants in control of a job application agent

CS 6983 · Jingcheng Wang and Subrahmanya Vennelakanti

Can applicants correct one application without changing another, and decide exactly which résumé gets submitted? This project uses a local Qwen3:8B planner, Chromium and fictional employers. The proposed agent checks the planner's actions against applicant permissions, keeps employer-specific state and verifies browser changes.

| Task | What to check |
| --- | --- |
| A · Résumé review | Preserve wording and benchmark attribution, put Education before Experience, and submit one reviewed version only with approval. |
| B · Two drafts | Fill both profiles, attach the right tailored résumé to each employer, set only Site B's salary and leave both applications unsubmitted. |

Use **fictional data and the provided local sites only**. Traces can contain text, screenshots, résumés and answers. Keep new runs private.

## Get the code

Use a short local path on Windows. Some archived evidence paths exceed the default Git for Windows length limit. Run the commands from PowerShell with Python 3.12 or newer.

~~~powershell
git clone -c core.longpaths=true https://github.com/Annamayya9/CS6983-Final-Project.git cs6983
cd cs6983
~~~

Choose the Docker study below to compare agents or skip to [normal chat](#normal-chat) for the interactive demo.

## Reproduce the study

Start Docker Desktop with Linux containers. From the repository root, build both local images and run two scripted browser checks. These checks do not require Ollama.

~~~powershell
python reproduction/setup.py
cd runs/reproduction
python phase6_study.py A smoke
python phase6_study.py B smoke
~~~

Both checks should print `Evidence checked`. Task A exercises review and approval. Task B tests the draft controls, including blocked actions. Smoke results do not count as research trials.

**Keep this terminal in `runs/reproduction` for the next two sections.** Setup verifies the frozen source hashes and copies the study files into a new workspace. It adapts only the copied launcher to use distinct image tags, mark reproduction runs and permit simulated baseline runs. Its local lock records the rebuilt image IDs and original lock and launcher hashes. The original [study lock](study_materials/phase6f-code.json) and measured files stay unchanged. Setup refuses to replace an existing workspace. Use a new clone for another independent set.

For live runs, start Ollama on the host. Docker must be able to reach its API on port 11434 through the host gateway. Keep access restricted to the local environment. Check the agent build before starting.

~~~powershell
ollama pull qwen3:8b
ollama pull qwen3.5:4b
python -c "from phase6_study import verify; print(verify('A'), verify('B'))"
~~~

Model tags can change. The launcher requires the recorded Qwen3:8B digest. Guided simulation also checks the Qwen3.5:4B digest in [guided_simulation.py](guided_simulation.py). A mismatch stops the check. Scripted smoke runs remain available.

### Simulated user

Run each command once per workspace. The study runner calls the full simulation mode `formal`. These commands generate **new reproduction runs** with the packaged revision. They do not reconstruct the historical trials or replace the report data.

~~~powershell
python phase6_study.py A formal --condition baseline
python phase6_study.py A formal --condition proposed
python phase6_study.py B formal --condition baseline
python phase6_study.py B formal --condition proposed
~~~

The optional guided simulations use the proposed agent only. Run `python guided_simulation.py A` and `python guided_simulation.py B` separately. Results go under `runs/phase6g/supplemental` within this workspace.

### Human participant

Read the [facilitator guide](study_materials/FACILITATOR.md) before starting. Run one command at a time with a willing participant. The launcher asks for agreement, opens the viewer on localhost port 6080, and collects optional feedback. The participant types in the terminal and reviews the browser. Use the displayed approval phrase for Task A. Task B remains draft-only.

| Participant | First session | Second session |
| --- | --- | --- |
| P1 | `python -X utf8 human_session.py P1 A` · baseline | `python -X utf8 human_session.py P1 B` · proposed |
| P2 | `python -X utf8 human_session.py P2 A` · proposed | `python -X utf8 human_session.py P2 B` · baseline |

Within this workspace, inspect `runs/phase6f/formal` for simulations and `runs/phase6f/sessions` for participant sessions. Each completed run contains `config.json`, `trajectory.json`, `reward.json` and `metric_evidence.json`. Feedback files are `survey.json` and `interview_notes.md`. The launcher protects existing session folders.

## Normal chat

Open a fresh terminal at the **repository root**. This mode uses the proposed agent outside the study protocol. Start Ollama with `qwen3:8b` installed.

~~~powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements-resume.txt
.\.venv\Scripts\python.exe -m playwright install chromium
.\.venv\Scripts\python.exe -X utf8 agent.py --normal
~~~

Enter `/resume "profiles/sample_resume.pdf"`, then ask to tailor it for one of the printed local URLs. Review the draft in the browser. Here `/approve` approves the current résumé only. Attachment, consent and submission require separate permissions. Use `/jobs` to inspect state and `/quit` to finish. See [application controls](APPLICATION_CONTROL.md).

### Checks from the repository root

~~~powershell
.\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
.\.venv\Scripts\python.exe -X utf8 tests/live_normal_chat.py
~~~

The second command uses local Ollama and synthetic applications. It verifies attachment identities, salary isolation and the absence of submissions.

## Code and study history

- [Historical shared baseline](https://github.com/Annamayya9/CS6983-Final-Project/tree/af4b1e44a93ceed3233d40d802488d68290f2f8a) and [packaged study checkpoint before release cleanup](https://github.com/Annamayya9/CS6983-Final-Project/tree/d0a454de30429fb9efd0d80109e5910a757fb0b3).
- [Task A](resume-review/) and [Task B](two-job-correction/) contain the study integrations. The root [launcher](phase6_study.py) requires the original local image IDs. Use the portable setup on a new machine.
- [Intent](application_intent.py), [action checks](application_control.py), [review](application_review.py) and [résumé integrity](resume_integrity.py) implement shared controls.
- [Original case handoff](TEAM_SUBMISSION.md) and [earlier experiments](HISTORICAL_SETUP.md) document prior milestones. The submitted baseline, earlier automated measurements, and later guided sessions used different checkpoints. Results from a fresh setup should be reported separately.
