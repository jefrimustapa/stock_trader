#!/usr/bin/env python3
"""Lightweight CLI helper for Trade agents to fetch cycle context and submit deliberations."""

import argparse
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path


def _http_json(
    method: str,
    url: str,
    headers: dict,
    body: dict | None = None,
    timeout: int = 30,
) -> tuple[int, dict | str]:
    data = None
    req_headers = dict(headers)
    if body is not None:
        data = json.dumps(body).encode("utf-8")
        req_headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=req_headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, raw
    except urllib.error.HTTPError as err:
        raw = err.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {err.code} from {url}: {raw[:500]}") from err
    except urllib.error.URLError as err:
        raise RuntimeError(f"Connection error for {url}: {err.reason}") from err


def cmd_fetch(args: argparse.Namespace) -> int:
    secret = os.environ.get("PAPERCLIP_BRIDGE_SECRET", "").strip()
    if not secret:
        print("ERROR: PAPERCLIP_BRIDGE_SECRET is not set", file=sys.stderr)
        return 2
    if args.url:
        url = args.url
    elif args.cycle_id and args.agent:
        qs = urllib.parse.urlencode({"cycle_id": args.cycle_id, "agent": args.agent})
        url = f"{args.base_url.rstrip('/')}/api/v1/agents/cycle-context?{qs}"
    else:
        print("ERROR: Provide --url or both --cycle-id and --agent", file=sys.stderr)
        return 2
    status, payload = _http_json("GET", url, {"Authorization": f"Bearer {secret}"})
    out_text = json.dumps(payload, separators=(",", ":")) if isinstance(payload, dict) else str(payload)
    if args.out:
        Path(args.out).write_text(out_text, encoding="utf-8")
    print(out_text)
    return 0 if 200 <= status < 300 else 1


def cmd_submit(args: argparse.Namespace) -> int:
    secret = os.environ.get("PAPERCLIP_BRIDGE_SECRET", "").strip()
    if not secret:
        print("ERROR: PAPERCLIP_BRIDGE_SECRET is not set", file=sys.stderr)
        return 2

    if args.file == "-":
        raw_input = sys.stdin.read()
    else:
        file_path = Path(args.file)
        if not file_path.is_file():
            print(f"ERROR: Payload file not found: {args.file}", file=sys.stderr)
            return 2
        raw_input = file_path.read_text(encoding="utf-8")

    try:
        payload = json.loads(raw_input)
    except json.JSONDecodeError as exc:
        print(f"ERROR: Invalid JSON in {args.file}: {exc}", file=sys.stderr)
        return 2

    bridge_status, bridge_resp = _http_json(
        "POST",
        args.url,
        {"Authorization": f"Bearer {secret}"},
        body=payload,
    )

    result = {"bridge_status": bridge_status, "bridge_response": bridge_resp}

    api_url = os.environ.get("PAPERCLIP_API_URL", "").strip().rstrip("/")
    api_key = os.environ.get("PAPERCLIP_API_KEY", "").strip()
    task_id = os.environ.get("PAPERCLIP_TASK_ID", "").strip()
    run_id = os.environ.get("PAPERCLIP_RUN_ID", "").strip()

    if not args.no_done and api_url and api_key and task_id:
        pc_headers = {"Authorization": f"Bearer {api_key}"}
        if run_id:
            pc_headers["X-Paperclip-Run-Id"] = run_id
        comment = args.done_comment or f"Submitted deliberation to {args.url}"
        pc_status, _ = _http_json(
            "PATCH",
            f"{api_url}/api/issues/{task_id}",
            pc_headers,
            body={"status": "done", "comment": comment},
        )
        result["paperclip_status"] = pc_status

    print(json.dumps(result, separators=(",", ":")))
    return 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Trade agent CLI helper")
    sub = parser.add_subparsers(dest="command", required=True)

    p_fetch = sub.add_parser("fetch", help="Fetch cycle-context JSON")
    p_fetch.add_argument("--url", default="")
    p_fetch.add_argument("--cycle-id", default="")
    p_fetch.add_argument("--agent", default="")
    p_fetch.add_argument("--base-url", default="http://mcp-bridge:8000")
    p_fetch.add_argument("--out", default="")
    p_fetch.set_defaults(func=cmd_fetch)

    p_submit = sub.add_parser("submit", help="Submit deliberation JSON and mark Paperclip task done")
    p_submit.add_argument("--url", required=True)
    p_submit.add_argument("--file", required=True)
    p_submit.add_argument("--done-comment", default="")
    p_submit.add_argument("--no-done", action="store_true")
    p_submit.set_defaults(func=cmd_submit)

    args = parser.parse_args(argv)
    try:
        return args.func(args)
    except RuntimeError as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
