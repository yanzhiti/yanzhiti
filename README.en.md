<p align="center">
  <img src=".github/assets/logo.png" alt="YANZHITI" width="128" />
</p>

<h1 align="center">YANZHITI</h1>

<p align="center">
  <a href="https://github.com/yanzhiti/yanzhiti"><img src="https://img.shields.io/badge/GitHub-yanzhiti%2Fyanzhiti-black?logo=github" alt="GitHub"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT--NC-blue" alt="MIT-NC License"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome"></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Security-policy-grey" alt="Security"></a>
</p>


<p align="center">
  <b>An AI-native desktop workstation that can evolve its own source code</b><br/>
  Local models · Unified inference gateway · Multimodal Agent apps · Knowledge & memory · RSI self-evolution engine
</p>

<p align="center">
  <a href="./README.md">中文</a> · <b>English</b> · <a href="./README.ja.md">日本語</a> · <a href="./README.ru.md">Русский</a> · <a href="./README.vi.md">Tiếng Việt</a> · <a href="./README.es.md">Español</a> · <a href="./README.fr.md">Français</a> · <a href="./README.de.md">Deutsch</a>
</p>

<p align="center">
  <a href="https://github.com/yanzhiti">GitHub Org</a> ·
  <a href="https://github.com/yanzhiti/yanzhiti">Repository</a> ·
  <a href="LICENSE">MIT-NC License</a> ·
  <a href="./docs/OPEN_SOURCE_GROWTH.md">Open-source growth plan</a>
</p>


> **An AI that can rewrite its own source code — with machine gates and rollback.**
>
> Reproduce the 90-second self-evolution demo offline (no model required):
> `python scripts/onboard.py`
>
> [5-min Quickstart](./docs/5_MINUTE_QUICKSTART.md) · [90s Demo script](./docs/DEMO_90S.md) · [Good First Issues](./docs/GOOD_FIRST_ISSUES.md) · [Self-Evolution Challenge](./docs/SELF_EVOLUTION_CHALLENGE.md)

---

## What does “YAN” (衍) mean?

**衍 (yǎn)** originally depicts water spreading and flowing onward. In the *I Ching* (Book of Changes), the famous line **“大衍之数五十，其用四十有九”** (*the Great Expansion has fifty, of which forty-nine are used*) describes deriving endless change from a finite set of rules.

That is the idea behind **YANZHITI (衍智体)**. It is not just another assistant that answers questions — it is a system built on one bold premise:

> **Given time, compute, and real feedback, an AI can read its own source code, propose improvements, verify them, rewrite itself, and keep growing new capabilities.**

We believe the next generation of AI software is not a prettier chat box, but a **self-evolving software organism**. YANZHITI turns that idea into a runnable, auditable, rollback-safe system — not just a demo.

---

## ✨ Why YANZHITI?

### 1. Real source-level self-evolution (RSI)
- Full loop: observe → reflect → propose → verify → adopt / rollback.
- Not limited to prompts or memory: the engine can **modify its own source code** and grow reusable new features.
- Machine-gated verification: real fitness, regression tests, held-out checks, paired verification, checkpoints and safe rollback.
- Wiring checks prevent dead-code demos; failed branches stay in a traceable lineage.
- Conservative by default: a **controllable self-evolving system**, not uncontrolled code rewriting.

### 2. Complete local-first AI workstation
- Model hub, download manager, and four unified runtimes: llama.cpp / vLLM / SGLang / MLX.
- Unified OpenAI-compatible gateway, combining local models with 20+ cloud providers.
- Agent (Chat / Agent / Plan / Goal) plus Voice / Image / Video / OCR / Translate / Live Interpreting / CAD / Mail / Workflow apps.
- Local RAG knowledge base, shared long-term memory, Skills, MCP marketplace, automations.

### 3. Desktop + backend engine in one open-source project
- Most projects ship only a chat shell, a framework library, or a cloud service.
- YANZHITI combines the desktop UI, inference services, Agent, gateway, knowledge base and RSI engine in one MIT-NC-licensed project: use it as a product or reuse its parts.

---

## 🆚 How it differs

| Category | Typical shape | What makes YANZHITI different |
|---|---|---|
| Chat client / AI wrapper | Chat UI calling external APIs | Local inference runtime + gateway + Agent + built-in apps |
| Single-purpose assistant | One scenario (chat, image, etc.) | Desktop workspace for multimodal creation, productivity, knowledge and RSI |
| Agent framework / library | Developer toolkit only | Usable desktop product + hackable backend engine |
| Cloud-first platform | Data hosted by a vendor | Local-first, offline-capable; models and memories stay on your machine |
| Auto-code tools | One-shot code generation | Full self-evolution loop + machine verdicts + lineage/rollback + wiring proof |

**One-line difference:** an open-source, local-first AI-native desktop system that can safely and verifiably rewrite its own source code and grow new capabilities.

---

## 🚀 Core features

### Models & inference
- **Model hub**: ModelScope / HuggingFace search, repo/file downloads, resumable transfers.
- **Unified runtimes**: llama.cpp (GGUF), vLLM, SGLang, MLX with hot switching.
- **Unified gateway**: single endpoint, model routing, Chat Completions / Responses / Anthropic Messages.
- **Cloud + local**: 20+ OpenAI-compatible provider presets; connect any private endpoint.

### Agent & built-in apps
- **Agent**: Chat / Agent / Plan / Goal modes with tools, workspace access, files and terminal.
- **Multimodal**: voice calls, TTS/ASR, image/video generation, live interpreting, translation, OCR, CAD.
- **Knowledge & memory**: local RAG (BM25 + vector hybrid retrieval), shared memory, citations.
- **Extensions**: Skills, MCP plugin market, scheduled automation, mail, workflow, Markdown.

### RSI self-evolution engine (`backend/auto_evolve`)
- **Feedback loop**: success/failure traces, failure ledger, self-healing, skill extraction.
- **Capability generation**: feature foundry, proposals, registry, wiring executor and wiring guards.
- **Verification gates**: multi-gate source verification, real fitness, regression/held-out checks, adaptive gates, rollback checkpoints.
- **Higher-level evolution**: meta-learning, architecture search, APEX asset pipeline, training/export, Rust `rsi_kernel`.
- Docs: `backend/auto_evolve/engine/ENGINE_README.md`.

---

## 🔁 Self-Evolution (core highlight)

Self-Evolution is not a settings page — it is the heart of YANZHITI. A local model proposes code patches, then an 「Observe → Reflect → Propose → Validate → Adopt / Rollback」 pipeline with 12 machine gates decides whether anything lands. Failures roll back automatically; wins accumulate as new capabilities.

![Self-Evolution console (English UI)](docs/images/screenshot-self-evolution-en.png)

*English UI: Self-Evolution console with evolution pipeline, control center, RSI/Foundry status and decision log.*

## 📸 Screenshots

<table>
  <tr>
    <th align="center">Cloud models</th>
    <th align="center">Coding tool integrations</th>
  </tr>
  <tr>
    <td><img src="docs/images/screenshot-cloud-service.png" alt="Cloud models" width="100%"/></td>
    <td><img src="docs/images/screenshot-integrations.png" alt="Integrations" width="100%"/></td>
  </tr>
  <tr>
    <th align="center">Live voice</th>
    <th align="center">Text-to-speech</th>
  </tr>
  <tr>
    <td><img src="docs/images/screenshot-voice.png" alt="Live voice" width="100%"/></td>
    <td><img src="docs/images/screenshot-tts.png" alt="TTS" width="100%"/></td>
  </tr>
  <tr>
    <th align="center" colspan="2">Model setup wizard</th>
  </tr>
  <tr>
    <td colspan="2"><img src="docs/images/screenshot-model-chooser.png" alt="Model setup wizard" width="100%"/></td>
  </tr>
</table>

---

## 🧭 Project layout

```text
YANZHITI/
├─ backend/                  # FastAPI backend, auto_evolve RSI engine, rsi_kernel
│  ├─ src/yanzhiti/          # App, routers, Agent, providers
│  ├─ auto_evolve/           # RSI / self-evolution engine, features and tests
│  ├─ rsi_kernel/            # Lightweight Rust RSI kernel
│  └─ scripts/               # Launch, audit and evolution scripts
├─ desktop/                  # Electrobun desktop app (apps/studio + config)
├─ contracts/                # Cross-stack API and config contracts
├─ scripts/                  # One-shot verification / CI gates
├─ tests/                    # Cross-stack and CI tests
├─ docs/                     # Docs, screenshots and growth plan
├─ reports/                  # Audits, milestones and verification records
└─ LICENSE                   # MIT-NC
```

## ⚡ Quick start

### Desktop
```bash
cd desktop/apps/studio
bun install --frozen-lockfile
bun run dev
```

### Backend
```powershell
cd backend
python ..\scripts\setup-merged-runtime.py   # optional: isolated runtime
python run_backend.py app --host 127.0.0.1 --port 8655
```

Health checks:
- `GET http://127.0.0.1:8655/api/healthz`
- `GET http://127.0.0.1:8655/api/rsi/status`

### Tests
```powershell
cd desktop/apps/studio
bun test --isolate --timeout 60000

cd ..\..\backend
python -m pytest tests/unit/auto_evolve -q -p no:cacheprovider
```

---

## 🛡️ Self-evolution safety principles

1. **Machine verdicts first** — model self-assessment is advisory; adoption requires real verification and regression gates.
2. **Rollback-safe** — source changes use checkpoints and lineage records; failures roll back automatically.
3. **Real wiring** — new capabilities must be referenced by production call paths, not hollow demos.
4. **Bounded** — budgets, cooldowns, permissions and circuit breakers; conservative by default.
5. **Local-first** — keys, data and models stay local; never commit real credentials.

---

## 🌍 Open source & community

- License: **MIT-NC** (MIT + No Claude Clause) — free to use, modify, distribute and integrate commercially under the MIT terms, subject to the No Claude Clause in LICENSE.
- Contributions welcome: model/engine adapters, MCP/Skills, self-evolution gates & benchmarks, desktop UX, multilingual docs.
- Good entry points for global developers:
  - `good first issue`: docs/translations, example configs, UI polish, test coverage.
  - `help wanted`: new inference backends, Agent tools, MCP connectors, RSI benchmarks.
  - `research`: verifiability of source self-evolution, rollback strategy, safety boundaries, new evolution algorithms.
- See [`docs/OPEN_SOURCE_GROWTH.md`](./docs/OPEN_SOURCE_GROWTH.md) for the growth and collaboration plan.

---

<p align="center">
  <b>衍, water spreading onward — ever new, ever expanding.</b><br/>
  <a href="https://github.com/yanzhiti">github.com/yanzhiti</a>
</p>
