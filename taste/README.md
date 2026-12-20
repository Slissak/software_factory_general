# Taste: how this factory's humans want software built

Short, topic-by-topic lists of things the humans have **already decided**. Every worker gets
these files with its prompt (see `load_prompt` in factory/bin/factory.py), so agents build the
way the humans would and stop asking questions that are answered here.

Rules for this folder:
- Only decided things. Each line says where it was decided (a person, an ADR, an issue).
  Agents and the operator never add their own opinions here.
- Product-specific decisions stay in that product's `docs/adr/`. This folder is for what
  carries over to every product.
- To add or change a line: the operator (Claude Code) proposes it from a lesson or a human
  answer, and a human approves it before it is committed.
- Keep each file short. If a line needs a paragraph, it belongs in a doc or an ADR.

What always needs a human, whatever these files say, is `human_gates` in factory/factory.yml.
