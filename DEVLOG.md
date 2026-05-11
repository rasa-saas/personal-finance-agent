# Personal Finance Agent — Rasa Dogfooding Log

**Context:** Building a personal finance assistant (expense logging, analytics, multilingual EN/SR) on Rasa Pro 3.16.5 using CALM. This log captures the Rasa developer experience — what worked, what didn't, and where the friction was.

---

## Setup & Installation

**Smooth.** `pip install rasa-pro` into a fresh venv, added `OPENAI_API_KEY`, ran `rasa train` and `rasa inspect --nextgen`. First conversation working within minutes.

The Rasa MCP tooling was already visible and the inspector UI is genuinely good for rapid iteration.

---

## CALM Flows — General Experience

**Positive:** The flow YAML format is intuitive. `collect:` steps with natural-language `description:` fields that guide the LLM are a great DX — it feels like writing prompts, not wiring up intent classifiers. The LLM extracts slots directly from messy user input ("potrošio sam 3650 dinara na dostavu juče" → amount=3650, currency=rsd, category=food, date=yesterday) without any training data.

**Positive:** `ask_before_filling: false` on collect steps is powerful. Lets you build flows that silently fill slots from context and only ask when genuinely missing.

**Friction — `next:` after `collect:` with branches:** The indentation and scoping rules for `next:` inside a `collect:` step with conditional branches (`if/then/else`) are not obvious. When `next:` lives inside `collect:` vs. at the top level behaves differently and the error messages when you get it wrong don't point to the nesting issue.

**Friction — `input: []` required even for no-arg tools:** When calling an MCP tool that takes no parameters, the `mapping:` block still requires `input: []`. Omitting it gives a schema validation error (`'input' is a required property`) with no hint that an empty list is the fix.

```yaml
# This fails silently:
mapping:
  output: ...

# This works:
mapping:
  input: []
  output: ...
```

---

## MCP Integration (Beta)

**Positive:** The `call:` step in flows is a genuinely elegant way to connect to external tools. The input/output mapping to slots is clean and readable.

**Positive:** The beta warning on startup ("An MCP tool is being called in at least one of the flows") is a good signal.

**Friction — MCP server registration is inert without a flow:** Adding a server to `endpoints.yml` under `mcp_servers` does nothing observable. There's no way to verify the server is reachable at startup, no health check, no warning if it's down. The first sign of a problem is a runtime error mid-conversation. A startup connectivity check (even optional) would help a lot.

**Friction — MCP session errors are silent in the flow:** When the MCP server was unreachable, the `call:` step triggered `pattern_internal_error` rather than surfacing the connectivity error in the flow's error branch. The `if: slots.has_save_error` condition didn't catch it — the error happened before the tool returned a structured result. This meant the error-handling path in the flow was bypassed and the bot gave a confusing "Expense logged: None" response.

**Friction — output slot path `result.structuredContent.result` is undocumented:** The path `result.structuredContent.result` to extract a field from an MCP tool's return value is not discoverable from the flow schema or the CALM docs. It took trial and error (and reading error traces) to learn the structure. The docs need an explicit worked example of the full `mapping.output` path for a Pydantic-typed tool response.

**Friction — MCP dependency conflict with Rasa Pro:** Installing `fastmcp` (for a custom local MCP server) into the Rasa venv broke Rasa's own `mcp` package version pin (`rasa-pro 3.16.5 requires mcp<1.24.0, fastmcp pulls mcp>=1.27`). The fix was a separate venv for the MCP server. This is a real footgun for developers who want to run a FastMCP server alongside Rasa — the error message (`mcp 1.27.1 is incompatible`) doesn't explain the workaround.

---

## Multilingual Support (EN + SR)

**Friction — `translation:` fields don't activate automatically in CALM:** The `translation: sr: "..."` key in domain responses exists in the schema, but Rasa has no automatic language detection in the CALM pipeline. Without a language detector, the conversation language never gets set to `sr` and the translated responses are never served. The translation infrastructure looks like it works but silently does nothing.

**Friction — `rephrase_all: False` default means English-only output:** With the default setting, responses that aren't explicitly marked for rephrasing are served as raw English templates. For a multilingual agent this means all responses come out in English regardless of the user's language. The fix — setting `rephrase_all: True` and adding a language rule to the rephraser prompt — works, but it's not obvious that the translation fields and the rephraser are completely separate mechanisms that don't interact.

**What eventually worked:**
1. `rephrase_all: True` in `endpoints.yml`
2. A prominent language rule at the top of the rephraser prompt, with explicit examples of Serbian words so the LLM can detect the language from conversation history

**Observation:** The `additional_languages` field in `config.yml` doesn't appear to do anything observable in CALM beyond documentation. It would be helpful to clarify what it actually enables.

---

## `EnterpriseSearchPolicy` & the `docs/` Folder

**Friction — training fails silently if `docs/` is empty:** The `EnterpriseSearchPolicy` is included in the default config. If the docs folder is empty (or you remove all FAQ documents), `rasa train` fails with:

```
Document source directory is empty: './docs'
```

This error message is clear enough, but the fix (comment out the policy) is non-obvious for new users who might not realize the policy is opt-in. The default config should either omit the policy or gate it on `docs/` being non-empty.

---

## `pattern_search` Override

After removing `EnterpriseSearchPolicy`, the `pattern_search` system flow still existed and triggered for knowledge-type questions. Since there was no search backend, it threw internal errors.

**Fix:** Overriding `data/system/patterns/pattern_search.yml` to return `utter_no_relevant_answer_found` directly.

**Observation:** The fact that system pattern flows can be overridden by placing a file at `data/system/patterns/` is a powerful escape hatch, but it's not documented prominently. Discoverable mainly by looking at the project scaffold structure.

---

## Rephraser (`ContextualResponseRephraser`)

**Positive:** When `rephrase_all: True` and a good prompt are in place, the rephraser genuinely improves conversational quality. Responses feel natural rather than template-like.

**Friction — custom prompt template path isn't validated:** If `prompt_template:` points to a nonexistent file, Rasa falls back silently to the default prompt with no warning at startup. A clear error or warning would catch typos early.

**Friction — prompt changes require inspector restart:** The rephraser prompt is loaded at startup. Changing `rephraser_demo_personality_prompt.jinja2` requires killing and restarting `rasa inspect`. There's no hot reload or `--watch` flag. During iterative prompt tuning this adds a lot of friction.

---

## Slot Types & LLM Extraction

**Positive:** `categorical` slots with a `description:` on the `collect:` step work extremely well. The LLM reliably maps Serbian phrases ("prošle nedelje" → `last_week`, "juče" → `yesterday`) to the correct categorical values with just a few example mappings in the description.

**Friction — `categorical` slot rejections are not always surfaced:** When the LLM extracts a value not in the categorical list, it sometimes silently sets the slot to `null` rather than triggering a rejection or re-ask. Debugging this required checking the tracker state rather than seeing a clear validation error.

**Observation:** `from_llm` slot mapping for `float` types works well — the LLM correctly extracts numeric values from messy input. No issues here.

---

## Inspector (`rasa inspect --nextgen`)

**Positive:** The nextgen inspector is excellent. The flow visualization, slot state panel, and conversation trace are all genuinely useful for debugging. This is one of the strongest parts of the developer experience.

**Friction — old model is loaded if `models/` has multiple files:** When retraining without specifying a model, the inspector sometimes loaded an older `.tar.gz` from `models/`. Rasa picks the latest by modification time, but this wasn't always reliable. Required explicitly killing the inspector and restarting.

**Friction — no `--watch` / auto-reload:** Workflow is: edit → `rasa train` (~10s) → kill inspector → restart inspector. The train step is fast enough, but having to manually restart the inspector every cycle adds friction. A `--watch` mode that detects new models and hot-reloads would significantly improve the inner loop.

---

## `rasa data validate`

**Positive:** Validation catches real errors. The YAML path in error messages (`in data/expenses/list_categories.yml:16`) is helpful.

**Friction — validate requires `--endpoints` to avoid false positives:** Running `rasa data validate` without `--endpoints endpoints.yml` produces warnings about missing model groups. The `--endpoints` flag requirement isn't obvious from the help text and the warnings look like real errors.

---

## LLM Observability

**Friction — the inspector has no native LLM metrics panel:** The inspector UI shows the conversation trace, flow state, active flows, and slot values — but nothing about the LLM calls happening underneath. There is no built-in view for:

- How long the command generator took vs. the rephraser
- How many tokens each turn consumed
- What the actual prompt looked like that was sent to the model
- Which turns were expensive or slow
- Whether a cheaper model would have produced the same result

During the entire development process, the model choice (`gpt-5.1-2025-11-13` in `endpoints.yml`) was essentially a guess. There was no in-inspector feedback to validate it — no way to see if the rephraser was adding 2 seconds of latency, no token counter to know if a complex analytics turn was burning 3× more tokens than a simple greeting.

The agent uses the same model group for both the command generator (needs high accuracy for slot extraction) and the rephraser (could likely use a faster/cheaper model). Without any native metrics, there's no data to justify splitting them.

**Workaround:** Rasa Pro has a Langfuse integration (added in 3.15) that traces every LLM call with latency, tokens, and cost. It works, but it's an external tool requiring a separate account, extra `pip install`, and config in `endpoints.yml`. For the inner dev loop — "is my agent fast enough, which model should I use?" — this is a significant gap compared to having a simple metrics tab in the inspector itself.

**What would help:** An LLM tab in the inspector showing, per conversation turn: model called, latency, token counts, and the rendered prompt. Even read-only and approximate would be far better than nothing.

---

## Summary: Key DX Issues to Address

| # | Issue | Severity | Area |
|---|---|---|---|
| 1 | `translation:` fields silently do nothing in CALM without language detection | High | Multilingual |
| 2 | `rephrase_all: False` default breaks multilingual rephraser use case | High | Rephraser |
| 3 | MCP server not health-checked at startup; connectivity errors bypass flow error handling | High | MCP |
| 4 | `result.structuredContent.result` output path is undocumented | Medium | MCP |
| 5 | `input: []` required for zero-arg MCP tools — not in docs or error message | Medium | MCP |
| 6 | `fastmcp` / `rasa-pro` `mcp` version conflict with no guidance | Medium | Dependencies |
| 7 | `EnterpriseSearchPolicy` in default config fails on empty `docs/` | Medium | Config |
| 8 | No inspector hot-reload when a new model is trained | Low | DX / Tooling |
| 9 | Rephraser prompt changes require full inspector restart | Low | DX / Tooling |
| 10 | `additional_languages` in `config.yml` — unclear what it actually enables in CALM | Low | Docs |
| 11 | Inspector has no native LLM metrics panel — latency, tokens, cost, prompt are invisible during development | High | Inspector / DX |
