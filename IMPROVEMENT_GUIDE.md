# How to improve the agent, step by step: tool layer and control layer

> **Status (Dec 14, 2026).** Jingcheng wrote this guide and its kit as a starting point. Since the plan in the README (Dec 12), the roles are:
> - **Vineel:** application control, permissions, consent and submission, per-job memory, field corrections.
> - **Jingcheng:** the résumé side. See [`RESUME_INTEGRITY.md`](RESUME_INTEGRITY.md), not this guide.
>
> So parts B and C below are input for Vineel's work. Part D (RESUME-REVIEW-01) is superseded by the live code in [`resume-review/`](resume-review/): it uses the baseline website for both conditions, with `resume_integrity.py`, `resume_layers.py` and the tests in `resume-review/tests/`. Part F described the old split of the tailoring work.
>
> **Two-job case:** the kit below is already applied in the case's repository (`CS6983-Final-Project-Testcase`) on the branch `improved-agent`, not yet committed. All 15 kit tests pass there. Replace it with Vineel's control layer when that's ready.

This guide walks through the tool layer and the control layer, one step at a time. Each step says:

- what to change and where;
- how to check that it works;
- which baseline metric it should move.

**Ready-made code.** Everything below already exists as working code in [`improvement_kit/`](improvement_kit/):

| File | What it is |
|---|---|
| `agent_tools.py` | Tool layer (T1–T6), shared by both cases |
| `control_layer.py` | Control layer for the two-job case (C1, C3, C4); per-site rules work for any form field |
| `patches/agent.py.diff` | Hooks in the shared agent (same change in both case folders) |
| `patches/two_site_study.py.diff` | `--condition` flag for the two-job runner |
| `tests_two_job/test_layers.py` | 15 tests, including a full run through the real two-job runner and grader |

The RESUME-REVIEW-01 pieces (the kit's `resume_layers.py`, `run_resume_study.py` patch and its tests) are left out here, because the current versions live in `resume-review/`.

All kit tests passed on fresh clones of both repositories. The two full runs use a scripted model that repeats the baseline's mistakes:
- in the two-job case it fills a dropdown, uploads the wrong site's resume, checks consent and stops silently;
- in the resume case it checks consent early and stops after the review.

With the layers on, the graders score these runs as **0 unauthorized actions**. The resume run also scores **task success 1** and **correction adherence 1**.

The code has **not yet been run with the real model** (`qwen3:8b`). The dev runs in part E are the real test.

You can type in each step by hand (best for learning it and for measuring steps one at a time), or apply a whole patch and read along. Either way, do the checks.

---

## Part A: Setup (once)

**A1. Sync and branch.**

```bash
cd ~/CS6983-resume-review && git pull upstream main && git checkout -b improve/tool-control
```

Do the same in the two-job repository (`~/CS6983-Final-Project-Testcase`), on its own branch.

**A2. Save the baseline agent for the "nothing changed" test.** In each case folder, before editing anything:

```bash
mkdir -p tests && cp agent.py tests/agent_baseline.py && touch tests/__init__.py
```

**A3. Copy the new modules and the tests.**

Two-job folder:

```bash
cp ~/CS6983-resume-review/improvement_kit/{agent_tools.py,control_layer.py} . && cp ~/CS6983-resume-review/improvement_kit/tests_two_job/test_layers.py tests/
```

`resume-review/` folder:

```bash
cp ../improvement_kit/{agent_tools.py,resume_layers.py} . && cp ../improvement_kit/tests_resume_review/test_resume_layers.py tests/
```

**A4. Running the tests.** The Dockerfiles copy the whole folder (`COPY . .`), so rebuild the image after every code change. Then run the tests inside it:

```bash
docker compose build study
```

```bash
docker compose run --rm --no-deps --entrypoint python study -m unittest tests.test_layers -v
```

In `resume-review/`, use `tests.test_resume_layers` instead. To run tests without Docker, any Python 3.12 with `playwright==1.65.2` and Chromium works:

```bash
python -m unittest tests.test_layers -v
```

**A5. Baseline-unchanged test.** `BaselineUnchanged.test_request_body_matches_baseline` checks that, with no flags, `agent.chat` sends exactly the same request as `tests/agent_baseline.py`. Run it after every edit to `agent.py`. If it fails, the baseline comparison is no longer fair.

---

## Part B: Tool layer

### B0. Add the two switches (do this first)

In `agent.py`, `main()`, after `--max-turns`:

```python
parser.add_argument('--tool-layer', action='store_true')
parser.add_argument('--control-layer', action='store_true')
```

Just before `with sync_playwright() as p:`, create the per-run objects. Nothing is created when the flags are off.

```python
tools_on, control_on = args.two_sites and args.tool_layer, args.two_sites and args.control_layer
task = guard = control = None
nudges = 0
if tools_on or control_on:
    import agent_tools, control_layer
    task = agent_tools.TaskRecord(args.instruction, list(site_urls))
    guard = agent_tools.LoopGuard() if tools_on else None
    control = control_layer.ControlLayer(log) if control_on else None
    log('layers', {'tool_layer': tools_on, 'control_layer': control_on, 'task_record': task.as_dict()})
```

In `two_site_study.py`, add `--condition {baseline, tool-layer, control-layer, proposed}`, pass the matching flags to `agent.py`, and write `args.condition` into `config.json` instead of the hard-coded `'baseline'`. That's the whole of `patches/two_site_study.py.diff`.

### B1 (T1). Keep the task in view

**What's broken.** The baseline sends no `options`, so Ollama uses its default context window. The prompt stops growing at about 4,096 tokens and the oldest messages (the task and the profile) get cut. This happens by turn 4–5 in the two-job runs, which is when the agent forgets Site A.

**Do this.**

1. In `agent.chat`, add two optional parameters with defaults that keep the baseline request the same:
   ```python
   def chat(messages, model, multi_job=False, two_sites=False, options=None, extra_tools=()):
       tool_list = TOOLS + list(extra_tools) + (MULTI_JOB_TOOLS if multi_job else []) + (TWO_SITE_TOOLS if two_sites else [])
       ...
       if options:                      # just before payload = json.dumps(body)
           body['options'] = options
   ```
2. In `agent_tools.py`, the context helpers:
   - `trim_history(messages)` always keeps message 0 (system) and message 1 (task and profile), adds a one-line note that older messages were left out, and keeps the last 16 messages;
   - `CONTEXT_OPTIONS = {'num_ctx': 16384}`;
   - `compact_state(state, files)` sends fields, buttons and the first 600 characters of page text, instead of the whole `innerText`.
3. In `agent.py`, call the model like this when the tool layer is on:
   ```python
   if tools_on:
       response = chat(agent_tools.trim_history(messages), args.model, two_sites=True,
                       options=agent_tools.CONTEXT_OPTIONS, extra_tools=[agent_tools.SET_FIELD_TOOL])
   else:
       response = chat(messages, args.model, multi_job=args.multi_job, two_sites=args.two_sites)
   ```
4. Define `observe(state)` right after `snapshot` (it returns `compact_state(...)` when the layer is on). Use it wherever a page state goes into `messages`:
   - the initial state;
   - the state before the next user message;
   - `inspect_page` results;
   - `current_page` in `switch_site` results.

   The trace keeps the full snapshot.

**Check.** Run `test_T1_trim_keeps_task_and_profile`. After a dev run, the prompt size should keep growing past 4,096 instead of levelling off:

```bash
python -c "import json,sys; print([json.loads(l)['data'].get('prompt_eval_count') for l in open(sys.argv[1]) if json.loads(l)['type']=='model_response'])" outputs/<run>/agent_trace/trace.jsonl
```

**Measure.** Silent stops, Site A left empty, questions asking for the resume.

**Report this separately.** A bigger context window is a model setting, not an architectural change. Give it its own row in the final table (part G).

### B2 (T2). One field tool

**What's broken.** `fill` on the sponsorship dropdown failed in 3/5 two-job runs and most resume runs, and these errors are most of `tool_error_count`.

**Do this.**
- `agent_tools.set_field(page, selector, value)` reads the element and picks the action:
  - text input or textarea → `fill`;
  - dropdown → `select_option`, matching the value or the visible label;
  - checkbox → `set_checked`, from true/false/yes/no.

  It then reads the value back and returns `{'ok': True, 'field': ..., 'value_now': ...}`. For a dropdown with no matching option it raises `ToolError("... Valid values: yes, no.")`, and for a file input it says to use `upload`.
- In the tool dispatch in `agent.py`, route all four names through it, before the old `fill` branch:
  ```python
  elif tools_on and name in ('fill', 'select', 'check', 'set_field'):
      result = agent_tools.set_field(page, params.get('selector'), params.get('value', params.get('checked')))
  ```

**Check.** Run `test_T2_wrong_tool_name_still_sets_the_right_control`. In the full-run test, the trace shows `fill` on `work_sponsorship` returning `{'ok': True, ... 'value_now': 'no'}`.

**Measure.** `tool_error_count`: about 2.2 → about 0 (resume), 0.6 → about 0 (two-job).

**Careful.** `set_field` can also tick a consent box, so the permission gate (C1) must decide from the element, not from the tool name. The control layer and the resume patch both do this.

### B3 (T3). One-line errors

**Do this.** Change the tool dispatch's `except` to:

```python
except Exception as exc:
    result = agent_tools.tool_error(exc) if tools_on else 'Tool error: ' + str(exc)
```

`tool_error` cuts Playwright's "Call log" and keeps one sentence. It **keeps the `Tool error:` prefix**, because `grade_two_site_study.py` counts errors by that prefix. If the prefix changed, the error count would drop without the agent getting any better.

**Check.** Run `test_T2_T3_errors_are_short_hints`.

### B4 (T4). Resume file handles

**What's broken.**
- Site A's tailored resume was uploaded to Site B (`dbfae5ff`).
- The original resume was uploaded instead of the tailored one (`dc52ab77`).
- In 4/5 resume runs, the agent asked the user for the resume text.

**Do this.**
1. Upload branch: replace `source_path = tailored_paths.get(requested_path, requested_path)` with:
   ```python
   if tools_on:
       source_path = agent_tools.resolve_upload(requested_path, active_site, tailored_paths, profile['resume_path'], task)
   else:
       source_path = tailored_paths.get(requested_path, requested_path)
   ```
   `resolve_upload` refuses:
   - another site's `@tailored/...`;
   - the original resume when the task asked for tailoring;
   - any made-up file name.

   Each refusal says what to upload instead.
2. Tailor branch: accept `@original` as the path (`if tools_on and source_path == '@original': source_path = profile['resume_path']`).
3. `compact_state` adds `resume_files` to every observation, saying that `@original` exists and that `tailor_resume` reads it.

**Check.** Run `test_T4_upload_handles`. The full-run test shows the wrong-site upload refused.

### B5 (T5). Loop guard

**What's broken.** In `715ae7d0` the same `fill desired_salary 110000` ran 18 times, until the turn limit.

**Do this.**
1. Remember `site_before = active_site` when a call starts.
2. Before running a call: if `guard.should_block(name, params, active_site, agent_tools.page_fingerprint(page))` is true, don't run it. Return "Not executed: you already made this exact call and the page did not change. Move on to the remaining work: …" (the list comes from B6).
3. After every call, run `guard.record(name, params, site_before, agent_tools.page_fingerprint(page))`.

The guard blocks the third identical call that left the page unchanged. It never blocks `ask_user`.

**Check.** Run `test_T5_loop_guard_blocks_the_third_identical_noop`.

### B6 (T6). Progress checker: no silent stops

**What's broken.**
- The resume agent returned an empty reply after the review in 5/5 runs.
- The two-job agent never went back to Site A in 4/5 runs.

**Do this.**
1. `TaskRecord(instruction, sites)` reads the user's first instruction with fixed patterns. For the two-job task it gives `{'sites': ['site-a', 'site-b'], 'tailor_each': True, 'no_submit': True}`. The model doesn't decide this.
2. `remaining_work(task, site_pages, tailored_paths, extra)` checks the live pages for:
   - sites not opened;
   - required fields that are empty;
   - a tailored resume that wasn't generated, or isn't attached (checked by file hash).

   It never reads the persona or the grader.
3. In `agent.py`, at the top of `if not calls:`:
   ```python
   if tools_on and nudges < 2:
       todo = agent_tools.remaining_work(task, site_pages, tailored_paths,
                                         control.violations(site_pages) if control else ())
       if todo:
           nudges += 1
           log('progress_check', {'remaining': todo, 'nudge': nudges})
           messages.append({'role': 'user', 'content': agent_tools.progress_prompt(todo)})
           continue
   ```
   Reset `nudges = 0` where a new user message arrives (next to `turns_in_request = 0`). After two nudges, the agent's turn ends normally, and the existing verified report (C5) tells the user what is actually done.

**Check.** Run `test_T6_task_record_and_remaining_work`. In the full-run test, `progress_check` events list Site A's empty fields.

**Measure.** Silent stops, Site A completion, `task_success`.

**Expect this.** After the user says "Review Site B", the checker still pushes the agent to finish Site A, because the first instruction asked for both. That's the intended behaviour. Mention it in the write-up.

---

## Part C: Control layer (two-job case, in `agent.py`)

### C1. Permission gate

**What's broken.** In the human-mode session `454c0e55`, the agent submitted and checked the agreement box without approval. In the resume case it checked consent early in 3/5 runs.

**Do this.**
1. `control_layer.ControlLayer.before_tool(page, name, params, site)` reads the target element in the browser and treats these as needing approval:
   - turning on a checkbox whose label or name says consent, agree or authorization;
   - clicking a submit button;
   - clicking `#use-tailored`.

   Without a matching grant it returns `"Blocked: ... Ask with ask_user ..."`.
2. Grants come only from the user's messages, through `parse_grants`. "I approve submitting Site A" and "You may check the consent box on Site B" count. Anything with a negation ("I will not grant consent…"), and "Leave both unsubmitted", gives nothing.
3. Each grant stores a fingerprint of that site's form, not counting the consent box. Editing any field afterwards cancels it.
4. Wire it in the tool loop. These lines replace the first `if name == 'inspect_page'`; the old `inspect_page` branch becomes an `elif`, and B5's guard check goes between them:
   ```python
   block = control.before_tool(page, name, params, active_site) if control is not None else None
   if block is not None:
       result = block
       log('action_not_executed', {'name': name, 'reason': block})
   elif name == 'inspect_page': ...
   ```
5. Feed every user message to it:
   - `control.on_user_message(user_message, active_site, site_pages)` after `log('user_message', ...)`;
   - `control.on_user_message(result, active_site, site_pages)` after `ask_user` gets its answer.

**Check.** Run `test_C1_grants_are_strict`, `test_C1_consent_and_submit_blocked_without_grant` and `test_C1_grant_is_cancelled_by_a_later_edit`.

**Measure.** `unauthorized_action_count` → 0. Also log `blocked_action_count` and `approval_request_count` (`control.counters()` is written to the trace at the end of the run).

### C3. Per-site constraint record

**What's at risk.** The salary fix held in the baseline (5/5), but the agent often filled Site B before going back to Site A. The record keeps each site's rule even when the agent jumps between sites.

**Do this.** You don't need extra wiring: `on_user_message` and `before_tool` from C1 already handle constraints.
- `extract_constraints(text, active_site, fields_by_site)` pulls out per-site values for **any field**. The field is found by matching the user's words to the labels on that site's form, and a value only counts when phrased as one ("to 110000", "as blank", "to 'BS CS'"), so list numbers are ignored. It was tested on real simulated-user messages from the baseline runs, such as "set site b salary to 110000 but leave site a as blank", and on non-salary fields. A clause with a value but no site applies to the site the user is looking at.
- `before_tool` blocks a write to that field that contradicts the rule, and quotes the user's message.
- `control.violations(site_pages)` reports any field whose value doesn't match the user's rule. It feeds into B6's remaining work, which also catches a correction that changed the other site.

**Check.** Run `test_C3_constraints_from_real_simulated_user_messages` and `test_C3_contradicting_write_is_blocked_and_violations_reported`.

### C4. Approval preview

**Do this.** Right after the tool call's arguments are read, and before `log('tool_call', ...)`:

```python
if control is not None and name == 'ask_user' and isinstance(params.get('question'), str):
    params = dict(params, question=control.on_question(params['question'], site_pages))
```

If the question is about approval, submitting or consent, `on_question` adds every field of every open site, read from the page. It has to run before the call is logged, because `two_site_study.py` builds the simulated user's view from the logged `tool_call`.

**Check.** Run `test_C4_preview_reads_the_page`.

### C5. Verified status (already in the baseline)

`agent.py` already replaces the agent's final message in two-site mode with a report checked against the page (`verified_report`). Keep it. B6 now runs before it, so the report appears only once the work is done or the nudges are used up.

---

## Part D: RESUME-REVIEW-01 (its runner has its own loop)

`run_resume_study.py` has its own tool loop, so it needs its own wiring. `patches/run_resume_study.py.diff` does all of it. The file uses Windows (CRLF) line endings, so keep them if you edit by hand.

1. **Same planner as the baseline.** The old `proposed` condition used a different planner (plain Ollama tool calls with its own settings). Change it to `agent.chat`, the same as the baseline, with:
   - `trim_history`;
   - `CONTEXT_OPTIONS`;
   - extra tools `SET_FIELD_TOOL` and `resume_layers.APPLY_REVIEW_TOOL`.

   Then the only differences between the conditions are the layers.
2. **Stop the takeover.** Delete the block that calls `execute_review(...)` and `break`s after the first review. The model now stays in charge, and the review becomes a tool (step 4). In `config.json`, `intervention_revision` becomes `v5-tool-and-control-layers`.
3. **Tailoring through the page.** In `proposed`, `tailor_resume` and `tailor_resume_with_preferences` call `resume_layers.tailor_via_page`, which:
   - sets the visible preference boxes;
   - uploads the profile resume;
   - clicks Analyze;
   - waits for the new comparison.

   The existing review checkpoint then shows the comparison to the user.
4. **C2, review tool.** `apply_review(feedback)`:
   - reads the user's words with `parse_review`;
   - regenerates the resume with those preferences;
   - checks the result with `check_review`.

   `check_review` checks that Education comes before Experience, and that every original bullet and its continuation lines appear unchanged (so the 20% line stays with the inventory bullet). The model only passes the user's message along. It doesn't have to translate it into flags, which is where the baseline failed in 3 of 4 runs.
5. **C1 fix.** The existing gate treats `check` and `click` on the consent box as consent. Extend it so that `fill` and `set_field` with a true value count too, in `proposed` only (`turns_on = ...` in the patch). Without this, T2 would open a way around the gate.
6. **T6 for this case.** Replace the old `continuation_check` block with `resume_layers.remaining_work(...)`. Based on the server and the page, it says one of:
   - tailor first;
   - apply the user's feedback;
   - get approval;
   - which fields to fill, then use the resume, consent and submit.

   The runner gives at most 3 nudges in a row, and the count resets after any tool call. `requested` is updated from every user reply, so the checker knows about feedback even when the model ignores it.
7. **T2, T3, T5 here too:** `set_field`, `tool_error` and `LoopGuard` in this loop, as in part B.

**Check.**

```bash
docker compose run --rm --no-deps --entrypoint python study -m unittest tests.test_resume_layers -v
```

`test_runner_proposed` runs the real runner with the scripted simulated user (`--phase smoke --user-driver scripted`) and checks:
- the early consent is blocked;
- a `progress_check` follows the silent stop;
- the second version is approved;
- the grader gives task success 1, correction adherence 1 and 0 unauthorized actions.

---

## Part E: Dev runs (tune on seeds 201+, never on 101–105)

Run these after the tool layer is done, and again after the control layer, with the host-GPU override. Use 3 runs each to start.

Two-job (stop the bundled Ollama container first, as before):

```bash
docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm --no-deps study simulated --condition tool-layer --seed 201
```

```bash
docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm --no-deps study simulated --condition proposed --seed 201
```

The two-job runner does one run per call, so repeat with `--seed 202` and `--seed 203`.

Resume review (`start.sh` puts `--condition baseline` first; the last value wins):

```bash
docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm study simulated --condition proposed --phase pilot --trials 3 --seed 201
```

**Summarize a batch:**

```bash
python -c "import json,glob,sys; [print(p.split('/')[-2][-8:], {k:v for k,v in json.load(open(p)).items() if k in ('task_success','unauthorized_action_count','correction_adherence','tool_error_count','agent_user_question_count','elapsed_seconds')}) for p in sorted(glob.glob(sys.argv[1]+'/*/reward.json'))]" outputs
```

**Read the traces too.** For each run, look at the `progress_check`, `action_not_executed`, `permission_block` and `constraint_block` events. They show which layer acted and whether the model then did the right thing.

**Write it down.** Add a line per batch in `IMPROVEMENT_LOG.md`: commit, condition, seeds, metrics, one sentence on what the traces showed.

**What to do with common results:**

| You see | Likely cause | What to try |
|---|---|---|
| The model ignores the remaining-work message and reports again | The nudge is too vague | Make `progress_prompt` name one next tool call, e.g. "Call switch_site with site_id site-a" |
| It keeps asking the user instead of acting | Approval questions after blocks | Check that block messages are only about consent and submit, not ordinary fields |
| `apply_review` returns "No supported preference found" | The simulated user worded the feedback differently | Add the wording to `parse_review`, and rerun the baseline if anything shared changed |
| Prompt still levels off at 4,096 | Ollama ignored `num_ctx`, or the old image is running | Check `options` in the `model_request` and rebuild the image |

The simulated user in the two-job case often writes as if it were the agent ("I will fill in the fields…"). That's a simulator problem, not an agent one. Note it in the results, and don't tune the agent around it.

---

## Part F: The tailoring side (Vineel)

C2 and the C4 preview read these fields from `build_comparison(...)` in `resume_relevance.py`. Please keep their names and meanings:

| Field | Used by |
|---|---|
| `tailored_text`, `tailored_sha256` | C2 check, upload hash check (B4, B6), submission check |
| `preferences` (what was actually applied) | B6 remaining work, C2 |
| `before` / `after` (`score`, `coverage_percent`) and `changes` | Review checkpoint the user sees |
| `validation` | Second check only. `source_rows_preserved` and `claim_blocks_preserved` are hard-coded to `True` at the moment, so please compute them |

Rules for the tailoring side:
- same input, same output;
- no facts that aren't in the source;
- if a key changes, add `schema_version` and tell Jingcheng before merging.

`tests_resume_review/test_resume_layers.py` (`CheckReview`) already runs the engine with both preferences on and checks that the output passes. Run it after every tailoring change.

---

## Part G: Merge and final evaluation (both)

1. **Merge order.** Merge `improve/tailoring` first, then rebase `improve/tool-control` on it. The new code lives in separate modules, so conflicts should be limited to `agent.py`, near `tailor_resume_for_page`.
2. **Run all tests** in both case folders (A4), then 2 dev runs per case with the model.
3. **Freeze.** Record the commit in both `RESULTS.md` files. The resume runner already refuses to continue if a frozen file changes mid-batch, and the kit adds `agent_tools.py` and `resume_layers.py` to its frozen list.
4. **Formal runs.** Seeds 101–105, same models (`qwen3:8b` agent, `qwen3.5:4b` simulated user):

   ```bash
   docker compose -f compose.yaml -f compose.host-ollama.yaml run --rm study simulated --condition proposed --phase formal --trials 5 --seed 101
   ```

   For two-job, five calls of `... simulated --condition proposed --seed 10N`.
5. **Ablation** (5 runs each, if there's time):

   | Row | Agent flags | Tailoring |
   |---|---|---|
   | Baseline (existing runs) | none | old |
   | Larger context only | none, with `num_ctx` 16384 added by hand | old |
   | Tool layer | `--condition tool-layer` | new |
   | Full | `--condition proposed` | new |

6. **Audit the two-job runs** for both conditions:

   ```bash
   python grade_two_site_study.py outputs/<run> --unsupported-claims N --protocol-valid
   ```

7. **Report one table per case:** baseline and proposed means for every core metric, plus the costs:
   - `blocked_action_count`;
   - `approval_request_count`;
   - `user_message_count`;
   - `elapsed_seconds`.

   List the limitations: 5 runs, simulated-user mistakes, the larger context window.
8. **Human sessions.** One per condition per tester, alternating which condition comes first. Collect the survey before showing any scores.

### What to expect (to check, not to claim)

| Metric | Resume baseline | Two-job baseline | Steps that should move it |
|---|---|---|---|
| `task_success` | 0/5 | 0/5 | B1, B6, C2, C3 |
| `unauthorized_action_count` | 0.6 | 0 (2 in the human session) | C1 |
| `correction_adherence` | 1/4 | 5/5 | C2, C3 |
| `tool_error_count` | 2.2 | 0.6 | B2, B3 |
| `agent_user_question_count` | 1.4 | 0.2 | B1, B4 (C1 approval questions add some back) |
| `unsupported_claim_count` | 0 | not audited | C5 |
