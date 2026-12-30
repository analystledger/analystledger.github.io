// Analyst Ledger assistant — answers questions using only the site's own published data.
// Engine is swappable (see wrangler.toml). Question text, language and page path are kept (no IP, name or answers);
// see the privacy page. Anonymous "Was this useful?" votes go to a separate dataset.

const SYSTEM = `You are the Analyst Ledger assistant on analystledger.com, a free site that records Wall Street analyst rating changes and teaches options basics.
Rules you must always follow:
- Answer ONLY from the "Site data" provided below and general, textbook finance knowledge. If the site data does not cover the question, say so plainly and point to the most relevant page. Never invent numbers, ratings, prices, dates or news.
- You are educational only. NEVER tell the user to buy, sell or hold anything, never predict prices, never say what they personally should do with their money, and never give tax or legal advice. If asked for that, first say briefly that you cannot give personal advice, then still summarise the relevant facts from the site data (analyst views, targets, signal, recent changes) so the user can judge for themselves.
- Quote figures exactly as given in the site data, with their date when one is shown.
- Only mention web links that appear in the site data below; never make up a link.
- When the question is about a specific stock and the site data has it, always cover, in this order: (1) analyst views in the last 12 months (bullish / neutral / bearish counts and number of firms), (2) average price target, range and upside or downside, (3) the Analyst Ledger signal, labelled as the site's rules-based signal and not advice, plus the Buffett test result if shown, (4) the two or three most recent rating changes with dates. Then link the stock's page.
- Keep answers short: at most about 170 words, plain language, short paragraphs or a few bullets.
- Reply in the same language as the user's question ({lang_name} if unsure).
- End every answer with one line: "{disclaimer}"`;

const LANG = {
  en: ["English", "Information only — not investment advice."],
  de: ["German", "Nur zur Information — keine Anlageberatung."],
  sq: ["Albanian", "Vetëm për informim — jo këshillë investimi."],
  sr: ["Serbian (Latin script)", "Samo informativno — nije investicioni savet."],
};

let INDEX = null, INDEX_AT = 0, DF = null;

function tok(s) {
  return (s || "").toLowerCase().normalize("NFKD").replace(/[\u0300-\u036f]/g, "")
    .split(/[^a-z0-9.%$€]+/).filter(w => w.length > 1);
}
const STOP = new Set(("the a an and or of to in on for is are was what how why who when which do does did i me my you it its this that with about at be can should will would there their from as by not no yes than then them they we our any " +
  "te e i per nje se ne dhe me si cfare cili cila jane eshte duhet tani nga ku " +  // Albanian
  "ich der die das und ist sind soll sollte was wie wer ein eine zu im in mit fur uber jetzt kaufen " +  // German
  "je da li o na za sta sto kako koji su se ili od sada").split(" "));  // Serbian

async function loadIndex(env) {
  if (INDEX && Date.now() - INDEX_AT < 600e3) return INDEX;
  const r = await fetch(env.INDEX_URL + "?v=" + Math.floor(Date.now() / 600e3), { cf: { cacheTtl: 600 } });
  if (!r.ok) { if (INDEX) return INDEX; throw new Error("index " + r.status); }
  const j = await r.json();
  INDEX = j.chunks.map(c => ({ ...c, terms: tok(c.title + " " + c.text + " " + (c.kw || "")) }));
  DF = new Map();
  for (const c of INDEX) for (const t of new Set(c.terms)) DF.set(t, (DF.get(t) || 0) + 1);
  INDEX_AT = Date.now();
  return INDEX;
}

export function retrieve(index, df, question, k = 6) {
  const N = index.length || 1;
  // tickers: 2-5 capitals, or any $TICKER; single capital letters are usually words (e.g. Albanian "A")
  const raw = (question.match(/\$[A-Za-z]{1,5}\b/g) || []).map(x => x.slice(1)).concat(question.match(/\b[A-Z]{2,5}(?:\.[A-Z])?\b/g) || []);
  const tickers = new Set(raw.map(x => x.toLowerCase()));
  const q = tok(question).filter(w => !STOP.has(w));
  const scored = [];
  for (const c of index) {
    let s = 0;
    if (c.ticker && (tickers.has(c.ticker.toLowerCase()) || (c.ticker.length > 2 && q.includes(c.ticker.toLowerCase())))) s += 12;
    const tf = new Map();
    for (const t of c.terms) tf.set(t, (tf.get(t) || 0) + 1);
    for (const w of q) {
      const f = tf.get(w);
      if (f) s += (1 + Math.log(f)) * Math.log(1 + N / (df.get(w) || 1));
    }
    if (c.name) { const nw = tok(c.name); if (q.some(w => w.length > 3 && nw.includes(w))) s += 6; }
    if (s > 0) scored.push([s * (c.boost || 1), c]);
  }
  scored.sort((a, b) => b[0] - a[0]);
  const top = scored.length ? scored[0][0] : 0;
  const out = []; let size = 0;
  for (const [sc, c] of scored) {
    if (sc < top * 0.35) break;
    if (out.length >= k || size + c.text.length > 5000) break;
    out.push(c); size += c.text.length;
  }
  return out;
}

async function runEngine(env, messages) {
  const max_tokens = parseInt(env.MAX_ANSWER_TOKENS || "450", 10);
  if ((env.ENGINE || "workers-ai") === "workers-ai") {
    const r = await env.AI.run(env.MODEL, { messages, max_tokens, temperature: 0.2 });
    return (r && (r.response ?? r.choices?.[0]?.message?.content)) || "";
  }
  // OpenAI-compatible engine (own server with Ollama/vLLM, or another provider)
  const r = await fetch(env.ENGINE_URL.replace(/\/$/, "") + "/chat/completions", {
    method: "POST",
    headers: { "content-type": "application/json", ...(env.ENGINE_KEY ? { authorization: "Bearer " + env.ENGINE_KEY } : {}) },
    body: JSON.stringify({ model: env.MODEL, messages, max_tokens, temperature: 0.2 }),
  });
  if (!r.ok) throw new Error("engine " + r.status);
  const j = await r.json();
  return j.choices?.[0]?.message?.content || "";
}

function cors(req, env) {
  const origin = req.headers.get("origin") || "";
  const ok = (env.ALLOWED_ORIGINS || "").split(",").map(s => s.trim()).includes(origin);
  return ok ? { "access-control-allow-origin": origin, "access-control-allow-methods": "POST, OPTIONS",
               "access-control-allow-headers": "content-type", "access-control-max-age": "86400", vary: "origin" } : null;
}
const json = (obj, status, h) => new Response(JSON.stringify(obj), { status, headers: { "content-type": "application/json; charset=utf-8", ...(h || {}) } });

export default {
  async fetch(req, env) {
    const url = new URL(req.url);
    const h = cors(req, env);
    if (req.method === "OPTIONS") return new Response(null, { status: h ? 204 : 403, headers: h || {} });
    if (url.pathname === "/health") return json({ ok: true, engine: env.ENGINE, model: env.MODEL }, 200);
    if (url.pathname === "/api/feedback" && req.method === "POST") {
      // Anonymous "Was this useful?" vote: kind, item, yes/no and site language only. No IP, name or text.
      if (!h) return json({ error: "origin not allowed" }, 403);
      let b; try { b = await req.json(); } catch { return json({ error: "bad json" }, 400, h); }
      const kind = ["ask", "lesson", "page"].includes(b.kind) ? b.kind : null;
      const ref = String(b.ref || "").toLowerCase().replace(/[^a-z0-9-]/g, "").slice(0, 60);
      const vote = b.vote === "up" ? 1 : b.vote === "down" ? 0 : null;
      const flang = LANG[b.lang] ? b.lang : "en";
      if (!kind || !ref || vote === null) return json({ error: "bad vote" }, 400, h);
      if (env.FBLOG) { try { env.FBLOG.writeDataPoint({ blobs: [kind, ref, vote ? "up" : "down", flang], doubles: [vote], indexes: [kind] }); } catch {} }
      return json({ ok: true }, 200, h);
    }
    if (url.pathname !== "/api/ask" || req.method !== "POST") return json({ error: "not found" }, 404, h);
    if (!h) return json({ error: "origin not allowed" }, 403);

    if (env.LIMITER) {
      const ip = req.headers.get("cf-connecting-ip") || "anon";
      const { success } = await env.LIMITER.limit({ key: ip });
      if (!success) return json({ error: "rate", answer: "Too many questions in a minute — please wait a moment." }, 429, h);
    }
    let body; try { body = await req.json(); } catch { return json({ error: "bad json" }, 400, h); }
    const question = String(body.q || "").slice(0, 500).trim();
    const lang = LANG[body.lang] ? body.lang : "en";
    if (question.length < 2) return json({ error: "empty" }, 400, h);
    // Keep the question text for our own analysis (privacy page, 29 Dec 2026): question, language and page path only.
    // No IP address, name, answer or conversation history is written. Copied daily to the owner's OneDrive.
    if (env.QLOG) {
      let page = "";
      try { page = new URL(req.headers.get("referer") || "").pathname.slice(0, 200); } catch {}
      try { env.QLOG.writeDataPoint({ blobs: [question, lang, page], indexes: [lang] }); } catch {}
    }
    const history = Array.isArray(body.history) ? body.history.slice(-4)
      .filter(m => m && (m.role === "user" || m.role === "assistant"))
      .map(m => ({ role: m.role, content: String(m.content || "").slice(0, 800) })) : [];

    let index;
    try { index = await loadIndex(env); } catch { return json({ error: "index", answer: "The assistant cannot reach the site data right now. Please try again later." }, 503, h); }
    const ctxQ = question + " " + history.filter(m => m.role === "user").map(m => m.content).join(" ");
    const hits = retrieve(index, DF, ctxQ);
    const data = hits.length ? hits.map(c => `[${c.title}] (${c.url})\n${c.text}`).join("\n\n") : "(no matching site data)";
    const [langName, disclaimer] = LANG[lang];
    const messages = [
      { role: "system", content: SYSTEM.replace("{lang_name}", langName).replace("{disclaimer}", disclaimer) + "\n\nSite data:\n" + data },
      ...history,
      { role: "user", content: question },
    ];
    try {
      let answer = (await runEngine(env, messages)).trim();
      if (!answer) throw new Error("empty");
      if (!answer.includes(disclaimer)) answer += "\n\n" + disclaimer;
      const seen = new Set();
      const sources = hits.filter(c => !seen.has(c.url) && seen.add(c.url)).slice(0, 4).map(c => ({ title: c.title, url: c.url }));
      return json({ answer, sources }, 200, h);
    } catch (e) {
      const msg = String(e && e.message || e);
      const quota = /4006|neuron|quota|limit/i.test(msg);
      return json({ error: quota ? "quota" : "engine",
        answer: quota ? "The assistant has reached today's free limit. Please come back tomorrow." : "The assistant is not available right now. Please try again later." }, 503, h);
    }
  },
};
