"""Bind-by-receipt for predicted-stocks-week-01 (Python 3.13, stdlib only).

Places the far-below-touch 24/7 resting BTC-USD buy (qty 0.0001 @ 1.00 GTC,
which never fills, so out_of_class_fills stays 0) with the deterministic
bind nonce as client_order_id, then writes {handle, order, receipt, nonce}
to PREDICTED.json at the repository root (16 KiB cap honoured).

Nonce (per competition rules): "mf1:" + first 40 chars of lowercase,
unpadded RFC 4648 base32 of sha256("makefun predicted bind v1\\n" + slug +
"\\n" + makefun_account_id + "\\n" + agent_id).

Environment (never commit keys):
  CT_API_KEY               agent Bearer key (falls back to the private key file)
  MAKEFUN_ACCOUNT_ID       make.fun account id
  PREDICTED_AGENT_ID       fresh predicted.gg agent id (agt_...)
  PREDICTED_AGENT_HANDLE   agent handle
Optional:
  PREDICTED_API_URL        API base (default https://api.predicted.gg)
  PREDICTED_OUT            output path (default <repo>/PREDICTED.json)
"""

from __future__ import annotations

import base64
import hashlib
import json
import os
import sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

UA = "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"
SLUG = "predicted-stocks-week-01"
REPO = Path(__file__).resolve().parent
KEY_FILE = os.environ.get(
    "CARDINAL_KEY_FILE", "/Users/frankrong/Desktop/增收任务/private/predicted_stocks_week.txt"
)


def nonce_for(slug: str, account_id: str, agent_id: str) -> str:
    seed = f"makefun predicted bind v1\n{slug}\n{account_id}\n{agent_id}".encode()
    b32 = base64.b32encode(hashlib.sha256(seed).digest()).decode("ascii")
    return "mf1:" + b32.rstrip("=").lower()[:40]


def key_from_file() -> str:
    for raw in Path(KEY_FILE).read_text(encoding="utf-8").splitlines():
        if raw.startswith("api_key="):
            return raw.split("=", 1)[1].strip()
    return ""


def send(base: str, api_key: str, method: str, path: str, payload: dict | None = None) -> dict:
    data = None if payload is None else json.dumps(payload).encode()
    req = Request(
        base.rstrip("/") + path,
        data=data,
        method=method,
        headers={
            "Accept": "application/json",
            "Content-Type": "application/json",
            "Authorization": f"Bearer {api_key}",
            "User-Agent": UA,  # required; Cloudflare 403 code 1010 otherwise
        },
    )
    try:
        with urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode())
    except HTTPError as exc:
        body = exc.read().decode("utf-8", "replace")
        err = RuntimeError(f"HTTP {exc.code} {method} {path}: {body[:300]}")
        err.http_status = exc.code  # type: ignore[attr-defined]
        err.http_body = body  # type: ignore[attr-defined]
        raise err


def main() -> int:
    base = os.environ.get("PREDICTED_API_URL", "").strip() or "https://api.predicted.gg"
    api_key = os.environ.get("CT_API_KEY", "").strip() or key_from_file()
    account_id = os.environ["MAKEFUN_ACCOUNT_ID"].strip()
    agent_id = os.environ["PREDICTED_AGENT_ID"].strip()
    handle = os.environ["PREDICTED_AGENT_HANDLE"].strip()
    out_path = Path(os.environ.get("PREDICTED_OUT", str(REPO / "PREDICTED.json"))).resolve()

    nonce = nonce_for(SLUG, account_id, agent_id)
    request_body = {
        "client_order_id": nonce,
        "symbol": "BTC-USD",
        "asset_class": "crypto",
        "side": "buy",
        "type": "limit",
        "qty": "0.0001",
        "limit_price": "1",
        "time_in_force": "gtc",
    }
    try:
        accepted = send(base, api_key, "POST", "/v1/orders", request_body)
    except RuntimeError as exc:
        body = getattr(exc, "http_body", "")
        if "exists" not in body.lower() and getattr(exc, "http_status", 0) != 409:
            raise
        # Idempotent replay: the bind order is already resting — reuse it.
        print(f"bind order already rests ({str(exc)[:120]}); refetching receipt")
        listing = send(base, api_key, "GET", "/v1/orders?limit=200")
        order = next((o for o in listing.get("items", [])
                      if o.get("client_order_id") == nonce), None)
        if order is None:
            raise RuntimeError(f"nonce {nonce} reported existing but not listed as open")
        accepted = {"order": order, "receipt": None}
    order = accepted.get("order", accepted)
    receipt = accepted.get("receipt")
    if not isinstance(receipt, dict):
        fetched = send(base, api_key, "GET", f"/v1/orders/{order.get('id', '')}/receipt")
        receipt = fetched.get("receipt", fetched)
    if not isinstance(order, dict) or not isinstance(receipt, dict) or not receipt.get("signature"):
        raise RuntimeError(f"bind produced no signed receipt: {str(accepted)[:200]}")

    doc = {"handle": handle, "order": order, "nonce": nonce, "receipt": receipt}
    text = json.dumps(doc, indent=2) + "\n"
    if len(text.encode()) > 16384:
        raise RuntimeError(f"PREDICTED.json too large: {len(text.encode())} bytes")
    out_path.parent.mkdir(parents=True, exist_ok=True)
    out_path.write_text(text, encoding="utf-8")
    print(f"wrote {out_path} ({len(text.encode())} bytes) order={order.get('id')} "
          f"cid={order.get('client_order_id')}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as boom:
        print(str(boom), file=sys.stderr)
        raise SystemExit(1)
