# Technical command guide

Run the calendar reader directly from a terminal, or ask Codex to run the same
Python helper. Both paths use the same ICS file, validation rules, and private
tracker. AI is optional; it does not replace the job-validation logic.

For installation and exporting your calendar, see [README.md](README.md).

## Choose how to run

| | Without AI | With Codex |
| --- | --- | --- |
| Where you type | PowerShell on Windows or Terminal on macOS | Open this workspace in Codex, then type the skill request |
| Input | Python command with explicit dates and options | Natural-language request with dates and, optionally, a file |
| Execution | Local Python helper | Codex invokes the local Python helper |
| Output | JSON and an exit code | A summary of the helper's results and errors |
| Account/network | No AI account; reads can run offline after setup | Codex requires its own access/sign-in and an AI connection |
| Privacy | Calendar processing stays local; no model is involved | Prompts and tool output, including event details, may be processed by the configured AI provider |

Neither path needs Google OAuth, a Google Cloud project, or a Calendar MCP server.
The helper does not contact Google. Using Codex is **not** an assurance that
event details remain entirely on your machine. Use the direct commands when
you want to avoid sending calendar content to an AI service.

## 1. Prepare the workspace

Install uv and your chosen Python version using the main README. Codex is only
needed for the AI-assisted path. Ask before installing or restoring packages.
Keep this repository's own manifest, lockfile, and environment; never copy
them from another workspace.

**Windows: PowerShell**

```powershell
Set-Location C:\gitrepogrecoe\ChatGPTLocal
uv python install 3.13
uv sync --locked --python 3.13
```

**macOS: Terminal**

```sh
cd "$HOME/gitrepogrecoe/ChatGPTLocal"
uv python install 3.13
uv sync --locked --python 3.13
```

Adjust the workspace path if necessary. Do not copy `.venv` between Windows and
macOS; create it with `uv sync` on each machine.

Export the selected Google calendar, extract any ZIP, and place the `.ics` file
under `Data`, including any personal subfolder. If exactly one ICS file exists
there, no file argument is needed. If several exist, explicitly select one.
The helper never guesses which file is newest.

The Python helpers live under `Scripts`. Run them as modules from the workspace
root, not from inside `Scripts`; this invocation works on Windows and macOS.
`Data`, `CalendarData`, `Invoices`, `Templates`, and `clients.json` stay at the root.

Every example below assumes you are in the workspace root. Commands containing
`Data\calendar.ics` or `Data/calendar.ics` are examples: replace that argument
with your actual export path.

## Calendar event format

Put `Billable:` anywhere in the Google Calendar event's **title** to make it a
billable candidate. The match is case-insensitive. Put the job fields below
in the event's **description** box, one labeled value per field, then export
the calendar.

**Example title**

```text
Billable: Equipment setup
```

**General Job: Event Description Remote**
```text
JobCode: General
JobId: ABCDE
JobType: Remote
Mileage: 0
Hours: 2
Description: Install and configure equipment.
Location: 225 Main Street
North Reading MA 98564
CustomerName: Freds Apothecary
CustomerAddress: 2345 West Main Street
Londonderry NH 60124
```

**Onsite job: event description**

```text
JobId: BU-2026-001
JobCode: BU
JobType: onsite
Hours: 2.5
Mileage: 12.5
Location: Example Office
123 Example Avenue
Sampletown, MA 00000
Description: Install and configure equipment.
```

**Remote job: event description**

```text
JobId: BU-2026-002
JobCode: BU
JobType: remote
Hours: 1.5
Location: Remote
Description: Provide remote setup assistance.
```

| Description label | Required value |
| --- | --- |
| `JobId:` | Optional nonempty personal job reference; stored as `job_id` |
| `JobCode:` | Exact client code: `BU`, `MCDHH`, `DPC`, `Harvard`, or `General` |
| `RequestId:` | Required nonempty vendor request reference for MCDHH only |
| `JobType:` | `remote` or `onsite`, ignoring case |
| `Location:` | Required nonempty string for both job types; can contain multiple address lines |
| `Hours:` | Finite, nonnegative number; zero and decimals are accepted |
| `Mileage:` | Finite, nonnegative number for onsite jobs; optional and ignored for remote jobs |
| `OnSiteHours:` | Optional onsite portion of Hours; use onsite type for mixed work; must be between zero and Hours |
| `Description:` | Nonempty job summary; can continue across multiple lines until the next recognized label |
| `CustomerName:` | Required nonempty customer/company name for General |
| `CustomerAddress:` | Required label for General; may be blank or a multiline billing address, separate from Location |

Labels are case-insensitive, and surrounding whitespace is trimmed. Empty or
whitespace-only required values and duplicate labels are invalid, except
`CustomerAddress:` may be blank. Negative numbers,
`NaN`, and infinity are invalid for hours and applicable mileage.
`Hours` is the explicit billable duration, **not** the event's scheduled length.
`Description:` is a label inside the description box, not a separate Google
Calendar field.

`Location:` also belongs inside the description box, not Google's built-in
Location field. Its address lines continue until another recognized label.
For a remote job, enter a meaningful value such as `Remote`.

`JobId` is your own job reference, separate from the employer's `JobCode` and
the calendar's UID/recurring-occurrence identity. It stays a string, including
leading zeros, and does not replace the event's stable tracking identity.
With invoicing enabled, JobCode must exactly match an entry in `clients.json`.
Its JobName, rates, mileage allowance, and Template determine the invoice.
General uses the event's CustomerName instead. Its CustomerAddress
continues until the next recognized label. Use `JobCode: General`, not
`JobId: General`; JobId remains an optional individual job reference.
MCDHH instead requires RequestId, independently of any optional JobId.

A title marker alone is not enough. For example, MCDHH without `RequestId`
produces a validation error in the record's `comments` in
`CalendarData/events.json` and keeps it out of `pending_jobs`. Correct the
event, export again, and rerun to clear resolved errors. Existing unprocessed
records missing required job fields are rechecked before queuing, even outside the current
date range; completed records remain unchanged. Unmarked events are still
tracked and rechecked so they can become billable later.

## 2. Run without AI

Enter these commands directly in PowerShell or macOS Terminal, **not** at a
Codex prompt. The examples use `--locked --offline` so uv uses the prepared
environment without fetching packages. If dependencies are missing, complete
the setup in README first, asking before restoring packages.

### Read an inclusive date range

This command works in either shell when the single ICS file is under `Data`:

```text
uv run --locked --offline python -m Scripts.calendar_reader read --start 2026-12-01 --end 2026-12-07
```

The start is local midnight on December 1. The end includes all of December 7.
Dates use the export's time zone unless overridden.

### Read from a date through now

```text
uv run --locked --offline python -m Scripts.calendar_reader read --start 2026-12-01
```

Omitting `--end` means the current instant, not the end of today. To include a
whole final day, supply that day's date explicitly with `--end`.

### Select a particular export

**Windows**

```powershell
uv run --locked --offline python -m Scripts.calendar_reader read --ics-file "Data\calendar.ics" --start 2026-12-01 --end 2026-12-07
```

**macOS**

```sh
uv run --locked --offline python -m Scripts.calendar_reader read --ics-file "Data/calendar.ics" --start 2026-12-01 --end 2026-12-07
```

Absolute paths outside the workspace are also accepted. Quote paths containing
spaces. Reading another file does not create an independent tracker: this
workspace tracks only one calendar.

### Override the filtering time zone

```text
uv run --locked --offline python -m Scripts.calendar_reader read --start 2026-12-01 --end 2026-12-07 --time-zone "America/New_York"
```

### Read and create invoices

The commands above update the tracker but do not generate invoices. Add the
explicit flag to create DOCX files and complete successfully invoiced jobs:

```text
uv run --locked --offline python -m Scripts.calendar_reader read --start 2026-12-01 --end 2026-12-07 --create-invoices
```

All supplied clients use consolidated period billing. Files go to private,
Git-ignored `Invoices/[JobCode]_[MMDDYYYY start]_[MMDDYYYY end].docx`.
For example, BU jobs in this span share `Invoices/BU_12012026_12072026.docx`.
General uses `Invoices/General_[client initials]_[MMDDYYYY invoice date].docx`,
with one date and initials from CustomerName, for example
`General_ECS_12072026.docx`. Customers are still grouped separately by their
full billing details. Matching initials/date filenames cause invoice_conflict,
never automatic overwriting; the full billing span remains inside the document.
Only unprocessed jobs overlapping the requested span are included, even when
the span crosses months. Cached jobs outside it stay pending. Already processed
overlaps are reported and skipped. No automatic schedule or delivery is involved.
Invoice date is the final included day. Invoice number and invoice-level
description are left as `[ENTER INVOICE NUMBER]` and
`[ENTER INVOICE DESCRIPTION]` in the intro table for manual entry in Word,
independently of calendar job descriptions.

### Command reference

```text
uv run --locked --offline python -m Scripts.calendar_reader --help
uv run --locked --offline python -m Scripts.calendar_reader read --help
```

| Option | Meaning |
| --- | --- |
| `--start YYYY-MM-DD` | Required discovery start date, inclusive |
| `--end YYYY-MM-DD` | Optional discovery end date, inclusive; omitted means now |
| `--ics-file PATH` | Select an export; otherwise use the only ICS file under `Data` |
| `--time-zone IANA_ZONE` | Override the filtering time zone; default is the export's zone, or UTC |
| `--calendar-id LABEL` | Stable identity override, required for exports with no calendar name |
| `--query TEXT` | Optional case-insensitive substring in event titles/descriptions; narrows new discovery only |
| `--create-invoices` | Consolidate unprocessed jobs in the date span by code, then mark verified groups processed |

Use the default calendar identity unless an override is needed. If you choose a
`--calendar-id`, use the same label consistently from the first import onward.
Adding a different label later returns `tracker_calendar_mismatch`.

Normally omit `--query`. Filtering discovery to `Billable:` prevents initially
unmarked events from being recorded for later rechecks.

### Check the exit code

Immediately after running the reader, enter:

**PowerShell**

```powershell
$LASTEXITCODE
```

**macOS Terminal**

```sh
echo $?
```

Once the Python helper starts, its exit codes mean:

| Exit code | Meaning |
| --- | --- |
| `0` | Calendar read and tracker update succeeded. Some jobs may still have validation errors and be unqueued. |
| `1` | Runtime error, or `status=partial` because stored events could not be rechecked or invoices failed. Inspect the JSON. |
| `2` | Command-line usage error, such as a missing `--start`; usage guidance is not guaranteed to be JSON. |

uv installation, dependency, or Python-launch failures are separate from the
helper's JSON results.

## 3. Run with Codex

Open ChatGPTLocal as the primary project folder in the ChatGPT app, Codex CLI,
or Codex IDE extension, using your installed, signed-in Codex setup.

Review any workspace-trust and tool-approval requests before approving them.
You do not need to enable unrestricted tool access or add an MCP integration.

Then enter this **inside Codex**:

```text
$read-google-calendar Read my calendar from 2026-12-01 through today.
```

Or specify the exact date range:

```text
$read-google-calendar Read the ICS export under Data from 2026-12-01 through 2026-12-07.
```

For a specific file, name its actual path in your request:

```text
$read-google-calendar Read Data/calendar.ics from 2026-12-01 through 2026-12-07. Report the pending-job count and validation problems.
```

Codex uses the project skill at
[`.agents/skills/read-google-calendar/SKILL.md`](.agents/skills/read-google-calendar/SKILL.md).
The helper still reads a local export, despite the skill's historical name.
Codex interprets the request, supplies the command arguments, runs the helper,
and summarizes its actual output. The skill now adds `--create-invoices` by
default. To avoid invoice creation, explicitly ask:

```text
$read-google-calendar Read my calendar from 2026-12-01 through today, read only; do not create invoices.
```

The skill never refreshes the export or sends invoices. Requests to develop
or test the skill do not authorize running it on personal exports.

If the skill is missing, type `/skills` inside Codex and check that
`read-google-calendar` is available. Project skills are discovered under
`.agents/skills`. Confirm you opened ChatGPTLocal as the primary workspace rather than a
different repository. Use the direct Python commands if the skill is unavailable.

Other coding agents can read [AGENTS.md](AGENTS.md) and the skill instructions
and execute the same Python commands. Their skill-discovery and invocation
syntax may differ; do not assume Codex's skill invocation works in every agent.
The existing billing-to-invoice document workflow retains its name-exclusion
and per-document confirmation rules. Calendar application code is synchronized
with Calendar; private exports, processing history, invoices, and environments
remain independent. Use one workspace for actual billing to avoid duplicates.

## 4. Understand what a read does

A `read` is **not a dry run**: successful and partial reads update
`CalendarData/events.json`. The source ICS file remains unchanged. The tracker
is private and Git-ignored.

The date range controls **new discovery** and eligibility for period invoices,
not the entire returned pending queue.
Previously stored non-billable or invalid unprocessed jobs are rechecked even
outside the range. Every read returns all stored valid billable unprocessed
jobs as retries, regardless of date.

| JSON field | What to use it for |
| --- | --- |
| `status` | Distinguish `ok`, `partial`, and `error` |
| `source_file`, `time_zone` | Confirm the selected export and filtering zone |
| `discovered_event_count` | Occurrences matching the discovery interval and optional query |
| `count`, `events` | Successfully checked eligible event details, possibly outside the interval |
| `pending_job_count`, `pending_jobs` | Valid billable jobs still unprocessed, including failed invoice attempts |
| `invoices_requested` | Whether --create-invoices was supplied |
| `invoice_count`, `invoices` | Invoices finalized this run, with paths, included event_ids/job_count, and created/recovered status |
| `invoice_total` | Two-decimal string summing finalized invoice totals across customers, including reimbursements; excludes skipped/failed invoices. Each invoices entry also has its own invoice_total. |
| `already_processed_count`, `already_processed` | Previously invoiced overlapping jobs, reported but not rebilled |
| `invoice_errors` | Client lookup, template, billing-data, filename, or save failures |
| `notifications` | Newly billable jobs, corrected jobs, and validation problems |
| `recheck_errors` | Stored events canceled or absent from the selected export |
| `tracker_file`, `tracked_event_count` | Saved tracker location and total stored records |

Use `pending_jobs`, not `events`, as the remaining work queue. Neither list proves
that an invoice was generated: use `invoices` for verified successes.
Client names, rates, and Template paths are in `clients.json`. The file has no
`JobType`: that value comes from each calendar event.

The new templates share `Templates/BaseTemplateNew.docx`; clients.json selects
BU, MCDHH, DPC, Harvard, or General variants. MCDHH alone has a Request ID column.
The invoice header uses configured recipients for BU/MCDHH/DPC/Harvard, event billing
recipients for General, and fictional issuer details for privacy. Configured
recipient addresses replicate the partial blocks from the original invoices,
omitting Harvard's named personal contact.
Keep real issuer details in Git-ignored private template copies.
Windows and macOS Template path separators are accepted.
Mixed remote/onsite hours use the two configured rates; mileage and travel
reimbursements are shown separately. The job table records dates only, with
no Time column. The bottom table shows total hours at the current rate for
remote and onsite work separately: two rows when mixed, one otherwise.
Decimal arithmetic rounds only the
final group total to cents, half up. See the authoritative
[per-code event format and rate assumptions](Templates/CalendarEventFormat.md).

An invoice save is verified before processed, processed_at, and invoice_file
are recorded under the tracker lock. Invoice paths in the tracker are relative
to the workspace for portability. A crash or failed tracker save can leave a
completed DOCX with an unprocessed record: the next attempt recovers an identical
invoice bearing the same group identities without rewriting it. Retry the
same billing span/configuration for recovery. A different file
or colliding event identity produces invoice_conflict and stays unprocessed.
Never delete or overwrite a conflicting invoice automatically.
Atomic publication uses same-folder hard links; use a local filesystem that
supports them, such as NTFS or APFS.
Unreconciled saved invoices also block overlapping retries with different spans.
Invalid billable jobs block their code's group; partial reads, missing billable
codes, and discovery --query prevent safe consolidation. Late jobs sharing an
existing code/span filename require review, never an automatic overwrite.
Legacy InvoiceMode: job clients retain single-job behavior and JobId filenames.

Job fields and validation are documented in
[Required job details](README.md#required-job-details). `Hours` must come from
the event description, never its scheduled duration. Valid billable records
stay frozen and are retried from cache; completed records are never refreshed
or queued.

## 5. Correct problems and rerun

If a job has validation comments, correct its description in Google Calendar,
export again, replace or explicitly select the new ICS file, and rerun the same
command. Re-reading an old export cannot detect the correction.

| Result | Action |
| --- | --- |
| `ics_file_required` | Extract an ICS file or select one explicitly when several exist |
| `ics_read_failed` / `ics_invalid` | Check the file path and permissions, or obtain a fresh valid export |
| `calendar_id_required` | Supply a stable `--calendar-id` for a nameless export and keep using it |
| `tracker_calendar_mismatch` | Select the original calendar and identity label |
| `tracker_source_mismatch` | Preserve the former Google API tracker; migration must verify the different event IDs before merging |
| `tracker_busy` | Wait for the other read; do not delete the lock to bypass it |
| `tracker_invalid` / `tracker_failed` | Repair/restore the tracker or resolve storage/permission problems without discarding history |
| `status=partial` | Review `recheck_errors` and provide a fresh full export; absence does not prove deletion |
| `clients_invalid` / `client_not_found` | Repair clients.json or add the matching JobCode, with JobName, rates, mileage allowance, and Template |
| `invoice_template_invalid` | Fix the configured DOCX path or billing-table placeholders |
| `invoice_data_invalid` / `invoice_filename_invalid` | Correct invalid billing values or filename characters; values are never silently substituted |
| `invoice_write_failed` | Fix Invoices storage/permissions and hard-link support, then retry |
| `invoice_conflict` | Preserve the existing file for review; do not reset completion flags or invent a new filename |
| `invoice_period_incomplete` | Correct invalid events, resolve recheck errors, and omit --query |
| `invoice_recipient_conflict` | Correct inconsistent billing recipients or use separate client codes |

Do not delete `events.json`, edit completion flags, or remove protected records
to make a rerun succeed. Do not place raw JSON output or calendar exports in
tracked files or send them to public documentation MCPs.
Invoices and multiline addresses are private data too; keep `Invoices/` ignored.

## 6. Run development checks without AI

```text
uv run --locked --offline python -m unittest discover -s tests -v
uv run --locked --offline python -m compileall -q Scripts
```

These tests use synthetic calendars and temporary trackers, not personal exports.
They do not require Google access or an AI service. Windows and macOS use the
same Python commands; native macOS execution should be verified on the target Mac.
