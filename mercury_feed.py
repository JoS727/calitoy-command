"""
mercury_feed.py — read-only Mercury bank overlay for Cost Control.

Pulls REAL booked financials from Joss's Mercury account:
  - total bank balance (sum of currentBalance across all accounts)
  - month-to-date real spend (sum of abs(amount) for amount<0, this calendar month)
  - month-to-date real inflow (sum of positive amounts) as a bonus
Caches to .mercury_cache.json (~15 min TTL) so page loads don't hammer the API.

HARD RULES:
  - token is READ-ONLY; never printed, logged or echoed.
  - any failure (missing token / API error) returns {ok: False, error: ...};
    the caller ALWAYS falls back to estimates. This module never raises to the
    caller and never 500s the page.
"""
import json
import os
import time
import datetime as dt
import urllib.request
import urllib.error

ROOT = os.path.dirname(os.path.abspath(__file__))
SECRETS_PATH = os.path.expanduser("~/.config/abacusai_auth_secrets.json")
CACHE_PATH = os.path.join(ROOT, ".mercury_cache.json")
BASE_URL = "https://api.mercury.com/api/v1"
CACHE_TTL = 15 * 60  # 15 minutes
_HTTP_TIMEOUT = 8.0


def _now():
    return dt.datetime.now(dt.timezone.utc)


def _iso(ts=None):
    return (ts or _now()).isoformat()


def _round(x, n=2):
    try:
        return round(float(x), n)
    except Exception:
        return 0.0


def _read_token():
    """Defensive lookup under MERCURY or mercury. Returns token string or ''.
    The value is never logged or returned to any caller."""
    try:
        with open(SECRETS_PATH) as f:
            d = json.load(f)
    except Exception:
        return ""
    node = d.get("MERCURY") or d.get("mercury") or {}
    return ((node.get("secrets", {}) or {}).get("api_token", {}) or {}).get("value", "") or ""


def _get(path, token):
    req = urllib.request.Request(
        BASE_URL + path,
        headers={"Authorization": "Bearer " + token,
                 "User-Agent": "calitoy-command"})
    with urllib.request.urlopen(req, timeout=_HTTP_TIMEOUT) as r:
        return json.loads(r.read().decode())


# --------------------------------------------------------------------------- #
#  cache
# --------------------------------------------------------------------------- #
def _read_cache():
    try:
        with open(CACHE_PATH) as f:
            c = json.load(f)
        if (time.time() - float(c.get("_cached_at", 0))) < CACHE_TTL:
            data = dict(c.get("data") or {})
            if data.get("ok"):
                data["cached"] = True
                return data
    except Exception:
        pass
    return None


def _write_cache(data):
    try:
        with open(CACHE_PATH, "w") as f:
            json.dump({"_cached_at": time.time(), "data": data}, f)
    except Exception:
        pass  # cache is best-effort; never fatal


# --------------------------------------------------------------------------- #
#  main
# --------------------------------------------------------------------------- #
def get_mercury_finance(force=False):
    """Return {ok, total_balance_usd, accounts:[{name,balance}], mtd_spend_usd,
    mtd_inflow_usd, as_of, cached} or {ok:False, error}. Never raises."""
    if not force:
        cached = _read_cache()
        if cached is not None:
            return cached

    token = _read_token()
    if not token:
        return {"ok": False, "error": "mercury token not configured"}

    try:
        acc_resp = _get("/accounts", token)
        accounts = acc_resp.get("accounts", []) or []
    except urllib.error.HTTPError as e:
        return {"ok": False, "error": f"accounts http {e.code}"}
    except Exception as e:
        return {"ok": False, "error": f"accounts: {str(e)[:80]}"}

    total_balance = 0.0
    acc_list = []
    for a in accounts:
        bal = a.get("currentBalance")
        try:
            bal = float(bal) if bal is not None else 0.0
        except Exception:
            bal = 0.0
        total_balance += bal
        acc_list.append({"name": a.get("name") or a.get("id") or "account",
                         "balance": _round(bal, 2)})

    # month-to-date spend/inflow across all accounts
    first_of_month = _now().replace(day=1).strftime("%Y-%m-%d")
    mtd_spend = 0.0
    mtd_inflow = 0.0
    tx_ok = True
    for a in accounts:
        aid = a.get("id")
        if not aid:
            continue
        try:
            tx_resp = _get(f"/account/{aid}/transactions?limit=500&start={first_of_month}",
                           token)
        except Exception:
            tx_ok = False
            continue
        for t in tx_resp.get("transactions", []) or []:
            amt = t.get("amount")
            try:
                amt = float(amt)
            except Exception:
                continue
            if amt < 0:
                mtd_spend += abs(amt)
            elif amt > 0:
                mtd_inflow += amt

    data = {
        "ok": True,
        "total_balance_usd": _round(total_balance, 2),
        "accounts": acc_list,
        "mtd_spend_usd": _round(mtd_spend, 2),
        "mtd_inflow_usd": _round(mtd_inflow, 2),
        "as_of": _iso(),
        "cached": False,
        "read_only": True,
    }
    if not tx_ok:
        data["partial"] = "some transaction pages failed; spend may be understated"
    _write_cache(data)
    return data


if __name__ == "__main__":
    # quick test — prints JSON; NEVER prints the token
    out = get_mercury_finance(force=True)
    print(json.dumps(out, indent=2))
