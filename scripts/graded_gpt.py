"""Single synthetic Responses API integration probe. No benchmark access or dispatch.

Run from repository root with python -m scripts.graded_gpt --offline.
--check-access is a read-only model lookup. --live-synthetic permits ONE
small generation in this checkout. Never retries, even after an uncertain call.
"""
import argparse
from hashlib import sha256
import http.client
import json
from pathlib import Path
import re
import sys
from urllib.parse import urlparse
from urllib.request import getproxies

from design.graded_bridge import synthetic_replay
from design.proposal_space import SEEDS, encode

ROOT = Path(__file__).resolve().parents[1]
SLOT = ROOT / "artifacts" / "graded-gpt" / "synthetic-v1"
MODEL = "gpt-5.4-mini-2026-03-17"
LIMIT = 384


def read_key():
    # Never inspect unrelated env files or switch projects via a shell fallback.
    path = ROOT / ".env.local"
    if path.is_symlink() or not path.is_file():
        raise ValueError("missing_project_credentials")
    entries = re.findall(r"(?m)^\s*(?:export\s+)?OPENAI_API_KEY\s*=\s*([^\s#]+)",
                         path.read_text(encoding="utf-8-sig"))
    if len(entries) != 1:
        raise ValueError("ambiguous_project_credentials")
    key = entries[0].strip("'\"")
    if not re.fullmatch(r"sk-[A-Za-z0-9_-]{16,}", key):
        raise ValueError("invalid_project_credentials")
    return key


def request_body():
    """Constrained fixture only. No file, history, worktree or user text inputs."""
    leaf = dict(type="array", items={"type":"integer"}, minItems=6, maxItems=6)
    schema = dict(type="object", properties={"M":leaf, "E":leaf},
                  required=["M","E"], additionalProperties=False)
    prompt = ("Synthetic JSON interface test, no optimization. Frozen parent "
              + encode(SEEDS[1]).decode("ascii") +
              ". Apply exactly one unit transfer within M from its first weight "
              "to its second. Keep all other entries and all of E unchanged. "
              "Return the full child object with two arrays of six integers each.")
    return dict(model=MODEL, store=False, max_output_tokens=LIMIT,
                reasoning={"effort":"none"}, input=prompt,
                text={"format":dict(type="json_schema", name="synthetic_transfer_v1",
                                    strict=True, schema=schema)})


def transport(key, body=None):
    """Verified TLS to OpenAI only. Optionally honor an OS loopback HTTP tunnel."""
    host = "api.openai.com"
    proxy = urlparse(getproxies().get("https", ""))
    if proxy.scheme == "http" and proxy.hostname in ("127.0.0.1", "localhost", "::1") and not proxy.username:
        conn = http.client.HTTPSConnection(proxy.hostname, proxy.port or 80, timeout=45)
        conn.set_tunnel(host, 443)
    else:
        conn = http.client.HTTPSConnection(host, timeout=45)
    try:
        headers = {"Authorization":"Bearer "+key, "Content-Type":"application/json"}
        if body is None:
            conn.request("GET", "/v1/models/"+MODEL, headers=headers)
        else:
            conn.request("POST", "/v1/responses", body, headers)
        res = conn.getresponse()
        raw = res.read(262145)
        if not 200 <= res.status < 300:
            return res.status, None
        if len(raw) > 262144:
            raise ValueError("response_size")
        return res.status, json.loads(raw)
    finally:
        conn.close()


def parse_response(data):
    if (type(data) is not dict or data.get("status") != "completed" or data.get("error")
            or data.get("model") != MODEL or type(data.get("output")) is not list):
        raise ValueError("not_completed_or_wrong_model")
    messages = []
    for item in data["output"]:
        if type(item) is not dict:
            raise ValueError("output")
        if item.get("type") == "reasoning":
            continue
        if item.get("type") != "message" or item.get("role") != "assistant" or item.get("status") != "completed":
            raise ValueError("unexpected_item")
        messages.append(item.get("content"))
    if (len(messages) != 1 or type(messages[0]) is not list or len(messages[0]) != 1
            or type(messages[0][0]) is not dict or messages[0][0].get("type") != "output_text"):
        raise ValueError("refusal_or_ambiguous_text")
    payload = messages[0][0].get("text")
    if type(payload) is not str:
        raise ValueError("text")
    usage = data.get("usage")
    keys = ("input_tokens","output_tokens","total_tokens")
    if (type(usage) is not dict or any(type(usage.get(k)) is not int or usage[k]<0 for k in keys)
            or usage["input_tokens"] + usage["output_tokens"] != usage["total_tokens"]):
        raise ValueError("usage")
    result = synthetic_replay(payload.encode("utf8"))
    if result["rule"] != dict(SEEDS[1], M=[2,2,1,1,2,0]) or not result["changed"]:
        raise ValueError("wrong_edit")
    return dict(result, model=MODEL, status="verified_synthetic",
                usage={k:usage[k] for k in keys})


def write_new(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, sort_keys=True, allow_nan=False)


def submit_once(folder, key, send=transport):
    """Atomic directory reservation. Crashes leave a blocking private marker."""
    body = json.dumps(request_body(), sort_keys=True, separators=(",",":")).encode("ascii")
    folder.mkdir(parents=True, exist_ok=False)
    ticket = dict(scope="synthetic_only", model=MODEL, limit=LIMIT,
                  request_sha256=sha256(body).hexdigest(), dispatch_enabled=False)
    write_new(folder/"reserved.json",ticket)
    try:
        code, receipt = send(key,body)
        if code != 200:
            result = dict(status="http_error" if 400 <= code < 500 else "unresolved", http=code)
        else:
            # Keep only the provider response in the private, ignored slot.
            write_new(folder/"response.json",receipt)
            try:
                result = parse_response(receipt)
            except (ValueError, TypeError, OverflowError):
                result = dict(status="invalid_response")
    except (OSError, http.client.HTTPException, ValueError):
        result = dict(status="unresolved")
    outcome = dict(ticket, **result)
    write_new(folder/"outcome.json",outcome)
    return outcome


def verify_local(folder=SLOT):
    """Replay a private receipt with the exact original request template. No network."""
    report = parse_response(json.loads((folder/"response.json").read_bytes()))
    body = json.dumps(request_body(),sort_keys=True,separators=(",",":")).encode("ascii")
    ticket = dict(scope="synthetic_only", model=MODEL, limit=LIMIT,
                  request_sha256=sha256(body).hexdigest(), dispatch_enabled=False)
    if (ticket != json.loads((folder/"reserved.json").read_bytes()) or
            dict(ticket, **report) != json.loads((folder/"outcome.json").read_bytes())):
        raise ValueError("receipt_binding")
    return report


def main():
    opts = argparse.ArgumentParser()
    group = opts.add_mutually_exclusive_group(required=True)
    for flag in ("offline","check-access","live-synthetic","verify"):
        group.add_argument("--"+flag,action="store_true")
    args = opts.parse_args()
    if args.offline:
        report = synthetic_replay(encode(dict(SEEDS[1], M=[2,2,1,1,2,0])))
        report["status"] = "offline_fixture"
    elif args.verify:
        report = verify_local()
    elif args.check_access:
        status, info = transport(read_key())
        print(json.dumps(dict(http=status, model_verified=bool(info and info.get("id")==MODEL))))
        return 0 if info and info.get("id")==MODEL else 2
    else:
        report = submit_once(SLOT,read_key())
    print(json.dumps(report,sort_keys=True))
    return 0 if report["status"] in ("verified_synthetic","offline_fixture") else 2


if __name__=="__main__":
    try:
        sys.exit(main())
    except FileExistsError:
        sys.exit("Synthetic slot already reserved. No automatic retry.")
    except (OSError, http.client.HTTPException, ValueError, KeyError) as err:
        sys.exit("Probe stopped: "+type(err).__name__)
