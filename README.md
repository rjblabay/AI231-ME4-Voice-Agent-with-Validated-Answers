# AI231-ME4-Voice-Agent-with-Validated-Answers

A Raspberry Pi voice agent that retrieves imported documents, verifies source support, speaks cited answers, edits Office files, and publishes files to GitHub or Hugging Face.

## One-command setup

On **64-bit Raspberry Pi OS**, use Git, Python 3.12 or 3.13, and an active PipeWire session. Connect your microphone and speaker, then run:

```bash
git clone https://github.com/rjblabay/AI231-ME4-Voice-Agent-with-Validated-Answers.git && cd AI231-ME4-Voice-Agent-with-Validated-Answers && bash install.sh
```

The installer installs system packages and pinned Python dependencies, downloads checked models, and asks for your API keys and audio devices. Enter your own **Ollama** and **Cartesia** keys. Add optional service credentials for GitHub, Hugging Face, weather, Telegram, and Spotify.

Keys are stored outside the repository in `~/.config/full-duplex-agent/onit_voice_agent.env` with mode `600`. The checked-in environment example contains empty values.

## Run

```bash
./run_me4_voice.sh
```

This starts the local tool services, workers, dashboard, and voice agent. Wait for “Listening,” then speak. Press **Ctrl+C** to stop. Open **http://127.0.0.1:8780** to import your documents. Wait for indexing before asking source questions.

Update keys or audio devices with `bash scripts/configure.sh`.

## Try it

- “What is 17 percent of 240?”
- “Use all sources.”
- “Using both imported textbooks, explain overfitting and cite each source.”
- “Trace the prerequisites of AI 202.” Requires your imported curriculum.
- “Set cell B2 on sheet Sheet1 of Demo Sheet to 250.”
- “Change paragraph one in Demo Word to Test passed.”
- “Set slide one title in Demo Slides to Test passed.”
- “Upload Demo Word edited dot docx to public GitHub repo Office Demo Check.”

Supply your own files for these examples. Office edits save a new `-edited` copy in the workspace. Use the returned filename for the next edit or upload. Word supports main-body paragraph replacement. Excel supports input-cell values. PowerPoint supports titles and named text boxes. Re-import edited copies to use their new contents as source evidence.

## Limits

- Answer quality depends on extraction, retrieval, and model responses. Citations still require review.
- Office editing handles targeted replacements. Complete document or deck generation is unfinished.
- Excel formula cells are protected. Recalculate dependent formulas in Excel.
- The official AGHR benchmark has not been run.
- Physical audio behavior depends on your microphone, speaker, PipeWire devices, and provider access.
- Spotify playback needs Spotify authorization. See `scripts/spotify_authorize.py`.

## Check the code

After setup:

```bash
.venv-onit/bin/python -m unittest discover -s tests -q
```

Application code is in `app/`. The MCP gateway is `me4_github_mcp.py`. Runtime files are in `data/`. Local documents, keys, recordings, logs, model binaries, and imported datasets are excluded from this repository.
