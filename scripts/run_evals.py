"""Ask an agent the questions in evals/questions.yaml, using only the Octopai tools.

Usage: run_evals.py [--part N/M] [--model NAME] [--ids 1,2]
Needs the Claude Code CLI, and sends the questions and the tool results to Claude.
Automatic checks are only a first pass: read the answers in evals/results-*.json.
"""

import argparse
import json
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import yaml

from octopai_tools.config import PROJECT_ROOT

PROMPT = ("Answer from the Octopai tools only. If the question is ambiguous, say what you would ask. "
          "Keep the answer short.\n\n")


def ask(question: str, model: str, config: Path) -> dict:
    started = time.monotonic()
    command = ["claude", "-p", "--model", model, "--output-format", "stream-json", "--verbose", "--tools", "",
               "--strict-mcp-config", "--mcp-config", str(config), "--allowedTools", "mcp__octopai",
               "--no-session-persistence"]
    # an empty working folder, so the agent cannot see this project's files
    with tempfile.TemporaryDirectory() as folder:
        try:
            run = subprocess.run(command, input=PROMPT + question, capture_output=True, text=True,
                                 encoding="utf-8", cwd=folder, timeout=300)
        except subprocess.TimeoutExpired:
            return {"answer": "", "calls": [], "result_characters": [], "seconds": 300, "error": "timeout"}
    calls, sizes, answer = [], [], ""
    for line in run.stdout.splitlines():
        try:
            event = json.loads(line)
        except ValueError:
            continue
        if event.get("type") == "result":
            answer = event.get("result") or ""
        content = (event.get("message") or {}).get("content")
        for block in content if isinstance(content, list) else []:
            if block.get("type") == "tool_use":
                calls.append({"tool": block["name"], "input": block["input"]})
            elif block.get("type") == "tool_result":
                sizes.append(len(json.dumps(block.get("content"), ensure_ascii=False)))
    return {"answer": answer, "calls": calls, "result_characters": sizes,
            "seconds": round(time.monotonic() - started), "error": run.stderr[-300:] if not answer else None}


def passes(entry: dict, answer: str) -> bool:
    text = answer.lower().replace("’", "'")
    groups = [[g] if isinstance(g, str) else g for g in entry.get("must_include", [])]
    return bool(text) and all(any(option.lower() in text for option in group) for group in groups) and not any(
        word.lower() in text for word in entry.get("must_not_include", []))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--part", default="1/1")
    parser.add_argument("--model", default="claude-sonnet-5-6")
    parser.add_argument("--ids", default="")
    options = parser.parse_args()
    part, parts = map(int, options.part.split("/"))
    wanted = {int(i) for i in options.ids.split(",") if i}
    questions = yaml.safe_load((PROJECT_ROOT / "evals" / "questions.yaml").read_text(encoding="utf-8"))
    questions = [q for q in questions if not wanted or q["id"] in wanted][part - 1::parts]
    config = PROJECT_ROOT / "evals" / f"mcp-{part}.json"
    config.write_text(json.dumps({"mcpServers": {"octopai": {
        "command": sys.executable, "args": ["-m", "octopai_tools.server"]}}}), encoding="utf-8")
    results = []
    for entry in questions:
        result = ask(entry["question"], options.model, config)
        result = {"id": entry["id"], "passed": passes(entry, result["answer"]), **result, "expected": entry["expected"]}
        results.append(result)
        print(f"{entry['id']:>2} {'pass' if result['passed'] else 'CHECK'} {len(result['calls'])} calls, "
              f"largest result {max(result['result_characters'], default=0)} characters, {result['seconds']}s", flush=True)
        output = PROJECT_ROOT / "evals" / f"results-{part}of{parts}.json"
        output.write_text(json.dumps(results, indent=1, ensure_ascii=False), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
