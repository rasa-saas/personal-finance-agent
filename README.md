# Personal Finance Agent

A conversational personal finance assistant built with **Rasa Pro CALM** that helps you track spending and understand your finances through natural language.

## What it does

- **Expense logging**: Tell the agent what you spent and it records it — amount, category, date, and optional description
- **Spending analytics**: Ask for breakdowns by category, time period, or total spend
- **Multilingual**: Supports English and Serbian
- **Human handoff**: Can escalate to a human agent when needed

## Project structure

```
├── actions/         # Custom Python logic (expense storage, analytics)
├── data/            # CALM conversation flows
├── domain/          # Slots, responses, and actions
├── docs/            # Knowledge base documents
├── prompts/         # LLM rephraser personality prompt
├── tests/           # Unit and E2E tests
└── config.yml       # Rasa pipeline and language config
```

## Running locally

```bash
# Train
rasa train

# Validate
rasa data validate --endpoints endpoints.yml

# Inspect interactively
rasa inspect --nextgen

# Run E2E tests
rasa test e2e tests/e2e_test_cases
```
