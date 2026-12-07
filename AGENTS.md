# AGENTS.md

Persistent instructions for ChatGPT and Codex when they work in this folder.

## Purpose

This workspace turns billing documents into invoices and holds reusable
skills for document tasks. Keep the setup simple and generic; field
definitions will be refined over time.

## Layout

- `input/` holds billing documents (PDF or DOCX). Treat these as read-only originals.
- `output/` holds generated invoices and intermediate `*.values.json` files.
- `.agents/skills/` holds the reusable skills for this folder. Start with
  `billing-to-invoice`.
- `.codex/config.toml` holds project settings for Codex.

The contents of `input/` and `output/` are git-ignored because they contain client data.

## Privacy rules

- Never extract, store, or repeat a client's name (person or organization),
  including "Attn:" and "c/o" lines.
- Addresses, dates, times, and durations are fine to extract.
- Don't paste raw document text into the conversation. Summarize only the values you need.
- Never commit anything from `input/` or `output/`.

## Working agreements

- Ask before installing packages. Python dependencies are listed in `requirements.txt`.
- Never modify, rename, or delete files in `input/`.
- Never overwrite an existing invoice unless the user asks you to.
- Show extracted values to the user and get confirmation before generating an invoice.
- If a value is missing or unclear, leave it out and say so. Don't guess.

## Common tasks

- **Create an invoice from a billing document:** use the `billing-to-invoice` skill.
- **Change the invoice fields:** edit
  `.agents/skills/billing-to-invoice/references/fields.json`, then update the
  layout in `scripts/build_invoice.py` if a new field must appear on the invoice.
