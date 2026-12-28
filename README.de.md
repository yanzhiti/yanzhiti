<p align="center">
  <img src=".github/assets/logo.png" alt="YANZHITI" width="128" />
</p>

<h1 align="center">YANZHITI (衍智体)</h1>

<p align="center">
  <a href="./README.md">中文</a> · <a href="./README.en.md">English</a> · <a href="./README.ja.md">日本語</a> · <a href="./README.ru.md">Русский</a> · <a href="./README.vi.md">Tiếng Việt</a> · <a href="./README.es.md">Español</a> · <a href="./README.fr.md">Français</a> · <a href="./README.de.md">Deutsch</a>
</p>

<p align="center">
  <a href="https://github.com/yanzhiti/yanzhiti"><img src="https://img.shields.io/badge/GitHub-yanzhiti%2Fyanzhiti-black?logo=github" alt="GitHub"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT--NC-blue" alt="MIT-NC License"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome"></a>
</p>

**Ein AI-native Desktop-Arbeitsplatz, der seinen eigenen Quellcode sicher umschreiben kann — mit Maschinen-Gates und Rollback.**

## Was bedeutet „衍“ (yǎn)?
**衍** steht für Wasser, das sich ausbreitet und unaufhörlich fließt. Im *I Ging* beschreibt **„大衍之数五十，其用四十有九“** das Ableiten unendlicher Veränderungen aus endlichen Regeln. YANZHITI ist mehr als ein Chat: Mit Zeit, Rechenleistung und echtem Feedback kann die KI ihren eigenen Code lesen, Verbesserungen vorschlagen, prüfen, sich selbst umschreiben und neue Fähigkeiten wachsen lassen.

## 🔁 Selbst-Evolution (Kernfokus)
- Vollständiger Loop: **Beobachten → Reflektieren → Vorschlagen → Validieren → Übernehmen / Rollback**.
- Echte Maschinen-Gates: Fitness, Regressionen, Held-out, Paar-Verifikation, Checkpoints und automatischer Rollback.
- Neue Fähigkeiten müssen in Produktionspfade verdrahtet sein (keine leeren Demos).
- Local-first: Modelle, Speicher und Daten bleiben auf deinem Gerät.

![Selbst-Evolution-Konsole](docs/images/screenshot-self-evolution-en.png)

## 🚀 5-Minuten-Schnellstart
```bash
git clone https://github.com/yanzhiti/yanzhiti.git
cd yanzhiti
python scripts/onboard.py
```
Vollständige Anleitung: [`docs/5_MINUTE_QUICKSTART.md`](./docs/5_MINUTE_QUICKSTART.md).

## 🧩 Ökosystem
- Lokale Modelle: llama.cpp / vLLM / SGLang / MLX + OpenAI-kompatibles Gateway.
- Agent (Chat / Agent / Plan / Goal), Sprache, Bild, Video, OCR, Übersetzung, CAD, Mail, Workflows.
- Lokales RAG, geteilter Speicher, Skills, MCP-Marktplatz und Automatisierung.

## 🤝 Mitmachen
- Einsteiger-Issues: [`docs/GOOD_FIRST_ISSUES.md`](./docs/GOOD_FIRST_ISSUES.md)
- Self-Evolution Challenge: [`docs/SELF_EVOLUTION_CHALLENGE.md`](./docs/SELF_EVOLUTION_CHALLENGE.md)
- Contributing: [`CONTRIBUTING.md`](./CONTRIBUTING.md) · Security: [`SECURITY.md`](./SECURITY.md)

## 📄 Lizenz
**MIT-NC** (MIT + No-Claude-Klausel). Siehe [`LICENSE`](./LICENSE). Copyright © 2026 XINGZIER · LML.
