# resume-review
Jingcheng?s r?sum?-review case for his teammate to test. Unzip this folder and run all commands here using Docker Desktop with Linux containers.

```powershell
docker compose up -d ollama
docker compose exec ollama ollama pull qwen3:8b
docker compose exec ollama ollama pull qwen3.5:4b
docker compose build study
docker compose run --rm study simulated --seed 101
docker compose run --rm --service-ports study human
```

In human mode open http://localhost:6080/vnc.html and click Connect. Watch the browser and answer prompts in the terminal. Run one session at a time. Each invocation starts new local websites, a clean browser and a new conversation. Evidence persists under outputs/. Stop services with `docker compose down`. Models persist between runs. Simulated sessions use a separate LLM user. Human survey and interview templates are under evaluation/cases/resume_review/.

See evaluation/cases/resume_review/PROTOCOL.md for the original task and review rules. The baseline now uses the shared agent.chat structured planner (qwen3:8b), with the original review browser controls and checkpoints. The packaged resume_relevance module generates the artifact. Earlier study results and model settings in the historical protocol describe the previous runner.
