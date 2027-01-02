"""Model API pricing resolver and run cost calculator for PolyArt Benchmark.

Resolution order for each model:
1. Authoritative provider-reported USD cost from the live agent stream (if > 0).
2. Local Pi provider API pricing from `~/.pi/agent/models.json` and
   `~/.pi/agent/models-store.json` (when non-zero API rates are present).
3. OpenRouter public pricing catalog (`https://openrouter.ai/api/v1/models`),
   cached locally under `.captures/openrouter-pricing.json` (24h TTL).
"""

import json
import os
import re
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
OPENROUTER_MODELS_URL = "https://openrouter.ai/api/v1/models"
OPENROUTER_CACHE_TTL_S = 24 * 3600
OPENROUTER_FAIL_BACKOFF_S = 300
PI_PRICING_TTL_S = 60.0

_LOCK = threading.Lock()
_PI_CACHE = {"ts": 0.0, "key": None, "data": None}
_OR_CACHE = {"ts": 0.0, "failed_ts": 0.0, "fetching": False, "data": None, "index": None}

_PLACEHOLDER_MODELS = {
    "",
    "unknown",
    "local model",
    "multi-engine race",
    "demo",
    "demo simulator",
    "demo voxel simulator",
    "demo 16x voxel cluster",
}

_PROVIDER_TO_OR_VENDOR = {
    "mistral": "mistralai",
    "mistralai": "mistralai",
    "openai": "openai",
    "openai-codex": "openai",
    "codex": "openai",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "google": "google",
    "google-ai-ultra": "google",
    "gemini": "google",
    "agy": "google",
    "deepseek": "deepseek",
    "qwen": "qwen",
    "qwen-token-plan-individual": "qwen",
    "moonshotai": "moonshotai",
    "moonshotai-cn": "moonshotai",
    "zai": "z-ai",
    "zai-anthropic": "z-ai",
    "minimax": "minimax",
    "stepfun": "stepfun",
    "xai": "x-ai",
}

_LOCAL_PREFIXES = (
    "ddalcu/",
    "mlx-community/",
    "meta-models/",
    "huggingface/",
    "mtplx-",
)

_QUANT_SUFFIX_RE = re.compile(
    r"(?:-(?:nvfp4|fp8|fp4|bf16|fp16|int8|int4|q4|q6|q8|8bit|4bit|6bit"
    r"|mlx(?:-8bit|-4bit|-serve(?:-lossless)?)?|oq6e(?:-mtp)?|lossless"
    r"|weightless|macmini|optimized-quality))+$",
    re.I,
)


def _safe_float(val):
    if val is None or isinstance(val, bool):
        return None
    try:
        num = float(val)
        if num != num or num < 0 or num > 1e6:
            return None
        return num
    except (TypeError, ValueError):
        return None


def _normalize_cost_dict(raw_cost, *, per_token=False, source="", matched_id="", provider=""):
    """Normalize a pricing dict into USD per 1M tokens (`input`, `output`, `cache_read`, `cache_write`)."""
    if not isinstance(raw_cost, dict):
        return None
    mult = 1_000_000.0 if per_token else 1.0
    inp = _safe_float(raw_cost.get("prompt") if per_token else raw_cost.get("input"))
    out = _safe_float(raw_cost.get("completion") if per_token else raw_cost.get("output"))
    if inp is None and out is None:
        return None
    inp = round((inp or 0.0) * mult, 6)
    out = round((out or 0.0) * mult, 6)
    if inp <= 0.0 and out <= 0.0:
        return None
    cr_raw = _safe_float(
        raw_cost.get("input_cache_read")
        if per_token
        else raw_cost.get("cacheRead", raw_cost.get("cache_read"))
    )
    cw_raw = _safe_float(
        raw_cost.get("input_cache_write")
        if per_token
        else raw_cost.get("cacheWrite", raw_cost.get("cache_write"))
    )
    cache_read = round(cr_raw * mult, 6) if cr_raw is not None else inp
    cache_write = round(cw_raw * mult, 6) if cw_raw is not None else 0.0
    return {
        "input": inp,
        "output": out,
        "cache_read": cache_read,
        "cache_write": cache_write,
        "currency": "USD",
        "unit": "per_1m_tokens",
        "source": source,
        "matched_id": matched_id,
        **({"provider": provider} if provider else {}),
    }


def _norm_key(text):
    s = str(text or "").strip().lower()
    if not s:
        return ""
    for pref in _LOCAL_PREFIXES:
        if s.startswith(pref):
            s = s[len(pref) :]
    if "/" in s:
        s = s.split("/", 1)[1]
    s = s.split(":", 1)[0]
    s = _QUANT_SUFFIX_RE.sub("", s)
    s = re.sub(r"[._\s]+", "-", s)
    s = re.sub(r"-+", "-", s).strip("-")
    return s


def _strip_variant_tail(norm_s):
    s = norm_s
    for suf in ("-latest", "-preview", "-exp", "-0"):
        if s.endswith(suf) and len(s) > len(suf) + 2:
            s = s[: -len(suf)]
    return s


def _is_placeholder_model(model_name):
    low = str(model_name or "").strip().lower()
    if not low or low in _PLACEHOLDER_MODELS:
        return True
    if low.startswith("demo ") or " vs " in low:
        return True
    return False


def _pi_agent_dirs(root=ROOT):
    dirs = []
    env_dir = os.environ.get("PI_CODING_AGENT_DIR")
    if env_dir:
        dirs.append(Path(env_dir).expanduser())
    root_p = Path(root)
    dirs.append(root_p)
    dirs.append(root_p / ".pi" / "agent")
    dirs.append(Path.home() / ".pi" / "agent")
    out = []
    seen = set()
    for d in dirs:
        k = str(d)
        if k not in seen:
            seen.add(k)
            out.append(d)
    return out


def load_pi_pricing_catalog(root=ROOT, explicit_models_path=None, force_refresh=False):
    """Load non-zero API prices from Pi's models.json and models-store.json."""
    cache_key = (
        str(root),
        str(explicit_models_path or ""),
        os.environ.get("PI_CODING_AGENT_DIR") or "",
    )
    now = time.monotonic()
    with _LOCK:
        if (
            not force_refresh
            and _PI_CACHE["data"] is not None
            and _PI_CACHE["key"] == cache_key
            and (now - _PI_CACHE["ts"]) < PI_PRICING_TTL_S
        ):
            return _PI_CACHE["data"]

    by_pair = {}  # (provider_l, model_l) -> pricing
    by_model = {}  # model_l -> pricing
    by_norm = {}  # norm_key -> pricing

    def _register(pid, mid, cost_obj, source):
        norm = _normalize_cost_dict(cost_obj, per_token=False, source=source, matched_id=f"{pid}/{mid}" if pid else mid, provider=pid)
        if not norm:
            return
        pl = str(pid or "").strip().lower()
        ml = str(mid or "").strip().lower()
        if not ml:
            return
        if pl and (pl, ml) not in by_pair:
            by_pair[(pl, ml)] = norm
        if ml not in by_model:
            by_model[ml] = norm
        nk = _norm_key(ml)
        if nk and nk not in by_norm:
            by_norm[nk] = norm

    # 1. models.json (custom / explicit API prices)
    model_files = []
    if explicit_models_path:
        model_files.append(Path(explicit_models_path).expanduser())
    for d in _pi_agent_dirs(root):
        model_files.append(d / "models.json")
    for mf in model_files:
        try:
            if not mf.is_file():
                continue
            raw = json.loads(mf.read_text(encoding="utf-8"))
        except Exception:
            continue
        provs = raw.get("providers") if isinstance(raw, dict) else {}
        if not isinstance(provs, dict):
            continue
        for pid, pcfg in provs.items():
            if not isinstance(pcfg, dict):
                continue
            for m in pcfg.get("models") or []:
                if isinstance(m, dict) and m.get("id") and isinstance(m.get("cost"), dict):
                    _register(pid, m["id"], m["cost"], "pi-models")
        break

    # 2. models-store.json (Pi built-in provider pricing catalog: mistral, openai-codex, moonshotai, zai, minimax, huggingface...)
    for d in _pi_agent_dirs(root):
        sf = d / "models-store.json"
        try:
            if not sf.is_file():
                continue
            raw = json.loads(sf.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(raw, dict):
            continue
        for pid, pval in raw.items():
            models_list = pval.get("models") if isinstance(pval, dict) else (pval if isinstance(pval, list) else [])
            if not isinstance(models_list, list):
                continue
            for m in models_list:
                if isinstance(m, dict) and m.get("id") and isinstance(m.get("cost"), dict):
                    _register(pid, m["id"], m["cost"], "pi-store")
        break

    data = {"by_pair": by_pair, "by_model": by_model, "by_norm": by_norm}
    with _LOCK:
        _PI_CACHE["ts"] = time.monotonic()
        _PI_CACHE["key"] = cache_key
        _PI_CACHE["data"] = data
    return data


def _openrouter_cache_path(root=ROOT):
    base = Path(root)
    # If invoked inside runs/<run-id>/, share repo-level .captures cache when present
    if base.parent.name == "runs" and (base.parent.parent / "tools").is_dir():
        base = base.parent.parent
    return base / ".captures" / "openrouter-pricing.json"


def _build_openrouter_index(models_dict):
    """Build fast lookup indexes from OpenRouter `{id: pricing_per_1m}` mapping."""
    exact = {}
    by_slug = {}
    by_norm = {}
    by_stripped = {}
    ordered_ids = []

    for mid, p in (models_dict or {}).items():
        if not isinstance(p, dict):
            continue
        idl = str(mid).strip().lower()
        if not idl:
            continue
        # Deprioritize router (~) and modifier variants (:free/:batch/:tee/:nitro/:extended/:exacto)
        is_variant = idl.startswith("~") or (":" in idl)
        exact[idl] = p
        if is_variant:
            continue
        ordered_ids.append((idl, p))
        slug = idl.split("/", 1)[1] if "/" in idl else idl
        if slug not in by_slug:
            by_slug[slug] = p
        nk = _norm_key(idl)
        if nk and nk not in by_norm:
            by_norm[nk] = p
        sk = _strip_variant_tail(nk)
        if sk and sk not in by_stripped:
            by_stripped[sk] = p

    return {
        "exact": exact,
        "by_slug": by_slug,
        "by_norm": by_norm,
        "by_stripped": by_stripped,
        "ordered": ordered_ids,
    }


def _parse_openrouter_payload(raw_payload):
    items = raw_payload.get("data") if isinstance(raw_payload, dict) else raw_payload
    if not isinstance(items, list):
        return {}
    out = {}
    for item in items:
        if not isinstance(item, dict):
            continue
        mid = str(item.get("id") or "").strip()
        pr = item.get("pricing")
        if not mid or not isinstance(pr, dict):
            continue
        norm = _normalize_cost_dict(pr, per_token=True, source="openrouter", matched_id=mid)
        if norm:
            out[mid] = norm
    return out


def load_openrouter_pricing(root=ROOT, *, allow_network=True, force_refresh=False, timeout=5.0):
    """Return OpenRouter pricing index (memory -> disk cache -> HTTPS fetch)."""
    now_wall = time.time()
    now_mono = time.monotonic()
    with _LOCK:
        if not force_refresh and _OR_CACHE["index"] is not None and (now_mono - _OR_CACHE["ts"]) < OPENROUTER_CACHE_TTL_S:
            return _OR_CACHE["index"]

    cache_file = _openrouter_cache_path(root)
    disk_models = None
    disk_fresh = False
    if not force_refresh:
        try:
            if cache_file.is_file():
                cached = json.loads(cache_file.read_text(encoding="utf-8"))
                if isinstance(cached, dict) and isinstance(cached.get("models"), dict) and cached["models"]:
                    disk_models = cached["models"]
                    fetched_at = float(cached.get("fetched_at") or 0.0)
                    if (now_wall - fetched_at) < OPENROUTER_CACHE_TTL_S:
                        disk_fresh = True
        except Exception:
            pass

    if disk_fresh and disk_models is not None:
        idx = _build_openrouter_index(disk_models)
        with _LOCK:
            _OR_CACHE["ts"] = now_mono
            _OR_CACHE["data"] = disk_models
            _OR_CACHE["index"] = idx
        return idx

    offline_env = str(os.environ.get("POLYART_OFFLINE_PRICING") or "").strip().lower() in ("1", "true", "yes")
    can_fetch = allow_network and not offline_env
    if can_fetch:
        with _LOCK:
            recently_failed = (
                not force_refresh
                and _OR_CACHE["failed_ts"] > 0.0
                and (now_mono - _OR_CACHE["failed_ts"]) < OPENROUTER_FAIL_BACKOFF_S
            )
        if not recently_failed:
            try:
                req = urllib.request.Request(
                    OPENROUTER_MODELS_URL,
                    headers={"User-Agent": "polyart-benchmark/1.0", "Accept": "application/json"},
                )
                with urllib.request.urlopen(req, timeout=timeout) as resp:
                    payload = json.loads(resp.read().decode("utf-8"))
                models_map = _parse_openrouter_payload(payload)
                if models_map:
                    try:
                        cache_file.parent.mkdir(parents=True, exist_ok=True)
                        tmp = cache_file.with_suffix(".json.tmp")
                        tmp.write_text(
                            json.dumps(
                                {
                                    "schema_version": 1,
                                    "source": OPENROUTER_MODELS_URL,
                                    "fetched_at": now_wall,
                                    "count": len(models_map),
                                    "models": models_map,
                                },
                                separators=(",", ":"),
                            ),
                            encoding="utf-8",
                        )
                        os.replace(tmp, cache_file)
                    except OSError:
                        pass
                    idx = _build_openrouter_index(models_map)
                    with _LOCK:
                        _OR_CACHE["ts"] = time.monotonic()
                        _OR_CACHE["failed_ts"] = 0.0
                        _OR_CACHE["data"] = models_map
                        _OR_CACHE["index"] = idx
                    return idx
            except Exception:
                with _LOCK:
                    _OR_CACHE["failed_ts"] = time.monotonic()

    if disk_models is not None:
        idx = _build_openrouter_index(disk_models)
        with _LOCK:
            _OR_CACHE["ts"] = now_mono
            _OR_CACHE["data"] = disk_models
            _OR_CACHE["index"] = idx
        return idx
    return None


def warm_openrouter_pricing_async(root=ROOT):
    """Pre-warm the OpenRouter pricing cache in a daemon thread (non-blocking)."""
    offline_env = str(os.environ.get("POLYART_OFFLINE_PRICING") or "").strip().lower() in ("1", "true", "yes")
    if offline_env:
        return
    with _LOCK:
        if _OR_CACHE["fetching"] or _OR_CACHE["index"] is not None:
            return
        _OR_CACHE["fetching"] = True

    def _run():
        try:
            load_openrouter_pricing(root=root, allow_network=True)
        finally:
            with _LOCK:
                _OR_CACHE["fetching"] = False

    threading.Thread(target=_run, daemon=True).start()


def _match_openrouter(model_name, provider, idx):
    if not idx:
        return None
    raw = str(model_name or "").strip()
    low = raw.lower()
    if not low:
        return None

    # 1. Exact ID
    if low in idx["exact"]:
        return idx["exact"][low]

    # 2. Vendor-prefixed exact match
    vendor = _PROVIDER_TO_OR_VENDOR.get(str(provider or "").strip().lower(), "")
    slug = low.split("/", 1)[1] if "/" in low else low
    if vendor:
        cand = f"{vendor}/{slug}"
        if cand in idx["exact"]:
            return idx["exact"][cand]

    # 3. Exact slug match
    if slug in idx["by_slug"]:
        return idx["by_slug"][slug]

    # 4. Normalized key match (handles dots vs dashes, quant suffixes, local prefixes)
    nk = _norm_key(raw)
    if nk in idx["by_norm"]:
        return idx["by_norm"][nk]

    sk = _strip_variant_tail(nk)
    if sk in idx["by_norm"]:
        return idx["by_norm"][sk]
    if sk in idx["by_stripped"]:
        return idx["by_stripped"][sk]

    # 5. Short CLI aliases (Claude opus/sonnet/haiku)
    if nk in ("opus", "sonnet", "haiku"):
        prefix = f"anthropic/claude-{nk}-"
        for oid, p in idx["ordered"]:
            if oid.startswith(prefix):
                return p

    # 6. Prefix match for version-suffixed models (e.g. mistral-large-4 -> mistralai/mistral-large-4-0)
    if sk and len(sk) >= 6:
        best = None
        for oid, p in idx["ordered"]:
            onk = _norm_key(oid)
            if vendor and not oid.startswith(f"{vendor}/"):
                continue
            if onk.startswith(sk + "-") or sk.startswith(onk + "-"):
                best = p
                break
        if best:
            return best
        for oid, p in idx["ordered"]:
            onk = _norm_key(oid)
            if onk.startswith(sk + "-") or sk.startswith(onk + "-"):
                return p
    return None


def resolve_model_pricing(
    model_name,
    *,
    provider="",
    root=ROOT,
    explicit_models_path=None,
    allow_network=True,
    openrouter_index=None,
):
    """Resolve USD per-1M-token pricing for `model_name` (API price first, OpenRouter fallback)."""
    if _is_placeholder_model(model_name):
        return None
    raw = str(model_name or "").strip()
    low = raw.lower()
    prov_l = str(provider or "").strip().lower()
    nk = _norm_key(raw)

    # Map CLI engine names to their corresponding Pi built-in provider IDs when applicable
    prov_aliases = [prov_l] if prov_l else []
    if prov_l == "codex":
        prov_aliases.append("openai-codex")
    elif prov_l == "openai":
        prov_aliases.append("openai-codex")

    # 1. Local Pi API pricing (models.json + models-store.json)
    pi_cat = load_pi_pricing_catalog(root=root, explicit_models_path=explicit_models_path)
    for pa in prov_aliases:
        if (pa, low) in pi_cat["by_pair"]:
            return dict(pi_cat["by_pair"][(pa, low)])
        for (p_k, m_k), val in pi_cat["by_pair"].items():
            if p_k == pa and _norm_key(m_k) == nk:
                return dict(val)

    # If no explicit provider (or explicit_models_path override), check direct non-aggregator Pi API entries
    if not prov_l or explicit_models_path:
        m_exact = pi_cat["by_model"].get(low)
        if m_exact and str(m_exact.get("provider") or "").lower() != "huggingface":
            return dict(m_exact)
        m_norm = pi_cat["by_norm"].get(nk) if nk else None
        if m_norm and str(m_norm.get("provider") or "").lower() != "huggingface":
            return dict(m_norm)

    # 2. OpenRouter fallback pricing
    idx = openrouter_index if openrouter_index is not None else load_openrouter_pricing(root=root, allow_network=allow_network)
    matched = _match_openrouter(raw, prov_l, idx)
    if matched:
        return dict(matched)

    # 3. Last-resort cross-provider Pi catalog match (e.g. model only priced on huggingface or another configured provider)
    if low in pi_cat["by_model"]:
        return dict(pi_cat["by_model"][low])
    if nk and nk in pi_cat["by_norm"]:
        return dict(pi_cat["by_norm"][nk])
    return None


def format_cost_usd(usd):
    """Format a USD dollar amount compactly for UI badges, tables, and contact sheets."""
    if usd is None:
        return ""
    try:
        val = float(usd)
    except (TypeError, ValueError):
        return ""
    if val < 0:
        return ""
    if val == 0:
        return "$0.00"
    if val < 0.005:
        return f"${val:.4f}"
    if val < 1.0:
        return f"${val:.3f}"
    return f"${val:.2f}"


def compute_usage_cost(
    input_tokens,
    output_tokens,
    cache_read_tokens=0,
    *,
    model="",
    provider="",
    pricing=None,
    provider_cost_usd=None,
    root=ROOT,
    allow_network=True,
    openrouter_index=None,
):
    """Compute USD cost for a single agent/scene from tokens or authoritative provider cost."""
    inp = max(0, int(input_tokens or 0))
    out = max(0, int(output_tokens or 0))
    cache = max(0, int(cache_read_tokens or 0))

    prov_usd = _safe_float(provider_cost_usd)
    if prov_usd is not None and prov_usd > 0.0:
        resolved = pricing or resolve_model_pricing(
            model,
            provider=provider,
            root=root,
            allow_network=False,
            openrouter_index=openrouter_index,
        )
        usd = round(prov_usd, 6)
        return {
            "cost_usd": usd,
            "cost_label": format_cost_usd(usd),
            "cost_source": "provider",
            **({"pricing": resolved} if resolved else {}),
        }

    resolved = pricing or resolve_model_pricing(
        model,
        provider=provider,
        root=root,
        allow_network=allow_network,
        openrouter_index=openrouter_index,
    )
    if not resolved:
        return None

    usd = (
        (inp * float(resolved.get("input") or 0.0))
        + (out * float(resolved.get("output") or 0.0))
        + (cache * float(resolved.get("cache_read") or 0.0))
    ) / 1_000_000.0
    usd = round(max(0.0, usd), 6)
    return {
        "cost_usd": usd,
        "cost_label": format_cost_usd(usd),
        "cost_source": str(resolved.get("source") or "api"),
        "pricing": resolved,
    }


def summarize_costs(items):
    """Aggregate per-scene/per-agent cost dicts into a run-level summary."""
    total = 0.0
    sources = []
    first_pricing = None
    priced_count = 0
    for item in items or []:
        if not isinstance(item, dict):
            continue
        usd = _safe_float(item.get("cost_usd"))
        if usd is None:
            continue
        priced_count += 1
        total += usd
        src = str(item.get("cost_source") or "").strip()
        if src and src not in sources:
            sources.append(src)
        if first_pricing is None and isinstance(item.get("pricing"), dict):
            first_pricing = item["pricing"]
    if priced_count == 0:
        return None
    total = round(total, 6)
    if not sources:
        agg_src = "api"
    elif len(sources) == 1:
        agg_src = sources[0]
    else:
        agg_src = "mixed"
    out = {
        "cost_usd": total,
        "cost_label": format_cost_usd(total),
        "cost_source": agg_src,
    }
    if first_pricing is not None and len(sources) == 1:
        out["pricing"] = first_pricing
    return out
