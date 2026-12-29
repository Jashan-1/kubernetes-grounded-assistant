"""./ask "question" prints one JSON object on stdout. Everything else goes to stderr."""

import argparse
import json
import sys

from kdocs.answer import ProviderError, answer, load_config
from kdocs.retrieve import connect


def main():
    parser = argparse.ArgumentParser(prog="ask")
    parser.add_argument("--config", default="draft", help="a file in configs/, without .toml")
    parser.add_argument("question")
    args = parser.parse_args()
    code = 0
    try:
        if not args.question.strip():
            raise ValueError("the question is empty")
        result, trace = answer(connect(), args.question, load_config(args.config))
        print(f"{trace['outcome']} in {trace['total_ms']:.0f} ms, ${trace['cost']:.6f}", file=sys.stderr)
    except ProviderError as e:
        print(e, file=sys.stderr)
        result, code = {"answer": "Error: the language model could not be reached. Please try again.", "quotes": []}, 1
    except Exception as e:  # stdout must stay valid JSON whatever happens
        print(f"{type(e).__name__}: {e}", file=sys.stderr)
        result, code = {"answer": f"Error: {e}", "quotes": []}, 1
    sys.stdout.reconfigure(encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return code


if __name__ == "__main__":
    sys.exit(main())
