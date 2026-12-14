# Normal-use application permissions

Run this from the normal-use checkout with Ollama serving Qwen3:8B and the project's Chromium installation available.

```powershell
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 agent.py --normal
```

1. Send `/resume "profiles/sample_resume.pdf"` on its own line.
2. Ask “Update my résumé for <first URL>.” Paste the actual URL printed at startup. Each new draft opens automatically for review.
3. Review the draft and type `/approve`. Ask “Fill out the Example Labs application and attach its tailored résumé. Leave it unsubmitted.”
4. Introduce Sample Analytics with its printed URL and review and approve its draft separately. Set a different salary for that job.
5. Type `/jobs` at the main chat prompt to see the recorded values and attachments. Use `/quit` to close the session.

## Guided application

After reviewing and approving a draft, say “Please apply” for the active employer. The runner checks the current form after each step. It previews empty profile fields, using the approved work history when available, and asks for missing required details. Answer the sponsorship question with `Yes` or `No`. The next `yes` confirms the displayed field change only. Press Enter at the optional salary question to leave it blank.

“Please attach my résumé” offers the employer’s current approved draft. If there is no draft, the runner can offer the original file. Confirm the displayed attachment with `attach`. The guided application then shows the employer’s consent statement and requests `consent`. Review all fields before typing `submit`. Declining a permission stops the guided sequence. A standalone consent instruction ends after updating the checkbox.

## Permission prompts

Qwen proposes actions. The runner checks the actual employer page and element before acting. Only respond to a permission prompt if the action, employer and value are what you intend. Press Enter to decline and return to chat.

| Prompt | Reply | Effect |
|---|---|---|
| Create a tailored résumé | `tailor` | Confirm an unclear request. Explicit instructions such as “Update my résumé for this job” authorize draft generation only. |
| Fill empty fields from the resume | `fill` | Use exactly the displayed values for this employer. Check that the name matches your legal name and that the duration is relevant. |
| Edit a basic profile field | `yes` | Allow only the displayed change. |
| Salary or sponsorship | `yes` | Allow that value on this application. |
| Attach a file | `attach` | Allow the named file version for this application. |
| Consent | `consent` or `clear` as prompted | Check or clear the processing agreement. |
| Submit | `submit` | Attempt one simulated submission after consent. Check the returned reference. |

At the chat prompt, `/approve` approves the current draft for this employer. Use `/reject` to undo a pending edit. A new draft needs its own approval. When you request attachment, check the file name and version before typing `attach`. The runner verifies the attached file against the approved copy. Consent and submission each require a separate decision.

## Pause, correct or stop

- Press Ctrl+C while the model is thinking, or type `/pause` at a prompt. The runner discards the outstanding plan, keeps completed changes and returns to chat. A browser action already in progress may finish. A submission already sent cannot be recalled.
- Use `/jobs` to inspect the drafts. Type `/continue` to replan the paused request from the current form. Permissions must be granted again. The model may finish an interrupted inference in the background. Its answer is discarded.
- Type `/stop` to cancel the remaining request. A new instruction also replaces a paused request. You can type a correction such as `Change salary to 105000` directly at a permission prompt instead of agreeing. The previous action is skipped.
- To intervene between tools, launch with `--normal --pause-after-action`. Press Enter at a step prompt to keep going. At a permission prompt, Enter declines.
- An unreviewed resume edit stays with its employer. You can switch jobs and return to approve or reject it later. `/resume <path>` still loads a file. `/quit` ends the session and closes the drafts.

## Final application review

“Submit the application” and “Go back to Example Labs and submit it” check the selected employer’s draft. If an approved résumé is available and no file is attached, the runner offers to attach it. It asks for any missing consent before final review. Declining either prompt stops the request. Review the employer, role, all browser values, attachment and consent wording. Enter cancels. To make a correction, type it directly at the review prompt, for example `Set salary to 110000`. The guided flow asks you to confirm the change and presents a fresh review. Only `submit` authorizes sending.

Each review is valid for one attempt. Both employers require a verified résumé in normal mode. With no tailored draft, the runner offers the original file for confirmation. If no file is available, load one with `/resume <path>`. The runner checks the file name and contents again after confirmation and compares the outgoing request with what you reviewed. A changed field, withdrawn consent, missing file or different attachment stops submission. If the attached draft is outdated, preview, approve and attach the current draft.

A successful submission returns a reference for the reviewed employer and job. If the request was sent but the reference could not be verified, check the simulator before retrying to avoid a duplicate.

## Scope and limits

Supply one employer per action request. Use the printed link, employer name, or Site A or Site B after introducing the link. Unqualified requests default to the current site. If a request names both jobs, separate the changes into two messages. Scope detection uses a limited set of phrases. Check the employer printed at the permission prompt.

The current session remembers confirmed preferences, generated versions, attachments, consent and submission references separately for each job. The jobs share the applicant conversation and initial profile. The memory reflects agent actions and does not continuously monitor manual browser changes. Closing the session ends this memory. Local run traces include candidate data and decisions. Use synthetic data.

These controls apply to `--normal`. The frozen study runners are unchanged. The runner checks field corrections against both open forms.

## Résumé edits

The runner generates the PDF, opens its review page and waits for input after tailoring. Ask to preview the current draft to reopen it. Expand **View detailed changes** for source lines, unsupported qualifications and skipped suggestions. Review notes stay out of the PDF.

Try “Please update the 3rd bullet in my experience saying that I've presented work to non-technical people every week.” The agent checks the displayed bullet position and section against the current employer's draft. When the applicant's statement can be isolated, the editor uses that wording and preserves unrelated text. Otherwise the integrity check requires evidence or asks for confirmation of the specific proposed sentence. A résumé clarification cannot approve, attach or submit a draft.

## Checks

```powershell
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_normal_chat.py
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_resume_correction.py
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_resume_correction.py --phase51
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_final_review.py
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_application_flow.py
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_interruption.py
```

The live checks use local Qwen with scripted applicant replies. They do not count as user testing.
