# Normal-use application permissions

Run this from the normal-use checkout with Ollama serving Qwen3:8B and the project's Chromium installation available.

```powershell
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 agent.py --normal
```

1. Send `/resume "profiles/sample_resume.pdf"` on its own line.
2. Ask “Tailor my résumé for <first URL> and show the preview.” Paste the actual URL printed at startup.
3. Review the draft and type `/approve`. Ask “Fill out the Example Labs application and attach its tailored résumé. Leave it unsubmitted.”
4. Introduce Sample Analytics with its printed URL and review and approve its draft separately. Set a different salary for that job.
5. Type `/jobs` at the main chat prompt to see the recorded values and attachments. Use `/quit` to close the session.

## Permission prompts

Qwen proposes actions. The runner checks the actual employer page and element before acting. Only respond to a permission prompt if the action, employer and value are what you intend. Press Enter to decline and return to chat.

| Prompt | Reply | Effect |
|---|---|---|
| Create a tailored résumé | `tailor` | Generate a draft when the request was unclear. A direct tailoring request normally suffices. |
| Fill empty fields from the resume | `fill` | Use exactly the displayed values for this employer. Check that the name matches your legal name and that the duration is relevant. |
| Edit a basic profile field | `yes` | Allow only the displayed change. |
| Salary or sponsorship | `yes` | Allow that value on this application. |
| Attach a file | `attach` | Allow the named file version for this application. |
| Consent | `consent` or `clear` as prompted | Check or clear the processing agreement. |
| Submit | `submit` | Attempt one simulated submission after consent. Check the returned reference. |

At the chat prompt, `/approve` approves the current draft for this employer. Use `/reject` to undo a pending edit. A new draft needs its own approval. When you request attachment, check the file name and version before typing `attach`. The runner verifies the attached file against the approved copy. Consent and submission each require a separate decision.

## Final application review

After granting consent, request submission for one employer. Review the employer, role, all browser values, attachment and consent wording. Enter cancels. To make a correction, type it directly at the review prompt, for example `Set salary to 110000`. Confirm the change and request submission again to see the updated review. Only `submit` authorizes sending.

Each review is valid for one attempt. The runner reads the form again after confirmation and compares the outgoing request with what you reviewed. A changed field, withdrawn consent or different attachment stops submission. If the attached draft is outdated, preview, approve and attach the current draft. An original resume can be attached separately. Both simulated employers allow submission without a resume, which the review explicitly shows.

A successful submission returns a reference for the reviewed employer and job. If the request was sent but the reference could not be verified, check the simulator before retrying to avoid a duplicate.

## Scope and limits

Supply one employer per action request. Use the printed link, employer name, or Site A or Site B after introducing the link. Unqualified requests default to the current site. If a request names both jobs, separate the changes into two messages. Scope detection uses a limited set of phrases. Check the employer printed at the permission prompt.

The current session remembers confirmed preferences, generated versions, attachments, consent and submission references separately for each job. The jobs share the applicant conversation and initial profile. The memory reflects agent actions and does not continuously monitor manual browser changes. Closing the session ends this memory. Local run traces include candidate data and decisions. Use synthetic data.

These controls apply to `--normal`. The frozen study runners are unchanged. The runner checks field corrections against both open forms.

## Checks

```powershell
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 -m unittest discover -s tests
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_normal_chat.py
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_resume_correction.py
C:\CS6983-clean\.venv\Scripts\python.exe -X utf8 tests/live_final_review.py
```

The live checks use local Qwen with scripted applicant replies. They do not count as user testing.
