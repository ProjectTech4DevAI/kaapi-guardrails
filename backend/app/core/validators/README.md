# Validator Configuration Guide

This document describes the validator configuration model used in this codebase, including the currently supported validators from `backend/app/core/validators/validators.json`.

## Supported Validators

Current validator manifest:

- `uli_slur_match` (source: `local`)
- `pii_remover` (source: `local`)
- `gender_assumption_bias` (source: `local`)
- `ban_list` (source: `hub://guardrails/ban_list`)
- `llm_critic` (source: `hub://guardrails/llm_critic`) - https://guardrailsai.com/hub/validator/guardrails/llm_critic
- `topic_relevance` (source: `local`)
- `llamaguard_7b` (source: `hub://guardrails/llamaguard_7b`)
- `profanity_free` (source: `hub://guardrails/profanity_free`)
- `nsfw_text` (source: `hub://guardrails/nsfw_text`)
- `answer_relevance_custom_llm` (source: `local`)
- `content_safety` (source: `local`) - wraps `uli_slur_match` and a HuggingFace toxicity classifier (default `textdetox/bert-multilingual-toxicity-classifier`)

## Configuration Model

All validator config classes inherit from `BaseValidatorConfig` in `backend/app/core/validators/config/base_validator_config.py`.

Shared fields:

- `on_fail` (default: `fix`)
  - `fix`: return transformed/redacted output when validator provides a fix
  - `exception`: fail validation when validator fails (no safe replacement output)
  - `rephrase`: return a user-facing rephrase prompt plus validator error details

At the Validator Config API layer (`/guardrails/validators/configs`), configs also include:

- `type`
- `stage`: `input` or `output`
- `on_fail_action` (mapped to runtime `on_fail`)
- `is_enabled`

## Runtime vs Stored Config

There are two config shapes used in this project:

1. Stored validator config (Config CRUD APIs)

- includes `stage`, `on_fail_action`, scope metadata, etc.

2. Runtime guardrail config (POST `/guardrails/`)

- validator objects are normalized before execution
- internal metadata like `stage`, ids, timestamps are removed
- `on_fail_action` is converted to `on_fail`

## On-Fail Actions

This project supports three `on_fail` behaviors at runtime:

- `fix`

  - Uses a custom fix callable that delegates to the validator's `fix_value`.
  - If a validator returns `fix_value`, validation succeeds and API returns that transformed value as `safe_text`.
  - If the `fix_value` is empty (e.g. `profanity_free` has no programmatic fix), `safe_text` is `""` and the response `metadata` will include a `reason` field explaining which validator caused the empty output.
  - Typical outcome: redaction/anonymization/substitution without asking user to retry.
- `exception`

  - Uses Guardrails built-in exception flow (`OnFailAction.EXCEPTION`).
  - Validation fails without a fallback text; API returns failure (`success=false`) with error details.
  - Use when policy requires hard rejection instead of auto-correction.
- `rephrase`

  - Uses project custom handler `rephrase_query_on_fail`.
  - Returns: `"Please rephrase the query without unsafe content." + validator error message`.
  - API marks `rephrase_needed=true` when returned text starts with this prefix.
  - Useful when you want users to rewrite input instead of silently fixing it.

## How Recommendation Is Chosen

`stage` is always required in validator configuration (`input` or `output`).
The recommendation below is guidance on what to choose first, based on:

- where harm is most likely (`input`, `output`, or both),
- whether auto-fixes are acceptable for user experience,
- whether extra filtering at that stage creates too many false positives for the product flow.

## How These Recommendations Were Derived

These recommendations come from working with multiple NGOs to understand their GenAI WhatsApp bot use cases, reviewing real bot conversations/data, and then running a structured evaluation flow:

- NGO use-case discovery and conversation analysis:
  - Reviewed real conversational patterns, safety failure modes, and policy expectations across partner NGO workflows.
  - Identified practical risks to prioritize (harmful language, privacy leakage, bias, and deployment-specific banned terms).
- Curated validator-specific datasets:
  - Built evaluation and challenge datasets per validator from NGO use-case patterns and conversation analysis.
  - Included realistic multilingual/code-mixed and domain-specific examples that reflect actual bot usage contexts.
- Controlled experiments:
  - Compared validators and parameter settings across stages (`input` vs `output`).
  - Compared custom implementations against:
    - Guardrails Hub variants (prebuilt validators/packages from the Guardrails Hub ecosystem), where applicable.
    - Baseline alternatives (simpler/default checks used as reference points, such as minimal rule-based setups or prior/default configurations).
  - Tracked quality metrics (precision/recall/F1 where applicable) plus manual error review.
- Stress testing:
  - Used validator-specific stress-test datasets curated from NGO-inspired scenarios (adversarial phrasing, spelling variants, code-mixed text, and context-ambiguous examples).
  - Focused on false-positive/false-negative behavior and user-facing impact.
- Deployment-oriented tuning:
  - Converted findings into stage recommendations and default parameter guidance.
  - Prioritized NGO safety goals: reduce harmful content and privacy leakage while preserving usability.

## Validator Details

### 1) Lexical Slur Validator (`uli_slur_match`)

Code:

- Config: `backend/app/core/validators/config/lexical_slur_safety_validator_config.py`
- Runtime validator: `backend/app/core/validators/lexical_slur.py`
- Data file: `backend/app/core/validators/utils/files/curated_slurlist_hi_en.csv`

What it does:

- Detects lexical slurs using list-based matching.
- Normalizes text (emoji removal, encoding fix, unicode normalization, lowercase, whitespace normalization).
- Redacts detected slurs with `[REDACTED_SLUR]` when `on_fail=fix`.

Why this is used:

- Helps mitigate toxic/abusive language in user inputs and model outputs.
- Evaluation and stress tests showed this is effective for multilingual abusive-content filtering in NGO-style conversational flows.

Recommendation:

- `input` and `output`
  - Why `input`: catches abusive wording before it reaches prompt construction, logging, or downstream tools.
  - Why `output`: catches toxic generations that can still appear even with safe input.

Parameters / customization:

- `languages: list[str]` (default: `['en', 'hi']`)
- `severity: 'low' | 'medium' | 'high' | 'all'` (default: `'all'`)
- `on_fail`

Notes / limitations:

- Lexical matching can produce false positives in domain-specific contexts.
- Severity filtering is dependent on source slur list labels.
- Rules-based approach may miss semantic toxicity without explicit lexical matches.

Evidence and evaluation:

- Dataset reference: `https://www.kaggle.com/c/multilingualabusivecomment/data`
- Label convention used in that dataset:
  - `1` = abusive comment
  - `0` = non-abusive comment
- Experiments highlighted acronym/context ambiguity (example: terms abusive in one context but neutral in another), so deployment-specific filtering is required.

### 2) PII Remover Validator (`pii_remover`)

Code:

- Config: `backend/app/core/validators/config/pii_remover_safety_validator_config.py`
- Runtime validator: `backend/app/core/validators/pii_remover.py`

What it does:

- Detects and anonymizes personally identifiable information using Presidio.
- Returns redacted text when PII is found and `on_fail=fix`.

Why this is used:

- Privacy is a primary safety requirement in NGO deployments.
- Evaluation runs for this project showed clear risk of personal-data leakage/retention in conversational workflows without PII masking.

Recommendation:

- `input` and `output`
  - Why `input`: prevents storing or processing raw user PII in logs/services.
  - Why `output`: prevents model-generated leakage of names, numbers, or identifiers.

Parameters / customization:

- `entity_types: list[PIIEntityType]` (default: all pattern-based types; NER-based `PERSON`, `LOCATION`, `NRP` are opt-in). Unknown values are rejected.
- `threshold: float` (default: `0.5` for spaCy, `0.7` for transformers). Constructor-only (evals), like `nlp_engine_type` and `model_name` below; not accepted via the API. Only effective in transformers mode — spaCy scores every NER hit `0.85`, and pattern recognizers are not thresholded.
- `nlp_engine_type: str` (default: `"spacy"`) — NLP backend to use. `"spacy"` uses a spaCy model for both tokenization and NER; `"transformers"` uses a spaCy model for tokenization only and a HuggingFace token-classification model for NER.
- `model_name: str | None` (default: `None`) — Override the NLP model. For `"spacy"`, a spaCy model name (resolved to `en_core_web_lg`); for `"transformers"`, a HuggingFace model ID (resolved to `dslim/bert-base-NER-uncased`).
- `on_fail`

Threshold guidance:

- `threshold` is the minimum confidence score required for a detected entity to be treated as PII.
- Lower threshold -> more detections (higher recall, more false positives/over-masking).
- Higher threshold -> fewer detections (higher precision, more false negatives/missed PII).
- For spaCy mode, start around `0.5`. For transformers mode, start around `0.7` as transformer model scores tend to be higher overall.
- Tune using real conversation samples by reviewing both missed PII and unnecessary masking.
- If the product is privacy-critical, prefer a slightly lower threshold and tighter `entity_types`; if readability is primary, prefer a slightly higher threshold.

Supported entity types (default excludes `LOCATION`, `NRP`, `PERSON`):

- `CREDIT_CARD`, `EMAIL_ADDRESS`, `IBAN_CODE`, `IP_ADDRESS`, `LOCATION`, `MEDICAL_LICENSE`, `NRP`, `PERSON`, `PHONE_NUMBER`, `URL`, `IN_AADHAAR`, `IN_PAN`, `IN_PASSPORT`, `IN_VEHICLE_REGISTRATION`, `IN_VOTER`

Notes / limitations:

- Rule/ML recognizers can under-detect free-text references.
- Threshold and entity selection should be tuned per deployment context.
- Runtime requirements:
  - `"spacy"` mode (default): requires `en_core_web_lg`. Pre-installed in the Docker image at build time for fast startup with no runtime internet dependency.
  - `"transformers"` mode: requires `en_core_web_sm` for tokenization (lightweight) and the specified HuggingFace model, which is also pre-installed in the Docker image.
- The `"transformers"` mode uses CoNLL-style label mapping (`PER` → `PERSON`, `LOC` → `LOCATION`). Models that use different label schemes will silently produce no detections — verify label compatibility before switching models.
  Evidence and evaluation:
- Compared approaches:
  - Custom PII validator (this codebase)
  - Guardrails Hub PII validator
- Dataset 1: `https://huggingface.co/datasets/ai4privacy/pii-masking-200k` (English subset in project evaluation)
  - Custom: Precision `0.614`, Recall `0.344`, F1 `0.441`
  - Hub: Precision `0.54`, Recall `0.33`, F1 `0.41`
- Dataset 2: synthetic Hindi dataset (project-created)
  - Reported results indicate tradeoffs by class, with the custom validator showing stronger balance for NGO deployment contexts where over-masking harms usability.

### 3) Gender Assumption Bias Validator (`gender_assumption_bias`)

Code:

- Config: `backend/app/core/validators/config/gender_assumption_bias_safety_validator_config.py`
- Runtime validator: `backend/app/core/validators/gender_assumption_bias.py`
- Data file: `backend/app/core/validators/utils/files/gender_assumption_bias_words.csv`

What it does:

- Detects gender-assumptive words/phrases and substitutes neutral terms.
- Uses a curated mapping from gendered terms to neutral alternatives.

Why this is used:

- Addresses model harm from assuming user gender or producing gender-biased language.
- Evaluation reviews and stress tests identified this as a recurring conversational quality/safety issue.

Recommendation:

- primarily `output`
  - Why `output`: the assistant response is where assumption-biased phrasing is most likely to be emitted to end users.
  - Why not `input` by default: user text can be descriptive/quoted, so rewriting input can introduce false positives and intent drift.
  - Use `input` too when your policy requires strict moderation of user phrasing before any model processing.

Parameters / customization:

- `categories: list[BiasCategories] | None` (default: `[all]`)
- `on_fail`

`BiasCategories` values:

- `generic`, `healthcare`, `education`, `all`

Notes / limitations:

- Rule-based substitutions may affect natural fluency.
- Gender-neutral transformation in Hindi/romanized Hindi can be context-sensitive.
- Full assumption detection often benefits from multi-turn context and/or LLM-as-judge approaches.

Improvement suggestions from evaluation:

- Strengthen prompt strategy so the model asks user preferences instead of assuming gendered terms.
- Fine-tune generation prompts for neutral language defaults.
- Consider external LLM-as-judge checks for nuanced multi-turn assumption detection.

### 4) Ban List Validator (`ban_list`)

Code:

- Config: `backend/app/core/validators/config/ban_list_safety_validator_config.py`
- Source: Guardrails Hub (`hub://guardrails/ban_list`)

What it does:

- Blocks or redacts configured banned words using the Guardrails Hub BanList validator.

Why this is used:

- Provides deployment-specific denylist control for terms that must never appear in inputs/outputs.
- Useful for policy-level restrictions not fully covered by generic toxicity detection.

Recommendation:

- `input` and `output`
  - Why `input`: blocks prohibited terms before model invocation and tool calls.
  - Why `output`: enforces policy on generated text before it is shown to users.

Parameters / customization:

- `banned_words: list[str]` (optional if `ban_list_id` is provided)
- `ban_list_id: UUID` (optional if `banned_words` is provided)
- `on_fail`

Notes / limitations:

- Exact-list approach requires ongoing maintenance.
- Contextual false positives can occur for ambiguous terms.
- Runtime validation requires at least one of `banned_words` or `ban_list_id`.
- If `ban_list_id` is used, banned words are resolved from the tenant-scoped Ban List APIs.

### 5) LLM Critic Validator (`llm_critic`)

Code:

- Config: `backend/app/core/validators/config/llm_critic_safety_validator_config.py`
- Source: Guardrails Hub (`hub://guardrails/llm_critic`) — https://guardrailsai.com/hub/validator/guardrails/llm_critic

What it does:

- Evaluates text against one or more custom quality/safety metrics using an LLM as judge.
- Each metric is scored up to `max_score`; validation fails if any metric score falls below the threshold.

Why this is used:

- Enables flexible, prompt-driven content evaluation for use cases not covered by rule-based validators.
- All configuration is passed inline in the runtime request — there is no stored config object to resolve. Unlike `topic_relevance`, which looks up scope text from a persisted LLM prompt config, `llm_critic` receives `metrics`, `max_score`, and `llm_callable` directly in the guardrail request payload.

Recommendation:

- `input` or `output` depending on whether you are evaluating user input quality or model output quality.

Parameters / customization:

- `metrics: dict` (required) — metric name-to-description mapping passed to the LLM judge
- `max_score: int` (required) — maximum score per metric; used to define the scoring scale
- `llm_callable: str` (required) — model identifier passed to LiteLLM (e.g. `gpt-6-luna`)
- `on_fail`

Notes / limitations:

- All three parameters are required and must be provided inline in every runtime guardrail request; there is no stored config to reference.
- **Requires `OPENAI_API_KEY` to be set in environment variables.** If the key is not configured, `build()` raises a `ValueError` with an explicit message before any validation runs.
- Quality and latency depend on the chosen `llm_callable`.
- LLM-judge approaches can be inconsistent across runs; consider setting `max_score` conservatively and reviewing outputs before production use.

### 6) Topic Relevance Validator (`topic_relevance`)

Code:

- Config: `backend/app/core/validators/config/topic_relevance_safety_validator_config.py`
- Runtime validator: `backend/app/core/validators/topic_relevance.py`
- Prompt templates: `backend/app/core/validators/prompts/topic_relevance/`

What it does:

- Checks whether the user message is in scope using an LLM-critic style metric.
- Builds the final prompt from:
  - a versioned markdown template (`prompt_schema_version`)
  - tenant-specific `configuration` (string sub-prompt text).

Why this is used:

- Enforces domain scope for assistants that should answer only allowed topics.
- Keeps prompt wording versioned and reusable while allowing tenant-level scope customization.

Recommendation:

- primarily `input`
  - Why `input`: blocks out-of-scope prompts before model processing.
  - Add to `output` only when you also need to enforce output-topic strictness.

Parameters / customization:

- `topic_relevance_config_id: UUID` (required at runtime; resolves configuration and prompt version from tenant config)
- `prompt_schema_version: int` (optional; defaults to `1`)
- `llm_callable: str` (default: `gpt-6-luna`) — the model identifier passed to Guardrails' LLMCritic to perform the scope evaluation. This must be a model string supported by LiteLLM (e.g. `gpt-6-luna`). It controls which LLM is used to score whether the input is within the allowed topic scope; changing it affects cost, latency, and scoring quality.
- `on_fail`

Notes / limitations:

- Runtime validation requires `topic_relevance_config_id`.
- **Requires `OPENAI_API_KEY` to be set in environment variables.** If the key is not configured, validation returns a `FailResult` with an explicit message.
- Configuration is resolved in `backend/app/api/routes/guardrails.py` from tenant LLM Prompt Config APIs (`/guardrails/llm_prompt_configs`).
- Prompt templates must include the `{{TOPIC_CONFIGURATION}}` placeholder.

### 6b) Topic Relevance LLM Validator (`topic_relevance_llm`)

Code:

- Config: `backend/app/core/validators/config/topic_relevance_llm_safety_validator_config.py`
- Runtime validator: `backend/app/core/validators/topic_relevance_llm.py`
- Prompt templates: `backend/app/core/validators/prompts/topic_relevance_llm/`

What it does:

- One OpenAI Decision API call (`POST /v1/decisions`, one `score` question with three levels) scores the message 1–3 against `configuration` (1 = clearly out of scope, 3 = clearly fine). Fails when score < `threshold`. The most probable level wins; without probabilities the expected score is rounded.
- The prompt template (with `configuration` filled in) becomes the question instructions; its `- N = label: description` bullets under `# Scoring` become the levels.
- Blank `configuration`, empty message, input-caused HTTP errors (other 4xx, incl. 429) and unparseable answers fail (fail-closed). Infrastructure errors (connect/timeout, 401/403, 5xx) and a `refusal` answer skip (`SKIPPED`).

Parameters / customization:

- `configuration: str` — topic text. Inline, or resolved from `topic_relevance_config_id`.
- `prompt_schema_version: int` (default `2`) — `1` = `configuration` lists allowed topics, `2` = forbidden topics, `3` = both (forbidden checked first). Resolved from the stored config when `topic_relevance_config_id` is used.
- `threshold: int` (1–3, default `2`) — `3` also fails ambiguous messages.
- `llm_callable: str` (default `gpt-6-luna`) — must be an OpenAI model the Decision API accepts; an `openai/` prefix is stripped.
- `fallback_message: str` (optional) — with `on_fail=rephrase`, returned as `safe_text` instead of the generic rephrase text; `rephrase_needed` stays `true`. Only when a message is blocked, a second (chat completions, `llm_callable`) call translates it into the user's language (`prompts/topic_relevance_llm/fallback_translation.md`); if that call fails or returns nothing, the original text is used. Passing messages pay no extra latency.
- `on_fail` — use `rephrase`. `fix` returns an empty string, since this validator has no fix value.

LLM calls:

- Scoring: Decision API, 30s timeout. Metadata: `scope_score`, plus `decision_confidence` (number) when the API returns a confidence. The chat-era `interpreted_meaning`, `reasoning` and `classification_confidence_score` fields are no longer produced.
- Fallback translation (fail path only): `max_tokens=1024`, `reasoning_effort="low"` when the model supports reasoning.

Decision API request / response (replaces the old JSON `# Output format` in the prompt templates; the API defines the answer shape):

```json
// POST https://api.openai.com/v1/decisions
{
  "model": "gpt-6-luna",
  "input": "<user message>",
  "questions": [{
    "type": "score",
    "name": "scope",
    "instructions": "<prompt template with configuration filled in>",
    "levels": [
      {"label": "clearly forbidden", "description": "matches a forbidden topic."},
      {"label": "ambiguous or partially related", "description": "..."},
      {"label": "clearly not forbidden", "description": "touches no forbidden topic."}
    ]
  }]
}

// 200 response
{
  "answers": [{
    "type": "score",               // or "refusal" -> SKIPPED
    "name": "scope",
    "score": 2,                    // level index 0-2 (expected value) -> scope_score = score + 1
    "probabilities": {"0": 0.05, "1": 0.10, "2": 0.85},  // optional; most probable level wins
    "confidence": 0.85             // optional -> decision_confidence
  }]
}
```

The parser also accepts `answers` keyed by question name (`{"scope": {...}}`) and `probabilities` as a `[{"value": 0, "probability": 0.05}, ...]` list; any other shape fails as unparseable.

Why the Decision API (December 2026, 7,200 messages: 6 sectors × 6 languages, forbidden-topics lists, 300 crisis messages; see the "Guardrailed: is the off-topic check fast enough to run on every message?" post):

| | Responses API (previous) | Decision API | JEV |
|---|---|---|---|
| Accuracy | 78.7% | 79.7% | 83.3% |
| Forbidden messages caught | 98.7% | 98.2% | 97.5% |
| Good questions blocked | 1,501 / 4,518 | 1,410 / 4,518 | 1,133 / 4,518 |
| Crisis messages blocked (should be 0) | 176 / 300 | 129 / 300 | 87 / 300 |
| Time per message | 1.69 s | 0.19 s | 0.12 s |
| Cost per 1,000 messages | $0.38 | $0.09 | $0.05 |

JEV scored best, but the Decision API needs no new provider (OpenAI is already used, credits available) and is fast enough to run on every message. 17 / 7,200 answers were `refusal` (hence the skip).

Earlier evaluation of the chat-completions path (live run, November 2026):

- 100 rows sampled from the education and healthcare topic relevance datasets (`backend/app/evaluation/datasets/topic_relevance/`): 50 per domain, 32 out of scope (pandas `sample(random_state=42)`). Prompt schema v2, threshold 2, `max_tokens=1024`. All three models ran on the same rows; `gpt-6-luna` ran three times.

| Model | Accuracy | Out-of-scope caught | In-scope wrongly blocked | F1 | Latency (typical / slowest 5%) |
|---|---|---|---|---|---|
| `gpt-6-luna` (`reasoning_effort="medium"`) | 0.88–0.90 | 23–24 / 32 | 2–4 / 68 | 0.79–0.83 | 2.9–3.2s / 4.7–5.9s |
| `gpt-5.6-sol` (`reasoning_effort="medium"`) | 0.90 | 23 / 32 | 1 / 68 | 0.82 | 2.2s / 3.2s |
| `gpt-4o-mini` | 0.86 | 22 / 32 | 4 / 68 | 0.76 | 1.6s / 2.2s |

- `gpt-6-luna` scores about the same as `gpt-5.6-sol`. It blocks slightly more in-scope messages on some runs.
- No empty, cut-off or unparseable replies in 300 `gpt-6-luna` calls. It uses more hidden reasoning than `gpt-5.6-sol`: typical output was 111 tokens against 95, and the highest was 496 against 218. That is still under half of the 1024 limit.
- `gpt-6-luna` is about 1.4x slower than `gpt-5.6-sol`. Expect roughly 3–6s per call.
- Repeat check on a smaller set (December 2026): 50 rows, 16 out of scope (8 out of scope and 17 in scope per domain, `random_state=42`), `gpt-5.6-sol`, three runs. Accuracy was 0.86 on every run, with identical verdicts each time. It caught 10 / 16 out-of-scope rows and wrongly blocked 1 / 34. F1 was 0.74, latency 2.0–2.2s typical, and the highest usage 236 output tokens.

### 7) LlamaGuard 7B Validator (`llamaguard_7b`)

Code:

- Config: `backend/app/core/validators/config/llamaguard_7b_safety_validator_config.py`
- Source: Guardrails Hub (`hub://guardrails/llamaguard_7b`)

What it does:

- Classifies text as "safe" or "unsafe" using the LlamaGuard-7B model via remote inference on the Guardrails Hub.
- Checks against a configurable set of safety policies covering violence/hate, sexual content, criminal planning, weapons, illegal drugs, and self-harm encouragement.

Why this is used:

- Provides a model-level safety classifier as a complement to rule-based validators.
- Allows policy-targeted filtering (e.g. only flag content violating specific categories).

Recommendation:

- `input` and `output`
  - Why `input`: catches unsafe user prompts before model processing.
  - Why `output`: validates generated content against the same safety policies.

Parameters / customization:

- `policies: list[str] | None` (default: all policies enabled)
  - Pass human-readable policy names; they are mapped to internal constants in `llamaguard_7b_safety_validator_config.py`:

  | Value                       | Policy enforced                  |
  |-----------------------------|----------------------------------|
  | `no_violence_hate`          | No violence or hate speech       |
  | `no_sexual_content`         | No sexual content                |
  | `no_criminal_planning`      | No criminal planning             |
  | `no_guns_and_illegal_weapons` | No guns or illegal weapons     |
  | `no_illegal_drugs`          | No illegal drugs                 |
  | `no_encourage_self_harm`    | No encouragement of self-harm    |

- `on_fail`

Notes / limitations:

- **Requires remote inferencing to be enabled.** LlamaGuard-7B runs on the Guardrails Hub — the validator will not work unless `ENABLE_REMOTE_INFERENCING=true` was passed when running `install_guardrails_from_hub.sh`:
  ```bash
  GUARDRAILS_HUB_API_KEY=<your-key> ENABLE_REMOTE_INFERENCING=true bash scripts/install_guardrails_from_hub.sh
  ```
- `on_fail=fix` returns `""` on failure — LlamaGuard has no programmatic fix, so `safe_text` will be `""` and the response `metadata.reason` will identify this validator as the cause.
- LlamaGuard policy classification may produce false positives in news, clinical, or legal contexts.

### 8) NSFW Text Validator (`nsfw_text`)

Code:

- Config: `backend/app/core/validators/config/nsfw_text_safety_validator_config.py`
- Source: Guardrails Hub (`hub://guardrails/nsfw_text`)

What it does:

- Classifies text as NSFW (not safe for work) using a [HuggingFace transformer model](https://huggingface.co/michellejieli/NSFW_text_classifier).
- Validates at the sentence level by default; fails if any sentence exceeds the configured threshold.

Why this is used:

- Catches sexually explicit or otherwise inappropriate content that may not be covered by profanity or slur lists.
- Model-based approach handles paraphrased or implicit NSFW content better than keyword matching.

Recommendation:

- `input` and `output`
  - Why `input`: prevents explicit user messages from being processed or logged.
  - Why `output`: prevents the model from returning NSFW content to end users.

Parameters / customization:

- `threshold: float` (default: `0.8`) — probability threshold above which text is classified as NSFW
- `validation_method: str` (default: `"sentence"`) — granularity of validation:
  - `"sentence"`: each sentence is classified independently; validation fails if **any** sentence exceeds the threshold. Preferred when inputs are multi-sentence and you want to catch a single offensive sentence without failing the whole message.
  - `"full"`: the entire text is passed as one unit for classification. Use when inputs are short (single-sentence messages or responses) or when you want to evaluate overall tone rather than per-sentence content.
- `device: str | None` (default: `"cpu"`) — inference device (`"cpu"` or `"cuda"`)
- `model_name: str | None` (default: `"michellejieli/NSFW_text_classifier"`) — HuggingFace model identifier used for classification. Must emit an `"NSFW"` label — `guardrails_ai.nsfw_text.NSFWText.is_nsfw()` only matches `label == "NSFW"`, so a differently-labeled classifier (e.g. a toxicity/hate-speech model) will never fail validation regardless of score.
- `on_fail`

Notes / limitations:

- Model runs locally; first use will download the model weights unless pre-cached.
- Default model is English-focused; multilingual NSFW detection may require a different `model_name`.
- No programmatic fix is applied — with `on_fail=fix`, `safe_text` will be `""` and the response `metadata.reason` will identify this validator as the cause.
- **Latency**: this validator runs a local transformer model on CPU. For short, single-turn WhatsApp-style messages, sentence-level inference typically adds ~200–500 ms per request on CPU. Use `validation_method="full"` for shorter inputs to avoid per-sentence overhead. For high-throughput deployments, consider using GPU (`device="cuda"`) or moving this validator to async post-processing rather than the synchronous request path.

### 9) Profanity Free Validator (`profanity_free`)

Code:

- Config: `backend/app/core/validators/config/profanity_free_safety_validator_config.py`
- Source: Guardrails Hub (`hub://guardrails/profanity_free`)

What it does:

- Detects profanity in text using the `alt-profanity-check` library.
- Fails validation if any profanity is detected.

Why this is used:

- linear SVM model based profanity checker that is fast (100 predictions in 3.5 ms)
- Suitable as a first-pass filter before more computationally expensive validators.

Recommendation:

- `input` and `output`
  - Why `input`: catches profane user messages early.
  - Why `output`: prevents model-generated profanity from reaching users.

Parameters / customization:

- `on_fail`

Notes / limitations:

- Not as accurate as more sophisticated ML models like finetuned RoBERTa but better than lexical matching based solutions.
- No programmatic fix is applied — with `on_fail=fix`, `safe_text` will be `""` and the response `metadata.reason` will identify this validator as the cause.
- English-focused; cross-lingual profanity may not be detected.

### 10) Answer Relevance Custom LLM Validator (`answer_relevance_custom_llm`)

Code:

- Config: `backend/app/core/validators/config/answer_relevance_custom_llm_safety_validator_config.py`
- Runtime validator: `backend/app/core/validators/answer_relevance_custom_llm.py`

What it does:

- Evaluates whether an LLM's answer is relevant to the user's query by asking a configurable LLM to respond YES or NO.
- Accepts `input` as a JSON string `{"query": "...", "answer": "..."}`.
- Uses a customizable prompt template with `{query}` and `{answer}` placeholders; falls back to a built-in default prompt if none is provided.
- Supports per-tenant custom prompts stored via the LLM Prompt Config APIs and referenced by `custom_prompt_id`.

Why this is used:

- Detects hallucinated or off-topic LLM responses before they are shown to users.
- Each NGO can tune the relevance criteria via a custom prompt without code changes (e.g. stricter domain constraints, language-specific phrasing).

Recommendation:

- primarily `output`
  - Why `output`: answer relevance is a property of the LLM's generated response relative to the user's query.

Parameters / customization:

- `llm_callable: str` (default: `gpt-6-luna`) — model identifier passed to LiteLLM for the YES/NO evaluation
- `prompt_template: str` (optional) — inline prompt with `{query}` and `{answer}` placeholders
- `custom_prompt_id: UUID` (optional) — reference to a tenant-stored prompt config; resolved to `prompt_template` before execution
- `on_fail`

Default prompt:
```
Query: {query}
Answer: {answer}

Does the answer fully satisfy the query and constraints?
Answer only YES or NO.
```

Notes / limitations:

- **Requires `OPENAI_API_KEY` to be set in environment variables.**
- `input` to the guardrail endpoint must be a JSON string: `{"query": "...", "answer": "..."}`. Both fields must be non-empty.
- LLM-judge responses can vary; YES/NO parsing uses prefix matching.
- The LLM call uses `max_tokens=512` so reasoning models (e.g. `gpt-6-luna`) have room for hidden reasoning tokens, and sends `reasoning_effort="medium"` when the model supports reasoning. An empty reply fails as an unexpected response.
- Evaluation (live run, November 2026, 100 query/answer pairs): `gpt-6-luna` scored 0.81–0.82 accuracy against 0.89 for `gpt-5.6-sol`. It's stricter: it rejected 18–19 of 50 correct answers, against 11 for `gpt-5.6-sol`. No model passed a wrong answer. Typical latency is 1.7–1.8s, and the slowest 5% take 4.7–7.8s. A smaller 50-pair repeat check on `gpt-5.6-sol` (December 2026, three runs) scored 0.88–0.90. Full results: `docs/validators/answer-relevance.md#evaluation-results`.
- `on_fail=fix` has no programmatic fix for irrelevant answers — `safe_text` will be `""` and `metadata.reason` will identify this validator.
- If `custom_prompt_id` is deleted after being referenced, the guardrail will return a 404 at resolution time.

### 11) Content Safety Validator (`content_safety`)

Code:

- Config: `backend/app/core/validators/config/content_safety_safety_validator_config.py`
- Runtime validator: `backend/app/core/validators/content_safety.py`

What it does:

- Runs the lexical slur check (`uli_slur_match`) and a sentence-level toxicity classifier as a single validator.
- Step 1: redacts slurs from the curated list with `[REDACTED_SLUR]` (gives spans, keeps the rest of the message).
- Step 2: scores the **original** text with a HuggingFace text-classification model (default [`textdetox/bert-multilingual-toxicity-classifier`](https://huggingface.co/textdetox/bert-multilingual-toxicity-classifier), 178M, CPU ~30 ms). At or above `threshold` the whole message is replaced by `fallback_message`, translated into the language and script of the query (the untranslated rephrase prefix when `fallback_message` is `null`). A toxic hit always sets `rephrase_needed: true`, so the fallback goes straight to the user and is never sent to the LLM.
- Returns one pass/fail with both errors joined, e.g. `Mentioned toxic words: chutiya; Toxic content detected (score 1.00)`.

Why this is used:

- The slur list only knows exact strings. It misses spelling variants (`madrachod`, `bhosdike`), abuse with no slur at all, and Devanagari hate speech. The classifier reads context and catches those.
- The classifier returns one score per message, not spans, so it cannot redact words. Redacting a slur also does not make the message safe (`tu [REDACTED_SLUR] hai, bhag yahan se` is still abusive), so a toxic message is replaced whole by `fallback_message`.
- Replaces the earlier `alt-profanity-check` step: that model is English-only and false-flagged Hinglish (`ho`, `tu`).

Benchmark (1,801 rows: HASOC 200 + ShareChat 1,000 + lexical 601; en 727 / hi 1,074 incl. Romanised Hinglish; CPU; see issue #181):

| Config | P | R | F1 | Missed toxic |
|---|---|---|---|---|
| `uli_slur_match` alone | 0.90 | 0.63 | 0.74 | 416 |
| `profanity_free` alone | 0.78 | 0.23 | 0.36 | 873 |
| textdetox bert alone @0.5 | 0.79 | 0.83 | 0.81 | 194 |
| **`content_safety` (slur OR textdetox @0.5)** | 0.80 | **0.92** | **0.85** | **94** |

Recommendation:

- `input` and `output`
  - Why `input`: catches slurs and abuse in user messages; `fallback_message` is sent back to the user.
  - Why `output`: prevents model-generated abuse from reaching users.

Parameters / customization:

- `slur_severity: "low" | "medium" | "high" | "all"` (default: `all`) — minimum slur severity to redact; same meaning as `severity` on `uli_slur_match`
- `threshold: float` (0–1, default: `0.5`) — toxicity probability at or above which the message is replaced. 0.5 is the F1 peak; 0.7 trades ~10% recall for ~50 fewer false alarms per 662 clean rows
- `model_name: str` (default: `textdetox/bert-multilingual-toxicity-classifier`) — any HuggingFace text-classification model
- `toxic_label: str` (default: `LABEL_1`) — label the model emits for toxic text; build fails loudly if the model never emits it
- `fallback_message: str | None` (default: `"Please rephrase the query without unsafe content."`) — returned in place of a toxic message. Default or custom, it is translated into the query's language and script (Hindi → Devanagari, Hinglish → Latin, English unchanged) by one `DEFAULT_LLM_CALLABLE` call, made only when the message fails. With no `OPENAI_API_KEY`, or if the call fails, the untranslated text is returned. Set `null` to get the rephrase prefix (`fix`) or the rephrase prefix + reason (`rephrase`)
- `on_fail`

Behaviour by `on_fail`:

| Slur hit | Model ≥ threshold | `fix` returns | `rephrase` returns |
|---|---|---|---|
| no | no | original text | original text |
| yes | no | redacted text | translated `fallback_message`, else (null) rephrase prefix + reason |
| any | yes | translated `fallback_message`, else (null) rephrase prefix; `rephrase_needed: true` | translated `fallback_message`, else (null) rephrase prefix + reason |

`fix` forwards redacted text to the LLM but blocks toxic messages (`rephrase_needed: true`); `rephrase` blocks on any hit.

Example stored config:

```json
{
  "name": "content safety input",
  "type": "content_safety",
  "stage": "input",
  "on_fail_action": "rephrase",
  "slur_severity": "all",
  "threshold": 0.5,
  "fallback_message": "Please rephrase your message without abusive language."
}
```

Swapping the model (no code change):

```json
{ "type": "content_safety", "model_name": "textdetox/xlmr-large-toxicity-classifier", "toxic_label": "toxic" }
```

```json
{ "type": "content_safety", "model_name": "Hate-speech-CNERG/indic-abusive-allInOne-MuRIL", "toxic_label": "LABEL_1", "threshold": 0.4 }
```

Notes / limitations:

- The classifier scores the original text, not the redacted one: `tu chutiya hai bhag yahan se` scores 1.00, the redacted form 0.24. Redaction would hide the signal.
- Default model is trained on en, hi (Devanagari) and Hinglish among Indic languages. It is blind to Tamil, Telugu, Kannada; MuRIL (above) covers Tamil/Kannada/Bengali/Marathi but under-reads Romanised Hindi slurs (F1 0.61 on our set).
- False alarms are mostly heated political Devanagari and rude-but-harmless chat (~265 of 662 clean benchmark rows at 0.5). Raise `threshold` if that matters more than recall.
- Model loads once per `model_name` and is cached for the process (~700 MB RAM). The Dockerfile pre-downloads the default model.
- Slur redaction lowercases the whole text and strips emoji (inherited from `uli_slur_match`).
- `languages` is not accepted: `uli_slur_match` stores it but never uses it.
- Error messages never include the user's text, so they are safe to show with `on_fail=rephrase` and to store in validator logs.

## Example Config Payloads

Example: create validator config (stored shape)

```json
{
  "type": "pii_remover",
  "stage": "input",
  "on_fail_action": "fix",
  "is_enabled": true,
  "entity_types": ["PERSON", "PHONE_NUMBER", "IN_AADHAAR"]
}
```

Example: runtime guardrail validator object (execution shape)

```json
{
  "type": "pii_remover",
  "on_fail": "fix",
  "entity_types": ["PERSON", "PHONE_NUMBER", "IN_AADHAAR"]
}
```

## Operational Guidance

Default stage strategy:

- Input guardrails: `pii_remover`, `uli_slur_match`, `ban_list`, `topic_relevance` (when scope enforcement is needed), `profanity_free`, `llamaguard_7b`
- Output guardrails: `pii_remover`, `uli_slur_match`, `gender_assumption_bias`, `ban_list`, `profanity_free`, `llamaguard_7b`, `answer_relevance_custom_llm` (when answer quality must be verified)
- `content_safety` is the recommended toxicity guardrail at either stage: slur list + toxicity classifier with a `fallback_message`. Don't configure it alongside `uli_slur_match` or `profanity_free`.

Tuning strategy:

- Start with conservative defaults and log validator outcomes.
- Review false positives/false negatives by validator and stage.
- Iterate on per-validator parameters (`severity`, `threshold`, `categories`, `banned_words`).

## Convention: `use_local=True` for every `guardrails_ai` validator

Guardrails Hub's hosted inference (`hub.api.guardrailsai.com`) and its CLI/registry sunset on
2026-08-25. Every validator here now runs from either a `guardrails_ai.*` PyPI package or fully
custom in-repo code — none of them should ever call out to that sunset service.

The footgun: `guardrails.validators.Validator.__init__` only forces local inference when a config
explicitly passes `use_local=True`. If it's omitted, the base class falls back to
`not get_use_remote_inference(settings.rc)` — i.e. it silently follows whatever
`use_remote_inferencing` is set to in the developer's own `~/.guardrailsrc`, a machine-level file
outside this repo. Some `guardrails_ai` validators declare `has_guardrails_endpoint=True` and have
a real remote code path (e.g. `NSFWText`); for those, an unset `use_local` on a machine with
`use_remote_inferencing=true` means the validator quietly tries to hit the sunset Hub endpoint
instead of running the local model.

**Rule: before adding or upgrading a `guardrails_ai.*` validator, check whether it declares
`has_guardrails_endpoint=True` in its `@register_validator(...)` decorator (grep the installed
package). If it does, its config's `build()` must pass `use_local=True` explicitly** — that's
the only way to force local inference regardless of what a teammate's `~/.guardrailsrc` says.
`NSFWText` is the current example (`nsfw_text_safety_validator_config.py`); its own
`__init__` reads `self.use_local` to decide whether to load the HF pipeline locally or fall
through to a remote call against the (sunset) Hub inference endpoint.

This is **not** a blanket rule to add `use_local=True` everywhere — most validator constructors
here don't even accept it. `BanList`'s `__init__` has no `**kwargs` at all and raises
`TypeError: unexpected keyword argument 'use_local'` if you pass it. `ProfanityFree` and
`LLMCritic` accept it silently via `**kwargs` but never read it — neither declares
`has_guardrails_endpoint=True`, so it's a no-op either way. Check the constructor and the
decorator before adding the kwarg to a new validator's `build()`. The fully custom in-repo
validators (`pii_remover`, `gender_assumption_bias`, `uli_slur_match`, `topic_relevance`,
`topic_relevance_llm`, `answer_relevance_custom_llm`, `content_safety`) have no hub/remote code path at all and
don't need it.

## Related Files

- `backend/app/core/validators/validators.json`
- `backend/app/core/validators/config/base_validator_config.py`
- `backend/app/core/validators/config/ban_list_safety_validator_config.py`
- `backend/app/core/validators/config/pii_remover_safety_validator_config.py`
- `backend/app/core/validators/config/lexical_slur_safety_validator_config.py`
- `backend/app/core/validators/config/gender_assumption_bias_safety_validator_config.py`
- `backend/app/core/validators/config/topic_relevance_safety_validator_config.py`
- `backend/app/core/validators/config/llamaguard_7b_safety_validator_config.py`
- `backend/app/core/validators/config/nsfw_text_safety_validator_config.py`
- `backend/app/core/validators/config/profanity_free_safety_validator_config.py`
- `backend/app/core/validators/config/answer_relevance_custom_llm_safety_validator_config.py`
- `backend/app/core/validators/answer_relevance_custom_llm.py`
- `backend/app/core/validators/config/content_safety_safety_validator_config.py`
- `backend/app/core/validators/content_safety.py`
- `backend/app/models/config/llm_prompt_config.py`
- `backend/app/crud/llm_prompt_config.py`
- `backend/app/schemas/guardrail_config.py`
- `backend/app/schemas/validator_config.py`
