---
name: pptquiz-custom-mcp
description: This skill should be used when the user mentions the custom PPT training-video/quiz MCP (pptquiz, 自定义 MCP, 这个 MCP, PPT 视频演讲, 培训考核, 生成视频讲解), or attaches a PPT/pptx and wants a narrated training video with a quiz. It immediately loads the MCP usage guide and renders the adjustable checklist inline, then waits for a PPT file before starting generation.
agent_created: true
---

# PPT quiz custom MCP workflow

## Purpose

Make the bundled `pptquiz` connector declarative: mentioning it shows the parameter checklist immediately; adding a PPT file then runs the full parse → analysis → validate → generate → deliver pipeline.

## Dependency

Two MCP connectors are configured in WorkBuddy:

- `pptquiz` — Docker stdio connector (local desktop mode). Tool prefix `mcp__pptquiz__`.
- `pptquiz-k3s` — streamable-http connector to the deployed k3s/k8s MCP service (URL configured per environment in WorkBuddy). Tool prefix `mcp__pptquiz-k3s__`.

Use `pptquiz-k3s` when the user asks for k3s / Kubernetes / cloud-http / the k3s MCP, and keep `pptquiz` for the original Docker workflow. For all other turns, `pptquiz` remains the default. If a tool returns an authorization or connection error, stop retrying and tell the user to connect/authorize that connector in WorkBuddy. Never ask for the API key in chat.

## Trigger

Trigger on any of the following:

- The user says `pptquiz`, `自定义 MCP`, `这个 MCP`, `PPT 视频演讲`, `培训考核`, `生成视频讲解`.
- The user attaches or names a `.pptx` / `.ppt` file and asks for a narrated video, training quiz, or interactive assessment generated from it.

## Immediate action on trigger

1. Choose the connector prefix: `mcp__pptquiz__` for Docker (default) or `mcp__pptquiz-k3s__` when the user asks for k3s / Kubernetes / cloud-http. Load tool schemas with `ToolSearch` using `tool_names` for `<prefix>checklist_widget_html`, `<prefix>usage_guide`, `<prefix>health`, `<prefix>describe_paths`, `<prefix>parse_ppt_from_path`, `<prefix>parse_ppt_base64`, `<prefix>validate_analysis`, `<prefix>start_generation`, `<prefix>wait_for_task`, `<prefix>get_artifact`, `<prefix>get_task_status`, `<prefix>progress_html`, then invoke them through `DeferExecuteTool`. Stick to the same connector and the same `scope` for the whole run.
2. Call `checklist_widget_html(scope)` first and pass the returned `data.html` **verbatim** to `show_widget` as `widget_code`:
   - Load `widget_guidelines` with module `interactive` before the first `show_widget`.
   - **Do NOT write or rewrite the widget HTML/JS yourself.** The server-rendered fragment already embeds both locales, two explicit language-switch buttons (`中文` / `English`) at the top, one checkbox per adjustable row, radio choices + `others` input, disabled fixed checkboxes, and a confirm button. Copy `data.html` exactly; a hand-written widget is the known cause of "ticking English does not switch".
   - Clicking the `English` button redraws the whole widget in the browser immediately - no tool call, no assistant turn. This is a BUTTON, not a checkbox in the "输出语言" row - do not turn it back into a row checkbox. All later assistant text must follow the chosen language; get the English prompt with `ppt_quiz_workflow(language='en')` / `pptquiz://usage/en` (Chinese: `ppt_quiz_workflow(language='zh')` / `pptquiz://usage`).
   - **Language affects the whole deliverable.** When English is chosen, pass `language='en'` to `start_generation` so narration script, TTS voice (en-US), quiz questions and the HTML page are English; also write your own `analysis` / `stories` / `quiz` content in English. Default zh needs no extra parameter.
   - The user clicks the confirm button to send the ticked choices back as a prompt (`id=value` pairs); read those values and map each `id` to the item `param` from `usage_guide(scope, language='both')`. Validate `others` values against `allowed`. Unticked rows keep their `default`.
   - Fallback only when this tool is unavailable: call `usage_guide(scope, language='both')` and render `data.locales.zh` / `data.locales.en` yourself with the same two-level checkbox + radio structure, switching on the language radio's `change` event without a tool call.
3. If no PPT file is available, stop after showing the checklist and ask only for the PPT file. Do not start generation.

## Generation flow after a PPT file is available

1. Use the same `scope` on every MCP call. Default to `default` unless the checklist chose another.
2. Call `health` to verify key presence, provider, ffmpeg, and tier.
3. Call `describe_paths`, then branch on its `mode` / `transport` field:
   - `docker`: copy the PPT into the share root it reports (for this plugin, `${PLUGIN_DATA}/share`) and pass `/ppt/<filename>` or the reported host path to `parse_ppt_from_path`.
   - `native`: pass the host absolute path to `parse_ppt_from_path`.
   - `cloud-http`: the client cannot see container paths; use `parse_ppt_base64` with the file's base64 content (data URL prefix allowed). Do not pass local paths.
4. Parse per-slide text deterministically. Never replace this with a model summary.
5. As the main model, produce `analysis` (logic + key_points with slide references), `stories` (title, synopsis, keywords, point_ids, script, terms, sentences), and `quiz` (questions with point_id, options, answer, explanation). Describe formulas missing from the text layer in words; never guess symbols.
6. Call `validate_analysis`; fix every reported error before submission. Use default-LLM fallback only when the user explicitly selected `on_invalid=fallback`.
7. Call `start_generation` with `analysis_source='agent'`, the confirmed checklist parameters, and an `idempotency_key` when retries are likely. Include `language='en'` if English was chosen (or `language='zh'` / omit for Chinese). Record the returned `task_id`.
8. Call `progress_html(task_id, scope)` to expose a self-refreshing progress page. In `cloud-http` mode open its `url`; in `docker`/`native` mode open its `host_path`.
9. Call `wait_for_task`, then `get_artifact` for `html`, `zip`, and `mp4:1`.
   - `docker`/`native`: use the returned `host_path` with `present_files` for preview and download.
   - `cloud-http`: use the returned `url` (requires server `PPTVS_PUBLIC_URL`); for small artifacts use `as_base64=True` and write the decoded bytes locally before `present_files`. Never pass the container `path` to the user.
10. Report the task id, scope, story count, question count, and the concrete artifact paths/URLs.

## Defaults and constraints

- `language=zh` (tick English to switch checklist + prompt to English), `quiz_enabled=true`, `quiz_count=6`, `quiz_type=mixed`, aspect `16:9`, scope `default`, tier `free`.
- Free tier is serial with a 1.5 s minimum call interval; do not promise parallel generation.
- Limits: 24 key points, 12 stories, 30 questions, 6 options per question.
- uploads/tasks/artifacts are isolated by scope. Never mix scopes in one run.
- A progress page alone is not proof that a task exists; verify with `get_task_status` before claiming it is running.
