# Model providers

Each provider guide shows how to configure a model service for Snodo. Model IDs are associated with a provider in this order: Snodo's built-in model-prefix rules, the configured provider block whose name comes before the first `/`, then LiteLLM's own provider detection.

For API-key credentials, Snodo checks `api_key` first (including encrypted `@keys/<provider>.key` references), then `api_key_ref`, then the environment variable named by `api_key_env`. The ChatGPT subscription provider instead uses `auth: chatgpt-oauth`; sign in with `snodo models --provider chatgpt --authenticate` (see the [ChatGPT guide](chatgpt.md)). A provider block's `base_url` sets its API endpoint. `litellm_provider` selects the LiteLLM provider format used to route its models; `model_routes` can select that format for matching model IDs, taking precedence over the block default. Run `snodo models --check` to confirm a setup.

| Guide | Use this when |
| --- | --- |
| [Cloudflare Workers AI](cloudflare.md) | You want to use models served by Cloudflare Workers AI. |
| [Cloudflare AI Gateway](cloudflare-ai-gateway.md) | You want to route models from multiple vendors through an AI Gateway. |
| [Ollama and OpenAI-compatible servers](ollama.md) | You want local Ollama or another OpenAI-compatible endpoint. |
| [OpenCode Go](opencode-go.md) | You want to use models through the OpenCode Go gateway. |
| [Anthropic](anthropic.md) | You want to connect to Anthropic's Claude models. |
| [OpenAI](openai.md) | You want to connect to OpenAI models with API billing. |
| [ChatGPT subscription](chatgpt.md) | You want to use a ChatGPT subscription for model access. |
| [Google](google.md) | You want to use Google's Gemini models. |
| [OpenRouter](openrouter.md) | You want to access models through OpenRouter. |
| [DeepSeek](deepseek.md) | You want to connect to DeepSeek models. |

## Keep the key in the macOS Keychain

Store the DeepSeek key in your login keychain with this command. Run it on its own, because it waits for the key at a prompt and does not echo it:

```sh
security add-generic-password -U -s snodo-deepseek -a "$USER" -w
```

Point Snodo at the keychain entry. This replaces a key written in `config.yml` and leaves the provider's other settings alone:

```sh
snodo config add deepseek --ref 'command:security find-generic-password -s snodo-deepseek -w'
```

For a custom provider with a `base_url`, the resulting block looks like this:

```yaml
providers:
  my-provider:
    base_url: https://api.example.com/v1
    api_key_ref: 'command:security find-generic-password -s snodo-my-provider -w'
```

Check the setup with:

```sh
snodo models --provider deepseek --flush
```

Without `--flush`, the model list can come from the cache.

Keep these points in mind:

- When both `api_key` and `api_key_ref` are present, `api_key` wins.
- The command must print only the key and finish within 10 seconds.
- Snodo runs the command without a shell, so pipes and shell variables do not work.
- The login keychain is usually locked in an SSH session.
- The keychain exists only on that Mac. Containers and other machines need another source, such as `env:NAME`.

Another vault's command line works the same way.
