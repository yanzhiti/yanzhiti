# Contributing to YANZHITI · 衍智体

Thanks for helping build a self-evolving AI-native desktop workstation. Please read this guide before opening an issue or PR.

## 1. Code of Conduct
By participating you agree to our [Code of Conduct](./CODE_OF_CONDUCT.md).

## 2. Where to start
- Good first issues: [`docs/GOOD_FIRST_ISSUES.md`](./docs/GOOD_FIRST_ISSUES.md)
- Self-evolution challenge: [`docs/SELF_EVOLUTION_CHALLENGE.md`](./docs/SELF_EVOLUTION_CHALLENGE.md)
- Architecture and design: [`README.md`](./README.md), [`docs/FRONTEND_REFRESH.md`](./docs/FRONTEND_REFRESH.md)
- Growth plan: [`docs/OPEN_SOURCE_GROWTH.md`](./docs/OPEN_SOURCE_GROWTH.md)

## 3. Development setup

### Desktop (Electrobun + React)
```bash
cd desktop/apps/studio
bun install --frozen-lockfile
bun run dev
bun test --isolate --timeout 60000
```

### Backend (Python / FastAPI / RSI)
```powershell
cd backend
python ..\scripts\setup-merged-runtime.py   # optional isolated runtime
python run_backend.py app --host 127.0.0.1 --port 8655
python -m pytest tests/unit/auto_evolve -q -p no:cacheprovider
```

## 4. Quick verification
```powershell
python scripts/demo_self_evolution.py   # offline machine-gate demo
python scripts/rsi_challenge.py         # self-evolution challenge baseline
```

## 5. Pull request checklist
- [ ] Focused on one problem; no unrelated refactors.
- [ ] No real API keys, tokens, private data, or user logs committed.
- [ ] UI changes: English and Chinese labels updated (no VIP/activation remnants).
- [ ] Self-evolution changes: include tests and preserve machine gates/rollback safety.
- [ ] Tests added or updated; relevant test commands pass locally.
- [ ] Docs updated when public behavior or configuration changes.

## 6. Commit & PR style
- Use clear prefixes: `feat:`, `fix:`, `docs:`, `test:`, `chore:`, `refactor:`.
- Explain **what changed, why, and how it was verified** in the PR description.
- Keep PRs reviewable; large changes should be split into logical commits.

## 7. Security
Do not open public issues for vulnerabilities. Follow [`SECURITY.md`](./SECURITY.md).

## 8. License
Contributions are accepted under the project license ([`LICENSE`](./LICENSE), MIT-NC: MIT + No Claude Clause).
