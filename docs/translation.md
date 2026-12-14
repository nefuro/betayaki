# Optional prompt translation

Nothing is sent unless you configure `[translation]` and switch on **Show translation**. The checkbox names the destination host in its label. The server sends the prompt units of the assets you open with translation on, a fixed translation instruction, the target language and positions within the batch. Units can be shared, negative, segment or still prompts, or style tags. File names, paths, subject and folder names, images, audio, video, verdicts, marks, notes and lyrics are never included as separate fields. Prompt text itself is sent as written.

## Setup

Add this table to your config and restart the server. Use the model name your OpenAI-compatible endpoint accepts. The server appends `/chat/completions` to the base URL.

```toml
[translation]
base_url = "https://api.example.com/v1"
model = "model-name"
api_key_env = "BETAYAKI_TRANSLATION_KEY"
target = "ja"
requests_per_minute = 20
batch_units = 20
```

Before starting betayaki, set the named variable in the same shell. In PowerShell use `$env:BETAYAKI_TRANSLATION_KEY = 'your-key'`. On macOS or Linux use `export BETAYAKI_TRANSLATION_KEY='your-key'`. The worker reads the variable for each request and sends its value in the Authorization header. Redirects are refused. Python's standard proxy environment settings, including `HTTPS_PROXY` and `NO_PROXY`, apply.

For a local service that needs no key, use these values in the table:

```toml
base_url = "http://127.0.0.1:1234/v1"
api_key_env = ""
```

Plain HTTP is accepted for localhost, loopback, RFC 1918 addresses and IPv6 unique-local addresses. IPv4-mapped addresses are checked against their underlying IPv4 address. Target defaults to the configured interface locale. Settings shows the host, model, language, key availability and counts.

## Cache and limits

One worker sends at most one request at a time. The default is 20 requests per minute (range 1–600) with up to 20 units per batch (range 1–50). Each batch holds at most 6,000 characters. A unit over 2,000 characters or beyond the queue limit of 5,000 fails. The ledger caches each normalized unit once per target language across assets. Changing the model leaves this cache in place. Manual edits survive future requests. Use **Use machine translation** to remove an edit and request a replacement.

A declined or invalid unit shows a failure and Retry. Invalid batch responses are retried as individual units. A rate limit, server error or connection failure allows two retries with delays. An authentication error or exhausted network or service retries pauses the whole queue until you retry. Each attempt has a two-minute deadline. Failures are held in memory. Turning the checkbox off stops polling. Work already queued can finish.

To clear all machine translations and manual edits for every language, stop the server and run the following SQL against its ledger:

```sql
DELETE FROM prompt_translation;
```
