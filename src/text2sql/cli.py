"""t2s setup | t2s ask "..." | t2s demo"""

import argparse
import json
import subprocess
import sys
import urllib.error
import urllib.request

from text2sql import config, loader, pipeline


def pull_local_model() -> None:
    url = config.OPENAI_BASE_URL.removesuffix("/v1") + "/api/pull"
    body = json.dumps({"model": config.LLM_MODEL, "stream": False}).encode()
    print(f"No ANTHROPIC_API_KEY: using the local model {config.LLM_MODEL} through Ollama ...")
    try:
        urllib.request.urlopen(urllib.request.Request(url, body), timeout=1800).read()
    except urllib.error.URLError as e:
        sys.exit(f"Ollama is not reachable ({e.reason}). Start it with `ollama serve`, then retry.")


def main() -> None:
    parser = argparse.ArgumentParser(prog="t2s")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("setup", help="download the data, load PostgreSQL, fetch the local model")
    ask = commands.add_parser("ask", help="ask one question in the terminal")
    ask.add_argument("question")
    commands.add_parser("demo", help="open the web demo")
    args = parser.parse_args()

    if args.command == "setup":
        loader.download()
        for table, rows in loader.load().items():
            print(f"  {table:28} {rows:>9,} rows")
        if config.LLM_PROVIDER != "anthropic" and "localhost" in config.OPENAI_BASE_URL:
            pull_local_model()
        print("Ready. Try: uv run t2s demo")
    elif args.command == "ask":
        answer = pipeline.ask(args.question)
        if answer.status != "answered":
            sys.exit(f"[{answer.status}] {answer.message}")
        print(answer.sql, "\n")
        print(" | ".join(answer.columns))
        for row in answer.rows[:20]:
            print(" | ".join(str(v) for v in row))
        e = answer.explanation
        print("\nTables:", ", ".join(e.tables))
        if e.filters:
            print("Filters:", "; ".join(e.filters))
        for note in e.assumptions:
            print("Assumption:", note)
    else:
        app = config.ROOT / "app.py"
        # Streamlit listens on every network interface by default; a local demo should not.
        command = [sys.executable, "-m", "streamlit", "run", str(app), "--server.address=localhost"]
        sys.exit(subprocess.call(command))
