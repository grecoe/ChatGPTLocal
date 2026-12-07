---
name: billing-to-invoice
description: Read a billing document (PDF or DOCX), extract only the allow-listed values (client address, service date, start and end time, duration) without ever extracting the client name, and generate a DOCX invoice in output/. Use when the user asks to turn a bill, billing record, or service sheet into an invoice.
---

# Billing document to invoice

Turn one billing document into one DOCX invoice. The invoice shows the
Client Address, Date, Time and Duration. **It never contains the client's name.**

## Privacy rules (apply to every step)

- Extract only the keys in `references/fields.json`. That file is the allow-list.
- Never extract, write, or repeat the client name: no person, organization,
  "Attn:", or "c/o" lines. If an address line contains a name, drop that line.
- Don't paste the raw document text into the chat. Summarize only the
  allow-listed values.
- Don't save intermediate files outside `output/`.

## Steps

1. **Find the document.** Use the file the user names. If they don't name one, list
   `input/` and ask which file to use. Supported types are `.pdf` and `.docx`.
2. **Read the text.** From the repository root, run:

   ```bash
   python .agents/skills/billing-to-invoice/scripts/extract_text.py "input/<file>"
   ```

   Exit code 3 means a package is missing. Ask the user before running
   `pip install -r requirements.txt`. Exit code 4 means a scanned PDF with no
   text; tell the user, because it needs OCR first.
3. **Pick out the values.** Read `references/fields.json` and fill in only those keys:
   - Dates use `YYYY-MM-DD`. Times use 24-hour `HH:MM`.
   - Set `duration_minutes` only when the document states a duration. Otherwise
     give `start_time` and `end_time`, and the script calculates the duration.
   - Leave out any value you can't find. Don't guess.
4. **Write the values** to `output/<document-name>.values.json`, then validate them:

   ```bash
   python .agents/skills/billing-to-invoice/scripts/build_invoice.py output/<document-name>.values.json --validate-only
   ```

   Fix any error the script reports. If it rejects a key, remove that key; don't rename it.
5. **Confirm with the user.** Show the values in a short table and ask whether
   they're correct, and whether they want a specific invoice number.
6. **Generate the invoice** after the user confirms:

   ```bash
   python .agents/skills/billing-to-invoice/scripts/build_invoice.py output/<document-name>.values.json [--invoice-number INV-001]
   ```

   The script won't overwrite an existing invoice. Pass `--force` only if the
   user asks you to replace it.
7. **Report back** with the invoice path and the values used. Never modify
   or move the original billing document.
