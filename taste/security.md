# Security
- No model or AI credentials in GitHub, ever: not in repos, Actions secrets or workflow files. (Israel)
- No shared API keys between the humans. Each person runs agents on their own subscription or local models. (Israel)
- Agents never type, print, store or commit tokens, passwords or keys. A human enters them. (Israel)
- Credentials live outside every repo, in files readable only by their owner (chmod 600). `.env.example` holds placeholders only. (daily-highlights setup, PR #42)
- Settings objects mask secrets when printed or logged. (PR #42, kept as the pattern)
- Workers never merge their own work and never push to main; every change goes through a PR. (factory design)
