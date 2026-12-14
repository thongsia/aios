"""
Multi-pass output normalizer.

Converts raw harness output to the canonical JSON schema:
{
  "harness": str,
  "status": "ok" | "partial" | "failed",
  "plan_sections": {
    "overview": str,
    "steps": list[str],
    "assumptions": list[str],
    "output_files": list[str]
  },
  "exit_code": int,
  "duration_s": float
}

Pipeline:
  Pre-pass: Events-stream extraction (opencode/hermes event JSON) —
            collects candidate plan sources, best first (text events,
            file writes, tool results, bash heredocs).
  Parse:   Each candidate — extracted sources first, then the raw
            output — goes through _try_parse: direct JSON (fence-stripped
            + repaired), then embedded-JSON object scan (models often emit
            a prose preamble before the plan JSON, e.g. dsh), then
            heading-based markdown (## Overview, ## Steps, ...).
            The first candidate yielding all four non-empty sections wins.
  Fallback: Raw fallback (entire output as overview, status=partial).
"""

import json
import re


def normalize(harness_name: str, raw_text: str, exit_code: int, duration: float) -> dict:
    """Normalize harness output through the multi-pass pipeline."""

    # Empty or error output -> failed
    if not raw_text or (exit_code < 0):
        return _build_canonical(harness_name, {
            "overview": f"Harness returned no output (exit_code={exit_code})",
            "steps": [],
            "assumptions": [],
            "output_files": [],
        }, "failed", exit_code, duration)

    # Diff-stripping pass (Hermes renders tool-use as unified diffs).
    # Must run BEFORE events-stream extraction so the JSON inside a diff
    # is recoverable by later passes.
    raw_text = _strip_diff_syntax(raw_text)

    # Pre-pass: events-stream outputs (opencode NDJSON, hermes events)
    # carry the plan inside text events / file writes / tool results.
    # Those candidates are tried first; the raw output is always the last
    # candidate (it IS the whole plan for plain-text harnesses).
    candidates = _extract_from_events_stream(raw_text)
    candidates.append(raw_text)

    for candidate in candidates:
        data = _try_parse(candidate)
        if data is not None:
            return _build_canonical(harness_name, data, "ok", exit_code, duration)

    # Fallback: entire output as overview
    return _build_canonical(harness_name, {
        "overview": raw_text[:5000],
        "steps": [],
        "assumptions": [],
        "output_files": [],
    }, "partial", exit_code, duration)


# Bounds for the embedded-JSON scan (harness outputs can be large; keep
# worst-case scan work to a few seconds).
_JSON_SCAN_MAX_CANDIDATES = 200
_JSON_SCAN_MAX_CHARS = 2_000_000
# A plan object must carry at least one section key as a JSON key; this
# prefilter keeps brace-heavy prose (e.g. {CVE-2025-xxxx} mentions) from
# exhausting the candidate budget before the real plan object is reached.
_PLAN_KEY_RE = re.compile(r'"(?:overview|steps|assumptions|output_files)"\s*:')


def _iter_json_objects(text: str):
    """Yield balanced-brace candidate substrings of text, left to right.

    Only candidates that look like plan objects (contain a plan section
    key) are yielded. Scanning resumes one character past each opening
    brace (not past each candidate's close), so nested objects inside a
    failed candidate are still tried. Total scan work is bounded by
    _JSON_SCAN_MAX_* so large inputs (e.g. full events streams) stay fast.
    """
    n = len(text)
    scanned = 0
    yielded = 0
    i = 0
    while i < n and yielded < _JSON_SCAN_MAX_CANDIDATES \
            and scanned < _JSON_SCAN_MAX_CHARS:
        if text[i] != '{':
            i += 1
            continue
        depth = 0
        j = i
        while j < n:
            if text[j] == '{':
                depth += 1
            elif text[j] == '}':
                depth -= 1
                if depth == 0:
                    break
            j += 1
            scanned += 1
        if depth == 0 and j < n and _PLAN_KEY_RE.search(text[i:j + 1]):
            yield text[i:j + 1]
            yielded += 1
        i += 1


def _try_parse(text: str) -> dict | None:
    """Parse text into a validated plan dict, strategies in order.

    Strategies:
      1. Direct JSON parse (markdown fences stripped, common LLM JSON
         errors repaired)
      2. Embedded-JSON scan — models often emit a prose preamble before
         the plan JSON object (e.g. dsh); scan for a balanced object that
         carries all four plan sections
      3. Heading-based markdown parse (## Overview, ## Steps, ...)

    Returns the plan dict, or None if no strategy yields all four
    non-empty sections.
    """
    if not text:
        return None

    json_text = _strip_markdown_code_fences(text)
    json_text = _repair_llm_json(json_text)
    try:
        data = json.loads(json_text)
        if isinstance(data, dict) and _validate_sections(data):
            return data
    except (json.JSONDecodeError, ValueError):
        pass

    for candidate in _iter_json_objects(json_text):
        try:
            data = json.loads(_repair_llm_json(candidate))
        except (json.JSONDecodeError, ValueError):
            continue
        if isinstance(data, dict) and _validate_sections(data):
            return data

    data = _extract_from_headings(text)
    if _validate_sections(data):
        return data
    return None


def _strip_diff_syntax(text: str) -> str:
    """Strip unified diff syntax and reassemble the original text.

    Handles output like:
        a//tmp/plan.json -> b//tmp/plan.json
        @@ -0,0 +1,42 @@
        +{
        +  "overview": ...
    by removing line-prefix markers (+, -, spaces) and diff headers.
    """
    lines = text.split('\n')
    result = []
    in_diff = False
    for line in lines:
        # Detect diff header (e.g., "a//tmp/... → b//tmp/..." or "a/... -> b/...")
        if (line.strip().startswith('a/') and
            (' -> b/' in line or '\u2192 b/' in line)):
            in_diff = True
            continue
        # Diff separator lines
        if line.strip().startswith('@@') and in_diff:
            continue
        # Non-diff hunk header (e.g., "  ┊ review diff")
        if 'review diff' in line or 'tool output' in line:
            in_diff = True
            continue
        if in_diff:
            # Strip diff line prefixes
            if line.startswith('+'):
                result.append(line[1:])
            elif line.startswith(' '):
                result.append(line[1:])
            # Skip '-' lines (removed lines in the diff)
            continue
        else:
            result.append(line)
    return '\n'.join(result).strip()


def _extract_from_events_stream(text: str) -> list[str]:
    """
    Extract candidate plan sources from an events-stream output.

    Handles multiple event formats:
    - {"type":"text","text":"..."} (direct text)
    - {"type":"text","part":{"text":"..."}} (nested text)
    - {"type":"tool_use",...} with file writes: extracts written file content
      (opencode writes plan to a file; we grab that content)
    - {"type":"tool_result",...} with bash output: extracts cat/read output

    Returns candidate texts in priority order (may be empty):
      1. concatenated text events
      2. file-write content (LAST write — most likely the final plan)
      3. tool-result output (e.g. cat plan.json)
      4. bash heredoc content from tool commands (last resort — may be a
         stray script; the caller validates every candidate, so a
         non-plan candidate falls through to the next one)
    """
    text_parts = []
    file_writes = []  # (file_path, content) from completed write tool events
    tool_results = []  # bash output (e.g., cat file contents)
    all_events = []  # collect all parsed events for later priority passes

    for line in text.strip().split('\n'):
        line = line.strip()
        if not line:
            continue
        try:
            event = json.loads(line)
        except (json.JSONDecodeError, ValueError):
            continue
        # Skip non-object JSON (strings, numbers, etc.)
        if not isinstance(event, dict):
            continue

        all_events.append(event)

        # --- Text events (hermes chat -q, opencode text output) ---
        if event.get("type") == "text":
            if "text" in event and isinstance(event["text"], str):
                text_parts.append(event["text"])
            elif "part" in event and isinstance(event["part"], dict):
                part_text = event["part"].get("text", "")
                if part_text and isinstance(part_text, str):
                    text_parts.append(part_text)

        # --- Tool use events (opencode file writes) ---
        if event.get("type") == "tool_use":
            part = event.get("part", {})
            if isinstance(part, dict) and part.get("type") == "tool" and part.get("tool") == "write":
                state = part.get("state", {})
                if isinstance(state, dict) and state.get("status") == "completed":
                    input_data = state.get("input", {})
                    if isinstance(input_data, dict):
                        content = input_data.get("content", "")
                        filepath = input_data.get("path", "")
                        if content and isinstance(content, str):
                            file_writes.append((filepath, content))

        # --- Tool result events (bash/cat output) ---
        if event.get("type") == "tool_result":
            part = event.get("part", {})
            if isinstance(part, dict) and part.get("type") == "tool" and part.get("tool") == "shell":
                state = part.get("state", {})
                if isinstance(state, dict):
                    output = state.get("output", "")
                    if output and isinstance(output, str):
                        tool_results.append(output)

    candidates: list[str] = []

    # Priority 1: direct text events (most reliable)
    if text_parts:
        # Strip markdown code fences: harnesses (e.g. opencode) often wrap
        # their JSON output in ```json ... ``` fences inside text payloads.
        candidates.append(_strip_markdown_code_fences(''.join(text_parts)))

    # Priority 2: file write content (opencode writes the plan to a file).
    # A completed write tool event is an explicit plan artifact; it ranks
    # above bash heredocs, which are command text that may be a stray
    # script (downstream validation discards non-plan candidates either
    # way, so nothing is lost by demoting the heredoc).
    if file_writes:
        _, last_content = file_writes[-1]
        candidates.append(_strip_markdown_code_fences(last_content))

    # Priority 3: tool result output (e.g. cat plan.json)
    if tool_results:
        candidates.append(_strip_markdown_code_fences('\n'.join(tool_results)))

    # Priority 4: bash heredoc inside a tool_use command input
    # (cat << 'EOF' ... EOF) — non-deterministic, last resort.
    tool_uses = [ev for ev in all_events if ev.get('type') == 'tool_use']
    for tu in tool_uses:
        part = tu.get('part', {})
        state = part.get('state', {})
        inp = state.get('input', {})
        cmd = inp.get('command', '')
        if not cmd:
            continue
        for delim in ['JSONEOF', 'EOF', 'HEREDOC', 'JSON']:
            if delim in cmd:
                chunks = cmd.split(delim)
                if len(chunks) >= 2:
                    heredoc = chunks[1].strip()
                    if heredoc:
                        candidates.append(
                            _strip_markdown_code_fences(heredoc))

    return candidates


def _strip_markdown_code_fences(text: str) -> str:
    """Remove ```json ... ``` or ``` ... ``` fences."""
    text = text.strip()
    # Match ```json\n...\n``` or ```\n...\n```
    m = re.search(r'```(?:json)?\s*\n(.+?)\n```', text, re.DOTALL)
    if m:
        return m.group(1).strip()
    # Try without newline after fence
    m = re.search(r'```(?:json)?\s*(.+?)\s*```', text, re.DOTALL)
    if m:
        return m.group(1).strip()
    return text


def _repair_llm_json(text: str) -> str:
    """
    Repair common LLM JSON structural errors.

    LLMs often close the `steps` array prematurely:
      ..."]},  "assumptions": ...
    instead of:
      ..."],  "assumptions": ...

    The "]" already closes the array; the "}" is an erroneous object-close
    placed before the comma. Replace "]}," with "]," to remove the stray "}".
    """
    # Replace ]}, (with optional whitespace) with ],
    text = re.sub(r'\]\}\s*,', r'],', text)
    return text


def _validate_sections(data: dict) -> bool:
    """All four sections must be present and non-empty."""
    for key in ["overview", "steps", "assumptions", "output_files"]:
        if key not in data or not data[key]:
            return False
    return True


def _extract_from_headings(text: str) -> dict:
    """Extract plan sections from markdown headings."""
    result = {
        "overview": "",
        "steps": [],
        "assumptions": [],
        "output_files": [],
    }

    # Split by headings
    sections = re.split(r'^##\s+', text, flags=re.MULTILINE)

    current_key = None
    for section in sections:
        lines = section.strip().split('\n')
        if not lines:
            continue

        heading = lines[0].strip().lower()
        content = '\n'.join(lines[1:]).strip()

        if 'overview' in heading or 'summary' in heading:
            current_key = 'overview'
            result['overview'] = content
        elif 'step' in heading:
            current_key = 'steps'
            result['steps'] = _parse_list(content)
        elif 'assumption' in heading:
            current_key = 'assumptions'
            result['assumptions'] = _parse_list(content)
        elif 'output' in heading or 'file' in heading:
            current_key = 'output_files'
            result['output_files'] = _parse_list(content)

    return result


def _parse_list(text: str) -> list[str]:
    """Parse a markdown list or comma-separated values into a list."""
    items = []
    for line in text.strip().split('\n'):
        line = line.strip()
        if not line:
            continue
        # Remove list markers: - , * , 1. , 2. , etc.
        line = re.sub(r'^[-*]|\d+\.\s*', '', line).strip()
        if line:
            items.append(line)
    if not items and ',' in text:
        # Fallback: comma-separated
        items = [x.strip() for x in text.split(',') if x.strip()]
    return items


def _build_canonical(harness_name: str, data: dict, status: str,
                     exit_code: int, duration: float) -> dict:
    """Assemble the canonical output dict."""
    return {
        "harness": harness_name,
        "status": status,
        "plan_sections": {
            "overview": data.get("overview", ""),
            "steps": data.get("steps", []),
            "assumptions": data.get("assumptions", []),
            "output_files": data.get("output_files", []),
        },
        "exit_code": exit_code,
        "duration_s": round(duration, 2),
    }
