# TypeSafe Jev `decide` validator tool

The optional `snodo-validator-tool-jev` package adds TypeSafe Jev's `decide`
function to LLM validators that opt into it. Jev evaluates typed questions and
returns answers with probabilities. The LLM validator remains responsible for
the final `pass`, `warn`, or `blocker` verdict and its written justification.

## Install and configure the API key

Install the package into the same Python environment as Snodo:

```sh
pip install snodo-validator-tool-jev
```

Set `TYPESAFE_API_KEY` in the environment where Snodo runs. The key is read
from that environment variable and is not stored in the protocol:

```sh
export TYPESAFE_API_KEY="your-api-key"
```

You can choose another environment variable with the `api_key_env` tool option.
Keep the key in your deployment's secret store and make it available to the
Snodo process.

## Configure the model selector provider

Configure the model selector at the top level of `~/.snodo/config.yml`, beside
`llm` and `model`; see [User configuration reference](configuration.md#model-selection).
By default, the `choose_model` selector helper reads its key and endpoint from a
Snodo provider entry named `typesafe` (preferred) or `jev` in that same config.
For example:

```yaml
providers:
  typesafe:
    api_key: "@keys/typesafe.key"
    base_url: "https://api.typesafe.ai"
```

Set `model_selection.model` to `<provider>/<model id>` to ask a different
configured provider and model instead. The selector uses that provider's Jev
address — its `decision_url` when set, otherwise derived from `base_url` — with
the provider's own key and `extra_headers`, and sends the model id from the
setting. For example, with an `ocgo` provider whose `decision_url` is
`https://opencode.ai/inference/go/systemone/v1/systemone`:

```yaml
model_selection:
  selector: jev
  objective: balanced
  applied_to: [coder, validators]
  model: ocgo/jev-1.16
```

When the named provider cannot be used, the selector falls back to the first
configured candidate with a warning whose reason names the provider; it does
not switch silently to `typesafe`. With `model_selection.model` unset, the
`typesafe`/`jev` lookup and `jev-latest` model stay as before. The provider
entry's key can also use its configured `api_key_env`. An explicit
selector key takes precedence, followed by the provider key and then
`TYPESAFE_API_KEY`. Without a matching provider entry, the environment fallback
continues to work. `snodo models --check` names the provider and model that
answered, or the reason the request failed. Model selection is configured once
in user config; a
project may override it with a whole `model_selection` block in
`.snodo/protocol.yml`, with no field-by-field merge. Model selection is wired
for recon, validators, and coders. For coder selection, configure
`coder` in `model_selection.applied_to`; Jev chooses from `llm.coder.models`
once per task, and that choice stays in effect across retries. See the
[Model selection configuration](configuration.md#model-selection) for details.
Validator candidates are described to Jev by one description each. The
description starts with one measured sentence for the last
`evidence_window_hours` hours (default 3): the selected check's count,
average summed call time, calls and output tokens per check, and call error
share. With fewer than three checks for a model, numbers cover all checks and
are marked `all checks`, even when there are no calls. If check measurements
are unavailable, call-level counts and averages are shown instead. Warn and
block shares remain specific to the selected check and model once it has at
least 10 verdicts. Verdict records name the model that produced them, which
supplies the per-model shares. The configured note comes after the evidence sentence, or
otherwise the model's models.dev description line does. The description is
capped at 500 characters, trimming the note or catalog text while keeping the
evidence whole. Coder and recon selection do not show this evidence yet. When
the scorer is `shadow`, validator decisions are logged alongside scorer
comparisons in the project's `.snodo/model_selection_shadow.jsonl`; inspect
them with `snodo models shadow-report --activity validators`. With
`temperature` above 0, Snodo samples the validator pick from Jev's
probabilities, and the shadow record also stores `sampled`, `temperature`, and
`jev_argmax` (Jev's top candidate). The selected-model progress line includes
Jev's probability when available, and `sampled=true` when the pick was
sampled, for example
`security: model selected deepseek/deepseek-flash (decided_by=jev, p=0.71)`.
This configuration does not change the `decide` tool's own per-validator options.

## Opt a validator in

Add `decide` to the `validator_tools` list for an LLM validator. Tool options are scoped to
that validator:

```yaml
validators:
  - validator_id: acceptance_review
    validator_type: acceptance
    validator_tools:
      - name: decide
        options:
          model: jev-latest
          api_key_env: TYPESAFE_API_KEY
          timeout_seconds: 30
          max_input_chars: 12000
```

The model defaults to `jev-latest`, the API key environment variable defaults
to `TYPESAFE_API_KEY`, and the base URL defaults to `https://api.typesafe.ai`.
`timeout_seconds` bounds the request duration. `max_input_chars` caps the
context sent to Jev; set it deliberately because Jev's maximum context length
has not been published.

## Ask one question per acceptance check

The validator can call `decide` with the current diff and one yes/no question
for each acceptance bullet. Each question has a unique name, type `noul`, and
clear instructions. Jev evaluates the questions; its typed answers and
probabilities are returned to the LLM, which uses them as evidence for its own
verdict and justification. For example, given a task with two acceptance
checks:

```json
{
  "context": "diff",
  "questions": [
    {
      "name": "handles_empty_input",
      "type": "noul",
      "instructions": "Does the diff handle empty input as required by acceptance check 1?"
    },
    {
      "name": "preserves_existing_records",
      "type": "noul",
      "instructions": "Does the diff preserve existing records as required by acceptance check 2?"
    }
  ]
}
```

The model-facing tool result includes each named answer and its probability.
The validator should cite those results in its justification, for example:
“The diff handles empty input (probability 0.94) and preserves existing
records (probability 0.81); I pass the acceptance checks.” Probabilities are
evidence for the LLM's assessment, not a verdict produced by Jev.

The tool can also evaluate `spec` context, or selected repository-relative
files using `context: files` and a `files` list. Its question types include
`noul`, `choice`, and `score`; use `noul` for yes/no acceptance checks.

## Cost and limits

TypeSafe lists Jev input pricing as $0.042 per million input tokens, with output
free. Actual cost depends on the amount of input sent for evaluation. The
service's maximum context length is not published, so `max_input_chars` bounds
the supplied context. Long context may be truncated to fit that cap; the tool
reports usage and any truncation in its result. The configured timeout also
limits how long a request can take.

See [validator-tool plugins](extending.md#4-validator-tools) for the registry and
protocol integration mechanism.
