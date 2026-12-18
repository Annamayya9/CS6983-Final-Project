# Keeping the applicant in control of a job-application agent

This folder holds the project website for our CS 6983 final project. It is the same site as [tomwang777/cs6983-job-agent](https://github.com/tomwang777/cs6983-job-agent), which is what GitHub Pages serves at the address below. To publish it from this repository instead, set Pages to deploy from this branch's `docs/` folder.

Project website for our CS 6983 final project (Jingcheng Wang and Annamayya (Vineel) Vennelakanti).

**Website:** https://tomwang777.github.io/cs6983-job-agent/
**Live mode:** https://tomwang777.github.io/cs6983-job-agent/live.html

The site summarizes the tasks, the control breakdowns we found in the baseline agent, the changes we made, and our results compared with the baseline. It also embeds a demo video and links to the code.

## Live mode

`live.html` runs the two-job workflow (Case B) in the browser: two mock employer forms, a chat, and a JavaScript version of the project's tool and control layers between the agent and the page:

- approval gate: attaching, consent and submit wait for the user's **Allow**, tied to the form as it is at that moment, with a preview of exactly what would be sent;
- per-employer corrections ("change Site B salary to 110000 and leave Site A salary blank");
- source checks: numbers, tools and result words in values or résumé edits must come from the profile, the résumé or the user;
- one tailored résumé per employer; another employer's file is refused;
- a loop guard, a progress check that turns an early report into a list of what's left, an 18-step budget per request, and a 16K context window for the model.

The agent is either:

- **Scripted** (default, no install). It makes two of the baseline's mistakes on purpose, so the checks can be seen.
- **Your own Ollama model.** Start Ollama with this site allowed as an origin, then click Connect:

  ```bash
  ollama pull qwen3:8b
  OLLAMA_ORIGINS="https://tomwang777.github.io" ollama serve
  ```

  Messages go only to the Ollama address you enter. The page has no backend and stores nothing. Chrome, Edge and Firefox work; Safari may block a public page from calling `localhost`.

To run the site locally: `python3 -m http.server 8000`, then open http://127.0.0.1:8000/ (Ollama allows `127.0.0.1` origins by default).

## Code

- Everything together (baseline and proposed agents, guided study, résumé integrity checks): [Annamayya9/CS6983-Final-Project, `feature/main-with-normal-use`](https://github.com/Annamayya9/CS6983-Final-Project/tree/feature/main-with-normal-use)
- Baseline and proposed agents with the study runners: [Annamayya9/CS6983-Final-Project, `main`](https://github.com/Annamayya9/CS6983-Final-Project)
- Case B with the tool and control layers: [tomwang777/CS6983-Final-Project-Testcase, `improved-agent`](https://github.com/tomwang777/CS6983-Final-Project-Testcase/tree/improved-agent)
- Case A baseline write-up: [tomwang777/CS6983-resume-review](https://github.com/tomwang777/CS6983-resume-review)

## Privacy

No participant names, survey answers, interview notes or recordings are on this site. All candidate data is fictional.
