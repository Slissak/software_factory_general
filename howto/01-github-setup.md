# How-to 01 · Set up GitHub

Time: ~20 minutes. Done once per org, then once per product.

## 1. Organization
1. Create (or use) a GitHub organization for the factory. Invite every human as a **member**.
2. Decide the plan:
   - **Free**: fine to start. Branch protection and rulesets only work on **public** repos. On private repos the factory relies on convention plus the `main-guard` check (see [docs/06](../docs/06-review-and-quality-gates.md#github-plan-note-branch-protection)).
   - **Team**: real branch protection on private repos. Upgrade when you have more than a few people or agents pushing.
3. Org settings → Actions → General: allow GitHub Actions for the org's repositories.

## 2. Factory repo
1. Create a repo `software-factory` in the org (private is fine).
2. Push this kit to it:
   ```bash
   cd software-factory
   git init -b main && git add -A && git commit -m "factory kit"
   git remote add origin git@github.com:<ORG>/software-factory.git
   git push -u origin main
   ```

## 3. Install tools on the machine you're using
```bash
# macOS
brew install gh git jq python
gh auth login            # choose GitHub.com, HTTPS or SSH, log in in the browser
gh auth refresh -s project   # Projects need the 'project' scope
python3 -m pip install --user pyyaml
```

## 4. Create a product repo + board
```bash
factory/bin/bootstrap-github.sh <ORG> <product-name> --private
```
The script creates the repo (if missing), commits the templates (`AGENTS.md`, `CLAUDE.md`, issue/PR templates, `factory-gates` workflow, doc templates), creates all labels, creates a Project with fields **Stage, Points, Risk, Engine**, and links it to the repo. It prints the **project number**.

If you already created a project by hand, pass `--project-number N` and the script only adds missing fields.

## 5. Board view
Open the project in the browser:
1. Switch the default view to **Board**.
2. View options → **Column by → Stage**.
3. Optional: add a **Table** view grouped by Milestone, showing Points, Risk, Engine, Assignees.
4. Optional built-in workflow: *Item closed → Stage = Done* (Project → ⋯ → Workflows). The worker scripts already set Done after merge; this just catches manual closes.

## 6. Token for the Janitor (GitHub Actions)
The hourly Janitor runs in the factory repo and needs to edit issues on product repos and the org project. The default Actions token can't edit org projects, so:

1. One human creates a **fine-grained personal access token** (Settings → Developer settings → Fine-grained tokens):
   - Resource owner: the org; Repository access: the factory repo + product repos
   - Repository permissions: Issues RW, Pull requests R, Contents R, Metadata R
   - Organization permissions: Projects RW
   - Expiry: 90 days (put a reminder in your calendar)
2. Factory repo → Settings → Secrets and variables → Actions → **New secret** `FACTORY_GH_TOKEN`.

This is a GitHub token only. **No model/AI credentials go into GitHub, ever.**

## 7. Configure the factory
Edit `factory/factory.yml`:
- the shared defaults at the top: `humans`, `allowed_authors` (your three GitHub logins), and the routing rules if you want to change them;
- one entry under `products:` for this product — paste the snippet `bootstrap-github.sh` printed (name, repo, project owner, project number).

Commit and push. Every worker picks the change up on its next start. See [docs/01 · One board per product](../docs/01-architecture.md#one-board-per-product).

## 8. Check
```bash
python3 factory/bin/factory.py status
```
You should see each product with every column at 0 items. Then continue with [02 · Worker machine](02-worker-machine-setup.md).
