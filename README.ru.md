<p align="center">
  <img src=".github/assets/logo.png" alt="YANZHITI" width="128" />
</p>

<h1 align="center">YANZHITI (衍智体)</h1>

<p align="center">
  <a href="https://github.com/yanzhiti/yanzhiti"><img src="https://img.shields.io/badge/GitHub-yanzhiti%2Fyanzhiti-black?logo=github" alt="GitHub"></a>
  <a href="LICENSE"><img src="https://img.shields.io/badge/License-MIT--NC-blue" alt="MIT-NC License"></a>
  <a href="CONTRIBUTING.md"><img src="https://img.shields.io/badge/PRs-welcome-brightgreen" alt="PRs Welcome"></a>
  <a href="SECURITY.md"><img src="https://img.shields.io/badge/Security-policy-grey" alt="Security"></a>
</p>


<p align="center">
  <b>AI-нативная настольная рабочая станция, способная переписывать собственный исходный код</b><br/>
  Локальные модели · Единый шлюз инференса · Мультимодальный Agent · База знаний и память · Движок самоэволюции RSI
</p>

<p align="center">
  <a href="./README.md">中文</a> · <a href="./README.en.md">English</a> · <a href="./README.ja.md">日本語</a> · <b>Русский</b> · <a href="./README.vi.md">Tiếng Việt</a> · <a href="./README.es.md">Español</a> · <a href="./README.fr.md">Français</a> · <a href="./README.de.md">Deutsch</a>
</p>

<p align="center">
  <a href="https://github.com/yanzhiti">GitHub Org</a> ·
  <a href="https://github.com/yanzhiti/yanzhiti">Repository</a> ·
  <a href="LICENSE">MIT-NC License</a> ·
  <a href="./docs/OPEN_SOURCE_GROWTH.md">План роста OSS</a>
</p>


> **ИИ, способный переписать свой исходный код — но каждое изменение проходит машинные ворота, чекпоинт и откат.**
>
> Воспроизведите 90-секундную демонстрацию офлайн: `python scripts/onboard.py`
>
> [5-минутный старт](./docs/5_MINUTE_QUICKSTART.md) · [Демо 90с](./docs/DEMO_90S.md) · [Good First Issues](./docs/GOOD_FIRST_ISSUES.md) · [Челлендж самоэволюции](./docs/SELF_EVOLUTION_CHALLENGE.md)

---

## Что означает «衍» (янь)?

**衍 (yǎn)** — иероглиф, изначально означающий воду, которая растекается и продолжает течение. В «И цзин» (Книге перемен) есть строка **«大衍之数五十，其用四十有九»** — «Великое порождение имеет пятьдесят, из них используются сорок девять»: из конечных правил порождается бесконечное разнообразие.

**YANZHITI (衍智体)** — это не просто ещё один чат-ассистент:

> **Дайте ИИ время, вычисления и реальную обратную связь — и он сможет читать свой исходный код, предлагать улучшения, проверять их, переписывать себя и выращивать новые возможности.**

Мы считаем, что следующее поколение ИИ-софта — это не «более красивый чат», а **самоэволюционирующий программный организм**. YANZHITI реализует эту идею как запускаемую, аудируемую и откатываемую систему.

---

## ✨ Чем YANZHITI отличается

### 1. Настоящая самоэволюция исходного кода (RSI)
- Цикл: наблюдение → рефлексия → предложение → проверка → принятие/откат.
- Не только промпты и память: движок может **безопасно изменять собственный исходный код** и создавать новые возможности.
- Машинные ворота: реальный fitness, регрессионные тесты, held-out, парная проверка, чекпоинты и безопасный откат.
- Проверка реальной интеграции (wiring) против «мёртвых» демо; неудачные ветки сохраняются в родословной.
- Консервативно по умолчанию: контролируемая самоэволюция, а не бесконтрольная перезапись кода.

### 2. Полноценная локальная AI-рабочая станция
- Хаб моделей, загрузки, единые движки llama.cpp / vLLM / SGLang / MLX.
- Единый OpenAI-совместимый шлюз, локальные модели и 20+ облачных провайдеров.
- Agent (Chat / Agent / Plan / Goal) + голос, изображения, видео, OCR, перевод, синхроперевод, CAD, почта, workflows.
- Локальная RAG-база знаний, общая долговременная память, Skills, MCP-маркетплейс, автоматизация.

### 3. Desktop + backend в одном open-source проекте
- Большинство проектов дают только чат-оболочку, библиотеку или облачный сервис.
- YANZHITI объединяет desktop UI, инференс, Agent, шлюз, базу знаний и RSI-движок в одном MIT-NC-проекте.

---

## 🆚 Сравнение

| Категория | Обычно | Отличие YANZHITI |
|---|---|---|
| Чат-клиент / обёртка | UI поверх внешних API | Локальный инференс + шлюз + Agent + встроенные приложения |
| Узкий ассистент | Один сценарий | Рабочая станция для мультимодального творчества, работы, знаний и RSI |
| Agent-фреймворк | Только библиотека | Готовый desktop-продукт + расширяемый backend |
| Cloud-first платформа | Данные у провайдера | Local-first, офлайн-режим, модели и память остаются у вас |
| Инструменты автокода | Разовая генерация кода | Цикл самоэволюции + машинные вердикты + родословная/откат + proof интеграции |

**Одной строкой:** открытая local-first AI-нативная desktop-система, способная проверяемо и безопасно переписывать свой исходный код и растить новые функции.

---

## 🚀 Ключевые возможности

- **Модели и инференс**: поиск и загрузка ModelScope/HuggingFace, четыре движка, единый шлюз, 20+ облачных пресетов.
- **Agent и приложения**: Chat/Agent/Plan/Goal, голосовые звонки, TTS/ASR, генерация изображений/видео, перевод, OCR, CAD.
- **Знания и память**: локальный RAG (BM25 + vector), общая память, цитаты, Skills, MCP, workflows, почта.
- **RSI-движок** (`backend/auto_evolve`): обратная связь, журнал ошибок, самовосстановление, feature foundry, ворота проверки, fitness, чекпоинты/откат, метаобучение, поиск архитектур, Rust `rsi_kernel`.

## 🧭 Структура

```text
YANZHITI/
├─ backend/        # FastAPI, auto_evolve, rsi_kernel
├─ desktop/        # Electrobun desktop app
├─ contracts/      # API/config контракты
├─ scripts/        # проверка / CI
├─ tests/          # кросс-стек и CI тесты
├─ docs/           # документация, скриншоты, план роста
├─ reports/        # аудит и вехи
└─ LICENSE         # MIT-NC
```

## ⚡ Быстрый старт

```bash
cd desktop/apps/studio
bun install --frozen-lockfile
bun run dev
```

```powershell
cd backend
python ..\scripts\setup-merged-runtime.py
python run_backend.py app --host 127.0.0.1 --port 8655
```

Проверка: `GET /api/healthz`, `GET /api/rsi/status` (порт 8655 по умолчанию).

Тесты: `cd desktop/apps/studio; bun test --isolate --timeout 60000`.

## 🛡️ Принципы безопасности самоэволюции

1. **Решение за машиной** — самооценка модели лишь справка; принятие требует реальной проверки и регрессий.
2. **Откат** — чекпоинты и родословная; при сбое автоматический возврат.
3. **Реальная интеграция** — новые возможности должны вызываться из production-путей.
4. **Ограничения** — бюджеты, cooldown, права, предохранители; консервативно по умолчанию.
5. **Local-first** — ключи, данные и модели остаются локально; не коммитить реальные секреты.

## 🌍 Open Source и сообщество

- Лицензия: **MIT-NC**.
- Нужны: адаптеры моделей/движков, MCP/Skills, ворота и бенчмарки RSI, UX desktop, мультиязычная документация.
- План роста: [`docs/OPEN_SOURCE_GROWTH.md`](./docs/OPEN_SOURCE_GROWTH.md).

<p align="center">
  <b>衍 — вода течёт и обновляется.</b><br/>
  <a href="https://github.com/yanzhiti">github.com/yanzhiti</a>
</p>
