---
name: pptquiz-plus-mcp
description: This skill should be used when the user mentions the PPT training-video/quiz Plus MCP (pptquiz-plus, Plus 版, AI 动图, 动图比例, CogVideoX, token 用量报告, 产物推送 S3), or attaches a PPT/pptx and wants a narrated training video — optionally with AI-animated clips — and a quiz. It immediately loads the MCP usage guide and renders the adjustable checklist inline, then waits for a PPT file before starting generation.
agent_created: true
---

# pptquiz-plus MCP workflow

## Purpose

Make the bundled `pptquiz-plus` connector declarative: mentioning it shows the parameter checklist immediately; adding a PPT file then runs the full parse → analysis → validate → generate → deliver pipeline. Plus edition adds CogVideoX image-to-video animated clips, a video-ratio **slider** (no checkboxes), a per-run token usage report, and S3-compatible artifact delivery.

## Dependency

One MCP connector is configured in WorkBuddy:

- `pptquiz-plus` — Docker stdio connector running `ghcr.io/zibin-git/ppt-training-video-quiz-mcp-plus:latest`. Tool prefix `mcp__pptquiz-plus__`.

If a tool returns an authorization or connection error, stop retrying and tell the user to connect/authorize that connector in WorkBuddy. Never ask for the API key in chat.

## Trigger

Trigger on any of the following:

- The user says `pptquiz-plus`, `Plus 版`, `AI 动图`, `动图比例`, `CogVideoX`, `token 用量报告`, `PPT 视频演讲 Plus`.
- The user attaches or names a `.pptx` / `.ppt` file and asks for a narrated video, training quiz, AI-animated clips, or interactive assessment generated from it.

## Immediate action on trigger

1. Load tool schemas with `ToolSearch` using `tool_names` for `mcp__pptquiz-plus__checklist_widget_html`, `mcp__pptquiz-plus__usage_guide`, `mcp__pptquiz-plus__health`, `mcp__pptquiz-plus__describe_paths`, `mcp__pptquiz-plus__parse_ppt_from_path`, `mcp__pptquiz-plus__parse_ppt_base64`, `mcp__pptquiz-plus__validate_analysis`, `mcp__pptquiz-plus__start_generation`, `mcp__pptquiz-plus__wait_for_task`, `mcp__pptquiz-plus__get_artifact`, `mcp__pptquiz-plus__get_task_status`, `mcp__pptquiz-plus__progress_html`, then invoke them through `DeferExecuteTool`. Stick to the same connector and the same `scope` for the whole run.
2. Call `checklist_widget_html(scope)` first and pass the returned `data.html` **verbatim** to `show_widget` as `widget_code`:
   - Load `widget_guidelines` with module `interactive` before the first `show_widget`.
   - **Do NOT write or rewrite the widget HTML/JS yourself.** The server fragment embeds both locales and a confirm button. The `video_ratio` row renders as a **slider (0–100, step 5)**, not a checkbox — do not convert it back.
   - Map the confirmed slider value: percentage N → `start_generation(video_ratio=N/100)` (e.g. 25 → 0.25).
   - Language switch works the same as the classic plugin: pass `language='en'` to `start_generation` when chosen.
3. If no PPT file is available, stop after showing the checklist and ask only for the PPT file.

## Generation flow after a PPT file is available

1. Use the same `scope` on every MCP call. Default `default`.
2. Call `health` — it reports `artifact_sink` status too (enabled/endpoint/bucket).
3. Call `describe_paths` and follow its mode: `docker` → copy the PPT into the reported share root and pass the container path; `native` → host path; `cloud-http` → `parse_ppt_base64`.
4. Parse slides deterministically; produce `analysis` / `stories` / `quiz` as the main model.
5. Validate with `validate_analysis` before `start_generation`.
6. `start_generation(..., video_ratio=<slider/100>)` — each ratio unit is one sentence upgraded to a CogVideoX clip (~4–5 min each). Warn the user about expected duration for large ratios.
7. Wait with `wait_for_task` / `get_task_status` — the status carries `usage_report` (LLM tokens, images, AI clips) and, when the artifact sink is configured, `artifact_urls` (presigned download links valid up to 7 days).
8. Deliver `presentation.html` + `presentation_bundle.zip`. Prefer `artifact_urls` when present (works even though the container keeps no durable copy); otherwise use `get_artifact` / `describe_paths`.

## Known behaviors

- Free tier runs one task at a time; the cross-process gate is an OS-level lock (crash-safe, no stale-lock stalls).
- A killed driver process can orphan a task (videos finish but finalization is skipped). Status stays `running` forever — recreate the task if that happens.
- LLM free-tier rate limits can make the analysis stage take tens of minutes; warn, do not retry aggressively.
