# ChatGPT Local Workspace

This folder is a working area for the ChatGPT desktop app and Codex. It includes
persistent folder instructions, project settings for Codex, and a document skill,
`billing-to-invoice`. That skill reads a billing document and produces a DOCX
invoice with the client's name omitted by the agent and checked during user
confirmation.

It also includes a separate `read-google-calendar` skill for local ICS exports
and batch DOCX invoice generation. The original document-billing workflow is
unchanged; its no-client-name and confirmation requirements still apply.

The setup is intentionally generic. The invoice fields live in one file so you can
refine them once the real values are known.

## What's here

```text
ChatGPTLocal/
├── AGENTS.md                         # Persistent instructions for this folder
├── .codex/
│   └── config.toml                   # Codex project settings (approvals, sandbox)
├── .agents/
│   └── skills/
│       ├── billing-to-invoice/       # Existing document workflow
│       │   ├── SKILL.md              # Steps the agent follows
│       │   ├── agents/openai.yaml    # Display details and invocation policy
│       │   ├── references/fields.json  # Allow-list of extracted fields
│       │   └── scripts/
│       │       ├── extract_text.py   # PDF/DOCX → plain text
│       │       └── build_invoice.py  # Validated values → DOCX invoice
│       └── read-google-calendar/     # Calendar workflow
│           ├── SKILL.md
│           └── agents/openai.yaml
├── Scripts/                          # Local calendar and invoice engine
├── tests/                            # Synthetic calendar/invoice tests
├── Templates/                        # Calendar invoice templates
├── clients.json                      # Calendar client/rate/template configuration
├── Data/                             # Private ICS exports (git-ignored)
├── CalendarData/                     # Private processing history (git-ignored)
├── Invoices/                         # Private calendar invoices (git-ignored)
├── input/                            # Put billing documents here (contents git-ignored)
├── output/                           # Generated invoices (contents git-ignored)
├── pyproject.toml                    # Document and calendar dependencies
└── uv.lock                           # Exact resolved dependency versions
```

| Item | What it does |
| --- | --- |
| `AGENTS.md` | Read automatically at the start of every Codex session in this folder. It sets the privacy rules, the folder layout, and working agreements such as "ask before installing packages" and "never modify files in `input/`". |
| `.codex/config.toml` | Project settings for Codex: ask before stepping outside the sandbox, and write only inside this workspace. **Codex loads it only after you trust the project.** Instructions belong in `AGENTS.md`; Codex doesn't read instruction files from `.codex/`. |
| `billing-to-invoice` skill | The reusable workflow: extract values, check them, confirm them with you, then generate the invoice. |
| `fields.json` | The single list of fields that are allowed. The invoice script rejects any other key, including `client_name`. Names embedded in allowed address strings still require agent and user review. |
| `read-google-calendar` skill | Reads local ICS exports and creates tracked calendar invoice batches. It uses configured client names or explicit General-job customer fields; the document skill remains name-free. |

## One-time setup

Use Python 3.11 or later and [uv](https://docs.astral.sh/uv/getting-started/installation/),
the same dependency manager as the Calendar repository. Ask before installing
packages. Each repository maintains its own `pyproject.toml`, `uv.lock`, and `.venv`;
do not copy or share virtual environments. `requirements.txt` is no longer used.

Install uv on Windows with `winget install --id=astral-sh.uv -e`, or use the
official installation instructions linked above. On macOS, `brew install uv`
is an option if Homebrew is already installed. No PowerShell is needed on macOS.

From the repository root, on either operating system:

```powershell
uv sync --locked
```

PDF reading uses PyMuPDF; DOCX reading and writing use python-docx. Scanned PDFs
with no text layer need OCR first; the extract script tells you when that happens.
Calendar parsing uses `icalendar`, `recurring-ical-events`, and `tzdata`.
`uv sync --locked` creates this repository's `.venv` using its own lockfile.
Run helpers with `uv run python`; no environment activation is needed, and
packages are not installed globally. Use `uv add` and `uv lock` when changing
dependencies, and commit this repository's manifest and lockfile together.

This repository currently uses the user-approved public Tsinghua PyPI mirror
configured in `pyproject.toml`, because the standard PyPI download host failed
TLS connections during setup. Certificate verification remains enabled.
Calendar keeps its own package-source configuration and lockfile. To return to
standard PyPI after access is restored, remove the mirror index configuration
and regenerate this repository's lockfile with `uv lock` before syncing.

## Calendar reads and batch invoices with Codex

Open `ChatGPTLocal` as the primary project folder and invoke
`$read-google-calendar` in Codex, or select **Read calendar and create invoices**
in the app's skill picker. For example:

```text
$read-google-calendar Read my calendar from 2026-12-01 through 2026-12-08 and create invoices for all valid pending jobs.
```

The skill uses the same local Python engine as the Calendar workspace, with no
Copilot dependency. It creates invoices unless you explicitly request read-only
operation. The direct CLI creates invoices only with `--create-invoices`:

```powershell
uv run python -m Scripts.calendar_reader read --start 2026-12-01 --end 2026-12-08
uv run python -m Scripts.calendar_reader read --start 2026-12-01 --end 2026-12-08 --create-invoices
uv run python -m Scripts.calendar_reader read --ics-file "Data\calendar.ics" --start 2026-12-01 --create-invoices
```

Run from the repository root. On macOS, use the same `uv run python` prefix and
native paths such as `Data/calendar.ics`. An end date includes the whole day in the selected calendar
time zone. Without an end date, the read stops at the current instant.

`Data/` holds private exports. If it contains more than one ICS file, select one
explicitly. Google edits require a fresh manual export; this is not a live
connection. `CalendarData/events.json` preserves event identities and processing
history, and `Invoices/` holds generated DOCX files. All three directories and
ICS files are Git-ignored. Templates are in `Templates/`, and `clients.json`
configures JobCode, client name, rates, mileage allowance, and template path.
The supplied templates contain fictional issuer details. Keep personalized
copies under Git-ignored `Templates/private/` and select them in local configuration;
never publish real issuer details or the original source invoice documents.

### Required job details

Unlike document-based invoices, calendar invoices may include configured client
names or explicitly labeled General-job customer fields and be generated as a
requested batch without per-job confirmation.
Calendar job descriptions must provide JobCode, JobType, Hours, Location,
and Description; onsite jobs also require Mileage. JobId is optional but must
be nonempty when supplied. MCDHH alone requires RequestId, preserving leading
zeros. The title must contain `Billable:`, ignoring case. Location and Description
support multiple lines. Hours are finite and nonnegative, never inferred from
event duration. Optional OnSiteHours specifies the onsite portion of total
Hours for mixed work; use JobType: onsite, with 0 <= OnSiteHours <= Hours.
See [the per-code event format](Templates/CalendarEventFormat.md) and
[the calendar skill](.agents/skills/read-google-calendar/SKILL.md).
Copyable synthetic jobs for all five codes are in
[CalanderEventsExample.md](Templates/CalanderEventsExample.md).

For one-off customers, use `JobCode: General`, not `JobId: General`. Keep an
optional individual job reference in JobId and add both customer labels:

```text
JobCode: General
JobId: EXAMPLE-001
JobType: remote
Hours: 2
Location: Remote
Description: Provide remote setup assistance.
CustomerName: Example Company
CustomerAddress: 100 Example Lane
Suite 2
Sampletown, MA 00000
```

CustomerName must be nonempty. The CustomerAddress label is required, but its
value may be blank. A supplied address continues until the next recognized
label and is the customer's billing address, separate from the required job
Location. They are stored as customer_name and customer_address.
BU, MCDHH, DPC, and Harvard use configured institutional recipients, including
partial addresses without named personal contacts; they do not require these
customer fields. General groups separately by the exact billing name/address.
The document-based skill remains name-free.

### Invoice templates and client rates

| JobCode | Current Word template | Remote/hour | Onsite/hour |
| --- | --- | --- | --- |
| BU | `Templates/BUTemplateNew.docx` | $86 | $91 |
| MCDHH | `Templates/MCDHHTemplateNew.docx` | $79 | $84 |
| DPC | `Templates/DPCTemplateNew.docx` | $79 | $84 |
| Harvard | `Templates/HarvardTemplateNew.docx` | $115 | $120 |
| General | `Templates/GeneralTemplateNew.docx` | $79 | $84 |

`BaseTemplateNew.docx` is the shared synthetic layout. Rates and assumptions
are independently configured in clients.json and explained in the event guide;
never infer rates from job text. The user-directed base-plus-$5 assumption is
not proof that every remote/onsite rate was observed in an original invoice.
DPC/MCDHH bill $0.70/mile plus miles/50*$39.50 travel time. General bills mileage
without travel time. BU/Harvard allowances are unconfirmed: positive mileage
fails explicitly until configured. Use Decimal arithmetic and round only each
final invoice total half up to cents.

All supplied clients use InvoiceMode: period. Generate one invoice per code
over the requested date span, with General separated by billing recipient.
Only unprocessed jobs overlapping the span are invoiced. Spans may cross months;
cached jobs outside the span remain pending. Previously processed overlaps are
reported as skipped, never rebilled. Invalid billable jobs block their code;
partial reads, unidentified billable jobs, and discovery --query prevent safe
consolidation. Explicit legacy InvoiceMode: job retains single-job behavior,
including JobId filenames and cached retries outside the discovery span.

Named-client files use `Invoices/[JobCode]_[MMDDYYYY start]_[MMDDYYYY end].docx`.
General uses `Invoices/General_[client initials]_[MMDDYYYY invoice date].docx`,
with one date and the full billing span inside the document. Invoice date is
the span's final included day. Leave `[ENTER INVOICE NUMBER]` and
`[ENTER INVOICE DESCRIPTION]` in the intro table for manual entry in Word;
the latter is independent of job descriptions.
Assignment rows print dates only, with no Time column. The bottom table shows
total remote and/or onsite hours at each current rate, with one row per applicable
type. Miles, Mileage, and Travel use separate lines in reimbursement cells.

Only a verified save marks the entire group's jobs processed under the tracker
lock. Existing invoice files are never overwritten; conflicts remain pending
for review. Matching General initials/date filenames also cause explicit conflicts.
Recover a failed tracker save by retrying the same span and configuration;
saved membership blocks duplicate billing through a different span.
A read-only run still updates the tracker but creates no invoices.
Neither workflow sends invoices or modifies Google.

For a routine successful calendar invoice run, the expected agent response
identifies the local file, combined total across customers, and remaining work:

```text
Created: Invoices\BU_12012026_12072026.docx
Total invoiced: $172.00
Remaining valid pending jobs: 0
```

Actual paths come from the helper. Recovered files are labeled `Recovered:`;
multiple invoices include the total count and every created/recovered path.
The helper's top-level `invoice_total` sums finalized, individually rounded
invoice totals including reimbursements; skipped and failed invoices are excluded.
Each invoice also provides its own `invoice_total`, as a two-decimal string.
Zero invoices and a $0.00 total are reported explicitly. Errors, validation warnings,
transition notifications, and nonzero already_processed_count are always included. Routine success
responses omit delivery-status disclaimers; read details are included for
read-only runs or when requested.

The calendar engine, client configuration, synthetic templates, and offline
tests are synchronized with the Calendar application. Codex retains its own
skills, document-billing workflow, dependency manifest, lockfile, and environment.
Private exports, trackers, and generated invoices are not synchronized.
Use one workspace for actual billing, not both, or their independent processing
histories can diverge and produce duplicate invoices.

Offline development checks (synthetic data only):

```powershell
uv run python -m unittest discover -s tests -v
uv run python -m Scripts.calendar_reader --help
uv run python -m Scripts.calendar_reader read --help
```

For the complete calendar command reference, date boundaries, validation rules,
and Codex examples, see [TECHNICAL_README.md](TECHNICAL_README.md).

## Using the document-billing skill

1. Copy a billing document (`.pdf` or `.docx`) into `input/`.
2. Open this folder as the **primary** folder of a project in the ChatGPT app,
   and choose Codex in the composer.
3. Ask for it in any of these ways:
   - **ChatGPT app:** type `@`, pick **Billing to invoice**, and name the file.
   - **Codex CLI or IDE:** type `$billing-to-invoice`, or run `/skills` and pick it.
   - **Plain request:** "Create an invoice from `input/march-bill.pdf`." Codex
     can pick the skill on its own because the request matches its description.
4. The agent shows you the extracted address, date, time, and duration. Confirm
   them or correct them.
5. The invoice is saved as `output/invoice-<number>.docx`.

You can also run the scripts yourself:

```powershell
uv run python .agents\skills\billing-to-invoice\scripts\extract_text.py input\bill.pdf
uv run python .agents\skills\billing-to-invoice\scripts\build_invoice.py output\bill.values.json --validate-only
uv run python .agents\skills\billing-to-invoice\scripts\build_invoice.py output\bill.values.json --invoice-number INV-001
```

An example values file:

```json
{
  "address_line1": "123 Main Street",
  "city": "Seattle",
  "region": "WA",
  "postal_code": "98101",
  "service_date": "2026-03-03",
  "start_time": "09:15",
  "end_time": "11:45"
}
```

Duration is calculated from the start and end times when the document doesn't
state it. If the document states a duration that disagrees with the times, the
script stops and asks you which is right.

## How the client name stays out of document-based invoices

- **Allow-list, not block-list.** Only the keys in `fields.json` can reach the
  invoice. Anything else is rejected with an error.
- **Instructions in two places.** `AGENTS.md` and `SKILL.md` both tell the agent
  never to extract or repeat names, including "Attn:" and "c/o" lines.
- **No raw text in chat.** The agent summarizes only the allowed values.
- **Local data stays local.** `input/` and `output/` are git-ignored.

The model reads the full document text to find the address and dates, so it does
*see* the name. The script enforces allowed field names and types, not the
meaning of address strings: a name or "Attn:"/"c/o" line placed inside an allowed
address field is not automatically rejected. Name exclusion therefore depends
on the agent following the skill and the user checking the proposed values
before generation; it is not a guaranteed automatic redaction system.

## Refining the invoice later

- **Add, remove, or relabel a field:** edit `references/fields.json`.
- **Show a new field on the invoice:** add it to `build_docx()` in `build_invoice.py`.
- **Add a logo, payment terms, or line items:** extend `build_docx()`. To keep a
  branded layout, load a `.docx` template from an `assets/` folder in the skill
  instead of starting from a blank document.

## Why skills instead of slash commands

You asked for reusable slash-command workflows. Codex used to support custom
prompts (Markdown files in `~/.codex/prompts/`, run as `/prompts:name`). That
feature is **deprecated**. Custom prompts were also global only, so a repository
couldn't share them. Skills replace them:

- A skill can live in the repository, so it travels with the project.
- A skill can bundle scripts and reference files, not just a prompt.
- You still run a skill on demand (`@` in the app, `$name` or `/skills` in Codex).
  Codex can also choose a skill on its own when your request matches its description.

---

## How reusable skills work in the ChatGPT app

**What a skill is.** A skill is a folder with a `SKILL.md` file. The file starts
with a `name` and a `description`, followed by instructions. A skill can also
include `scripts/`, `references/`, `assets/`, and an optional
`agents/openai.yaml` for display details and invocation policy. Skills follow the
open [Agent Skills](https://agentskills.io) format, so the same folder works in
the ChatGPT desktop app, the Codex CLI, and the IDE extension.

**How they load.** Codex starts with only each skill's name and description. It
reads the full `SKILL.md`, and any scripts or references, only when it uses
that skill. Many skills can be installed without filling up the context, but the
description has to say clearly *when* to use the skill.

**How they run.**

- **Explicitly:** type `@` in the ChatGPT app, or `$skill-name` or `/skills` in
  Codex, and pick the skill.
- **Implicitly:** Codex picks a skill when your request matches its description.
  To require explicit selection, set `policy.allow_implicit_invocation: false` in
  `agents/openai.yaml`.
- The app's **Skills** view lists the skills available across your projects.

**Where Codex looks.** For a project, the app reads `AGENTS.md`, skills, and
`.codex/config.toml` from the **primary** folder only. Other attached folders
are available to work in, but their skills and instructions aren't loaded.
Codex picks up skill changes automatically. If a change doesn't show up, restart
the app.

### Is there a global location?

Yes. Each kind of setting has a global home that applies in every folder:

| What | Global location (this computer) | Repository location | Notes |
| --- | --- | --- | --- |
| Skills | `~/.agents/skills/` → `C:\Users\grecoe\.agents\skills\` | `.agents/skills/` | The global folder already exists and contains `microsoft-foundry`. |
| Instructions | `~/.codex/AGENTS.md` (or `AGENTS.override.md`) | `AGENTS.md` at the root or in subfolders | Global instructions come first; files closer to your working folder come later and take priority. The combined limit is 32 KiB by default. |
| Settings | `~/.codex/config.toml` | `.codex/config.toml` | Project settings override global settings and load only for trusted projects. |

Codex looks for skills in `.agents/skills` in every folder from your working
folder up to the repository root, then in your user folder, then in
admin-managed folders, then in the skills built into Codex (such as
`skill-creator` and `skill-installer`). `CODEX_HOME` changes where `~/.codex`
points.

**Which location to use:**

- **Only this project needs it:** keep it in `.agents/skills/` here, as with
  `billing-to-invoice`.
- **You want it in every folder:** copy or move the skill folder into
  `C:\Users\grecoe\.agents\skills\`.
- **You want to share it, or use it in ChatGPT Chat and Work on the web or phone:**
  package it as a **plugin**. Standalone skills work in the desktop app, CLI, and
  IDE. Skills inside a plugin are also available in ChatGPT Chat and Work on the
  web, desktop, and mobile.

To turn off a skill without deleting it, add a `[[skills.config]]` entry in
`~/.codex/config.toml`.

Sources: OpenAI documentation on [AGENTS.md](https://learn.chatgpt.com/docs/agent-configuration/agents-md),
[skills](https://learn.chatgpt.com/docs/build-skills),
[configuration](https://learn.chatgpt.com/docs/config-file/config-basic), and
[custom prompts (deprecated)](https://learn.chatgpt.com/docs/custom-prompts).
Check these pages when you upgrade, because the app is changing quickly.
