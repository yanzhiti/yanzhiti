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

**Un poste de travail de bureau AI-native capable de réécrire son propre code source — avec portes de validation machine et rollback.**

## Que signifie « 衍 » (yǎn) ?
**衍** évoque l’eau qui s’étend et coule sans fin. Dans le *Yi Jing*, **« 大衍之数五十，其用四十有九 »** exprime la dérivation d’une infinité de changements à partir de règles finies. YANZHITI ne se limite pas au chat : avec du temps, de la puissance de calcul et un vrai retour, l’IA peut lire son propre code, proposer des améliorations, les vérifier, se réécrire et faire émerger de nouvelles capacités.

## 🔁 Auto-évolution (point clé)
- Boucle complète : **Observer → Réfléchir → Proposer → Valider → Adopter / Rollback**.
- Portes machine réelles : fitness, régressions, held-out, vérification appariée, checkpoints et rollback automatique.
- Les nouvelles capacités doivent être réellement câblées dans les chemins de production.
- Local-first : modèles, mémoire et données restent sur votre machine.

![Console d'auto-évolution](docs/images/screenshot-self-evolution-en.png)

## 🚀 Démarrage en 5 minutes
```bash
git clone https://github.com/yanzhiti/yanzhiti.git
cd yanzhiti
python scripts/onboard.py
```
Guide complet : [`docs/5_MINUTE_QUICKSTART.md`](./docs/5_MINUTE_QUICKSTART.md).

## 🧩 Écosystème
- Modèles locaux : llama.cpp / vLLM / SGLang / MLX + passerelle compatible OpenAI.
- Agent (Chat / Agent / Plan / Goal), voix, image, vidéo, OCR, traduction, CAD, mail, workflows.
- RAG local, mémoire partagée, Skills, marketplace MCP et automatisations.

## 🤝 Contribuer
- Bonnes premières issues : [`docs/GOOD_FIRST_ISSUES.md`](./docs/GOOD_FIRST_ISSUES.md)
- Défi d’auto-évolution : [`docs/SELF_EVOLUTION_CHALLENGE.md`](./docs/SELF_EVOLUTION_CHALLENGE.md)
- Contribution : [`CONTRIBUTING.md`](./CONTRIBUTING.md) · Sécurité : [`SECURITY.md`](./SECURITY.md)

## 📄 Licence
**MIT-NC** (MIT + clause No Claude). Voir [`LICENSE`](./LICENSE). Copyright © 2026 XINGZIER · LML.
