# Google Ads Skill Stack — Setup

This is a Claude Code workspace that turns Claude into a senior Google Ads
account manager for one brand. It's built on three layers:

1. **`mcp/`** — connects Claude to your live Google Ads account (via the
   `google-ads-mcp` server in the parent project). No CSV exports, no manual
   pulls — Claude queries the account directly.
2. **`skills/`** — 10 specialist skills (search terms, quality score, PMax,
   RSA copy, negatives, structure, keyword research, competitors, reporting,
   metric investigation). Each is a senior specialist's checklist, not a
   generic prompt.
3. **`account-brief.md`** — the single file that makes this *your* account
   and not a generic one: target CPA, margins, conversion setup, brand rules,
   do-not-touch list. Every skill reads this first.

Plus two workflows that make it self-updating:

- **`/int`** — run once, when you first set this up (or onboard a new
  account). Interviews you, pulls the account structure, and fills in
  `account-brief.md`.
- **`/loop`** — run daily (manually, or on a schedule — see below). Pulls
  fresh performance data, runs the relevant skills, writes findings to
  `memory/`, and updates `account-brief.md` and even the skills themselves
  when it learns something durable about the account.

## Setup

1. **Get the MCP server running first.** See `../README.md`
   for the full Google Cloud + Google Ads API credential walkthrough. You
   need: a Google Cloud OAuth client, a Google Ads developer token, and a
   refresh token for the account you want to manage. There is no way around
   doing this step yourself — it's your Google identity, not something I can
   generate for you.

2. **Register the MCP server with Claude Code** (from this folder):
   ```bash
   claude mcp add google-ads -- /absolute/path/.venv/bin/google-ads-mcp
   ```

3. **Open this folder in Claude Code** and run:
   ```
   /int
   ```
   Answer the interview questions. This fills in `account-brief.md`.

4. **From then on, run `/loop`** whenever you want a fresh pass (see "Daily
   automation" below for making this run without you).

## The 5 jobs no skill can do

Being upfront about the ceiling here, so you don't get surprised:

1. **Nobody here approves spend changes for you.** Every skill produces
   recommendations and ready-to-paste changes — it does not enable
   auto-pilot budget or bid changes against your account. You review and
   approve, or explicitly tell Claude which changes are pre-approved and
   let `/loop` apply just those.
2. **It won't get your Google Ads OAuth credentials for you.** See above.
3. **It can't run without something waking it up.** "24/7 background" means
   a scheduler (cron, a server) invoking Claude Code on an interval — see
   below. Claude itself has no persistent process running on its own.
4. **It can't verify business facts it wasn't told.** Margins, real target
   CPA, seasonal calendar, which products are loss-leaders — that all comes
   from you via `/int` and edits to `account-brief.md`. Bad brief in, bad
   recommendations out.
5. **It doesn't replace a human eye on anything customer-facing** (ad copy,
   landing pages, brand voice) before it goes live. Treat `rsa-writer`
   output as drafts.

## Daily automation ("24/7 background")

Claude Code supports non-interactive/headless invocation (`claude -p
"<prompt>"`), which means you can put it on a cron job. On the machine
where this folder lives:

```bash
# crontab -e
0 7 * * * cd /path/to/google-ads-skills && claude -p "/loop" >> memory/loop.log 2>&1
```

This runs the loop every morning at 7am and appends to a log. Because the
loop writes its findings into `memory/` and `account-brief.md` (files, not
chat history), each run picks up where the last one left off — that's the
"self-evolving" part: durable, file-based memory rather than anything magic.

Check Claude Code's current docs for the exact headless-mode flags before
relying on this, since CLI options can change:
https://docs.claude.com/en/docs/claude-code/overview
