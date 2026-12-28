# Analyst Ledger assistant (Cloudflare Worker)

Answers visitors' questions on https://analystledger.com/ask.html using only the site's own data
(`docs/assets/ask_index.json`, rebuilt with the site every day).

* Deploy: automatic on every change under `worker/` (`.github/workflows/ask-worker.yml`), using the repository
  secret `CLOUDFLARE_API_TOKEN` (account id is in wrangler.toml).
* Health check: `GET https://<worker-url>/health`
* Limits: 6 questions per minute per visitor; on the Workers Free plan, Cloudflare's 10,000 Neurons a day is a
  hard daily cap (the assistant then says "come back tomorrow").
* Privacy: no questions or answers are stored; logging/observability is off.

## Swapping the AI engine
Edit `wrangler.toml` only:
* another Cloudflare model: change `MODEL`
* own server (Ollama, vLLM) or another provider: `ENGINE = "openai"`, `ENGINE_URL = "https://.../v1"`, `MODEL = "<model name>"`,
  and add the key as a Worker secret named `ENGINE_KEY` (in the Cloudflare dashboard, Worker → Settings → Variables and Secrets).
