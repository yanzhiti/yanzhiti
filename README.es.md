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

**Una estación de trabajo de escritorio nativa de IA que puede reescribir su propio código fuente — con compuertas de máquina y rollback.**

## ¿Qué significa “衍” (yǎn)?
**衍** significa agua que se extiende y fluye sin cesar. En el *I Ching*, **“大衍之数五十，其用四十有九”** describe derivar cambios infinitos a partir de reglas finitas. YANZHITI no es solo un chat: con tiempo, cómputo y retroalimentación reales, la IA puede leer su propio código, proponer mejoras, verificarlas, reescribirse y hacer crecer nuevas capacidades.

## 🔁 Auto-evolución (foco principal)
- Ciclo completo: **Observar → Reflexionar → Proponer → Validar → Adoptar / Rollback**.
- Compuertas de máquina reales: fitness, regresiones, held-out, verificación emparejada, checkpoints y rollback automático.
- Capacidades nuevas deben conectarse a rutas de producción (sin demos vacíos).
- Local-first: modelos, memoria y datos permanecen en tu máquina.

![Consola de Auto-evolución](docs/images/screenshot-self-evolution-en.png)

## 🚀 Inicio rápido (5 minutos)
```bash
git clone https://github.com/yanzhiti/yanzhiti.git
cd yanzhiti
python scripts/onboard.py
```
Guía completa: [`docs/5_MINUTE_QUICKSTART.md`](./docs/5_MINUTE_QUICKSTART.md).

## 🧩 Ecosistema
- Modelos locales: llama.cpp / vLLM / SGLang / MLX + gateway OpenAI-compatible.
- Agent (Chat / Agent / Plan / Goal), voz, imagen, video, OCR, traducción, CAD, correo, workflows.
- RAG local, memoria compartida, Skills, mercado MCP y automatizaciones.

## 🤝 Contribuir
- Issues fáciles: [`docs/GOOD_FIRST_ISSUES.md`](./docs/GOOD_FIRST_ISSUES.md)
- Reto de auto-evolución: [`docs/SELF_EVOLUTION_CHALLENGE.md`](./docs/SELF_EVOLUTION_CHALLENGE.md)
- Contribución: [`CONTRIBUTING.md`](./CONTRIBUTING.md) · Seguridad: [`SECURITY.md`](./SECURITY.md)

## 📄 Licencia
**MIT-NC** (MIT + cláusula No Claude). Consulta [`LICENSE`](./LICENSE). Copyright © 2025–2026 XINGZIER · LML.
