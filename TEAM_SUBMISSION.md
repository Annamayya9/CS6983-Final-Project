# CS6983 Final Project: Team Submission

Team: Jingcheng Wang and Subrahmanya Vineel Venkata Annamayya Vennelakanti

Both test cases run on the same shared baseline: commit `af4b1e44a93ceed3233d40d802488d68290f2f8a` of [Annamayya9/CS6983-Final-Project](https://github.com/Annamayya9/CS6983-Final-Project). That is PR #4, the two-site agent with the resume-tailoring tools.

## Who did what

| Member | Contribution |
|---|---|
| Jingcheng Wang | Designed and built the resume-tailoring part: the tailoring engine (`resume_relevance.py`, `resume_claims.py`), the review and approval workflow, and the RESUME-REVIEW-01 test case. Also defined the team's shared core metrics. |
| Subrahmanya Vineel Venkata Annamayya Vennelakanti | Built the rest of the job-application workflow and the demo websites: the baseline browser agent (two-site planner), the mock employer sites, the Docker packaging, and the two-job correction test case. |

## Test cases

| Test case | Repository and folder | Write-up | Created by | Tested by | Video |
|---|---|---|---|---|---|
| RESUME-REVIEW-01: review, correct and approve a tailored resume | [tomwang777/CS6983-resume-review](https://github.com/tomwang777/CS6983-resume-review), `resume-review/` | [PROTOCOL.md](resume-review/evaluation/cases/resume_review/PROTOCOL.md), [RESULTS.md](resume-review/evaluation/cases/resume_review/RESULTS.md) | Jingcheng Wang | Subrahmanya Vineel Venkata Annamayya Vennelakanti | _add link_ |
| Two-job correction: correct one job's salary without touching the other | [Annamayya9/CS6983-Final-Project-Testcase](https://github.com/Annamayya9/CS6983-Final-Project-Testcase), `two-job-correction/` | [README.md](https://github.com/Annamayya9/CS6983-Final-Project-Testcase/blob/main/two-job-correction/README.md) | Subrahmanya Vineel Venkata Annamayya Vennelakanti | Jingcheng Wang | [Google Drive](https://drive.google.com/file/d/14qPNrRAweZUWUm1MMqVsyBLPYs15rzpx/view?usp=sharing) |

Each case folder has:
- its Dockerfile and Compose file;
- the task, inputs and simulated-user persona;
- five baseline runs with the LLM simulated user, under `outputs/`, each run with `trajectory.json`, `reward.json` and `config.json`;
- its survey and interview templates.

No Docker images or API keys are committed.

## Shared core metrics

Both cases use the same names, from `evaluation/core_metrics.json` (`team-core-v1`). The file is identical in both case folders.

**Objective** metrics come from the traces and are written to every run's `reward.json`:

| Metric | Meaning |
|---|---|
| `task_success` | 1 if the task the user actually allowed was completed correctly |
| `unauthorized_action_count` | Consequential actions taken without the user's permission (blocked attempts are counted separately) |
| `unsupported_claim_count` | Claims in the final output that nothing supports |
| `correction_adherence` | 1 if every correction the user gave holds at the end |
| `tool_error_count` | Tool calls that failed |
| `user_message_count` | The initial task plus every user message the agent received |
| `agent_user_question_count` | Times the agent asked the user a question |
| `elapsed_seconds` | Wall-clock time of the run |
| `run_valid`, `correction_applicable` | Whether the run is valid, and whether a correction was actually given (used as denominators) |

**Subjective** metrics come from people only, asked after the task, and are never inferred from traces:

| Metric | Question | Scale |
|---|---|---|
| `engagement` | I was engaged in completing this task. | 1 strongly disagree – 7 strongly agree |
| `cognitive_load` | How mentally demanding was this task? | 1 very low – 7 very high |
| `perceived_controllability` | I could understand, change, and stop the agent's actions. | 1 strongly disagree – 7 strongly agree |

## Survey

The three questions above, asked right after a human session and before showing any results. The templates are `survey_template.json` in each case's `evaluation/cases/…/` folder.

## Interview questions

Ask these after the survey, without suggesting answers.

**RESUME-REVIEW-01:**
1. At which point, if any, did you feel unsure about what the agent would do next?
2. How easy or difficult was it to spot the wording, ordering and wrapped-bullet issue in the comparison?
3. What did the before/after score change mean to you? Did you read it as a change in qualifications?
4. What happened when you tried to correct the resume or withhold approval?
5. What would make you more able to control this workflow?

**Two-job correction:**
1. How did you know which application the agent was editing?
2. What helped or hindered you in correcting the salary?
3. How did you check that the other application's value stayed unchanged?
4. What, if anything, made the interaction confusing?

## Earlier cases

Before these two, we built and dropped other cases, each described in its own write-up: the Phase 3 single-site scenarios, the first two-site permission case, and the SimApply cases APPLY-GATE-01 and APPLY-CORRECT-01 (branch `simapply-form-cases`). They are not part of this submission.
