import base64
import json
import logging
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Tuple

import httpx

logger = logging.getLogger(__name__)

# Approximate USD pricing per 1M tokens (input_per_1m, output_per_1m).
# Overridable via LLM_INPUT_COST_PER_1M / LLM_OUTPUT_COST_PER_1M env vars or custom pricing dict.
DEFAULT_MODEL_PRICING_PER_1M: Dict[str, Tuple[float, float]] = {
    "gemini-3.5-flash-lite": (0.10, 0.40),
    "gemini-2.5-flash-lite": (0.10, 0.40),
    "gemini-2.0-flash-lite": (0.075, 0.30),
    "gemini-2.5-flash": (0.15, 0.60),
    "gemini-2.0-flash": (0.10, 0.40),
    "gemini-2.5-pro": (1.25, 10.00),
    "gpt-4o-mini": (0.15, 0.60),
    "gpt-4o": (2.50, 10.00),
    "gpt-4.1-mini": (0.40, 1.60),
    "gpt-4.1-nano": (0.10, 0.40),
    "claude-3-5-haiku": (0.80, 4.00),
    "claude-3-5-sonnet": (3.00, 15.00),
    "claude-3-7-sonnet": (3.00, 15.00),
}


@dataclass
class LLMResult:
    data: Optional[Dict[str, Any]]
    provider: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    latency_ms: int = 0
    status: str = "success"
    error: Optional[str] = None
    http_status: Optional[int] = None
    raw_text: str = ""
    extra: Dict[str, Any] = field(default_factory=dict)


class LLMService:
    """Model-agnostic LLM client (Gemini, OpenAI, Anthropic, OpenAI-compatible) with per-tenant cost tracking."""

    @staticmethod
    def resolve_config(
        provider: Optional[str] = None,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> Tuple[str, str, str, str]:
        """Resolve (provider, model, api_key, base_url) from explicit args or settings."""
        from app.config import settings

        prov = (provider or getattr(settings, "LLM_PROVIDER", "") or "").strip().lower()
        mod = (model or getattr(settings, "LLM_MODEL", "") or "").strip()
        key = (api_key or getattr(settings, "LLM_API_KEY", "") or "").strip()
        url = (base_url or getattr(settings, "LLM_BASE_URL", "") or "").strip()

        if not prov:
            mod_l = mod.lower()
            if url:
                prov = "openai_compatible"
            elif mod_l.startswith(("gpt-", "o1", "o3", "o4")):
                prov = "openai"
            elif mod_l.startswith("claude-"):
                prov = "anthropic"
            elif mod_l.startswith("gemini-"):
                prov = "gemini"
            elif (getattr(settings, "GEMINI_API_KEY", "") or "").strip():
                prov = "gemini"
            elif (getattr(settings, "OPENAI_API_KEY", "") or "").strip():
                prov = "openai"
            elif (getattr(settings, "ANTHROPIC_API_KEY", "") or "").strip():
                prov = "anthropic"
            else:
                prov = "gemini"

        if prov == "gemini":
            mod = mod or (getattr(settings, "GEMINI_MODEL", "") or "gemini-3.5-flash-lite").strip()
            key = key or (getattr(settings, "GEMINI_API_KEY", "") or "").strip()
        elif prov in ("openai", "openai_compatible"):
            mod = mod or "gpt-4o-mini"
            key = key or (getattr(settings, "OPENAI_API_KEY", "") or "").strip()
            if prov == "openai":
                url = url or "https://api.openai.com/v1"
        elif prov == "anthropic":
            mod = mod or "claude-3-5-haiku-latest"
            key = key or (getattr(settings, "ANTHROPIC_API_KEY", "") or "").strip()

        return prov, mod, key, url

    @classmethod
    def is_configured(cls) -> bool:
        _, mod, key, _ = cls.resolve_config()
        return bool(key and mod)

    @staticmethod
    def calculate_cost_usd(
        model: str,
        input_tokens: int,
        output_tokens: int,
        pricing_override: Optional[Dict[str, Tuple[float, float]]] = None,
    ) -> float:
        """Compute estimated USD cost from token counts and model pricing."""
        in_rate: Optional[float] = None
        out_rate: Optional[float] = None

        try:
            from app.config import settings
            raw_in = (getattr(settings, "LLM_INPUT_COST_PER_1M", "") or "").strip()
            raw_out = (getattr(settings, "LLM_OUTPUT_COST_PER_1M", "") or "").strip()
            if raw_in and raw_out:
                in_rate = float(raw_in)
                out_rate = float(raw_out)
        except Exception:
            pass

        if in_rate is None or out_rate is None:
            table = dict(DEFAULT_MODEL_PRICING_PER_1M)
            if pricing_override:
                table.update(pricing_override)
            mod_l = (model or "").lower().strip()
            if mod_l in table:
                in_rate, out_rate = table[mod_l]
            else:
                # Prefix match (e.g. claude-3-5-haiku-20241022 -> claude-3-5-haiku)
                matched = next(
                    (rates for prefix, rates in table.items() if mod_l.startswith(prefix)),
                    (0.15, 0.60),
                )
                in_rate, out_rate = matched

        cost = ((max(0, input_tokens) / 1_000_000.0) * in_rate) + (
            (max(0, output_tokens) / 1_000_000.0) * out_rate
        )
        return round(cost, 8)

    @staticmethod
    def _extract_http_status(exc: Exception) -> Optional[int]:
        if isinstance(exc, httpx.HTTPStatusError) and exc.response is not None:
            return int(exc.response.status_code)
        resp = getattr(exc, "response", None)
        if resp is not None and getattr(resp, "status_code", None) is not None:
            try:
                return int(resp.status_code)
            except (TypeError, ValueError):
                pass
        for attr in ("status_code", "code"):
            val = getattr(exc, attr, None)
            if isinstance(val, int) and 100 <= val <= 599:
                return val
        return None

    @staticmethod
    def _sanitize_error(exc: Any) -> str:
        msg = str(exc or "")
        msg = re.sub(r"([?&](?:key|api_key|token|access_token)=)[^&\s'\"]+", r"\1REDACTED", msg, flags=re.IGNORECASE)
        msg = re.sub(r"(Bearer\s+)[A-Za-z0-9._-]+", r"\1REDACTED", msg, flags=re.IGNORECASE)
        msg = re.sub(r"\bAIza[A-Za-z0-9_-]{10,}\b", "AIzaREDACTED", msg)
        msg = re.sub(r"\bsk-[A-Za-z0-9_-]{10,}\b", "sk-REDACTED", msg)
        msg = re.sub(r"\s+", " ", msg).strip()
        return msg[:400]

    @staticmethod
    def _parse_json_object(raw_text: str) -> Optional[Dict[str, Any]]:
        txt = (raw_text or "").strip()
        if txt.startswith("```"):
            txt = txt.strip("`")
            if txt.lower().startswith("json"):
                txt = txt[4:].strip()
        if not txt:
            return None
        parsed = json.loads(txt)
        return parsed if isinstance(parsed, dict) else None

    @classmethod
    def extract_json(
        cls,
        prompt: str,
        file_bytes: Optional[bytes] = None,
        mime_type: Optional[str] = None,
        raw_text: Optional[str] = None,
        provider: Optional[str] = None,
        model: Optional[str] = None,
        api_key: Optional[str] = None,
        base_url: Optional[str] = None,
    ) -> LLMResult:
        """Invoke the configured LLM provider and return parsed JSON + token usage + USD cost."""
        prov, mod, key, url = cls.resolve_config(
            provider=provider,
            model=model,
            api_key=api_key,
            base_url=base_url,
        )
        if not key or not mod:
            return LLMResult(
                data=None,
                provider=prov,
                model=mod,
                status="unconfigured",
                error="LLM API key or model not configured",
            )

        started_at = time.monotonic()
        try:
            if prov == "gemini":
                out_text, in_tok, out_tok = cls._call_gemini(
                    api_key=key,
                    model=mod,
                    prompt=prompt,
                    file_bytes=file_bytes,
                    mime_type=mime_type,
                    raw_text=raw_text,
                )
            elif prov in ("openai", "openai_compatible"):
                out_text, in_tok, out_tok = cls._call_openai(
                    api_key=key,
                    model=mod,
                    base_url=url or "https://api.openai.com/v1",
                    prompt=prompt,
                    file_bytes=file_bytes,
                    mime_type=mime_type,
                    raw_text=raw_text,
                )
            elif prov == "anthropic":
                out_text, in_tok, out_tok = cls._call_anthropic(
                    api_key=key,
                    model=mod,
                    prompt=prompt,
                    file_bytes=file_bytes,
                    mime_type=mime_type,
                    raw_text=raw_text,
                )
            else:
                return LLMResult(
                    data=None,
                    provider=prov,
                    model=mod,
                    status="error",
                    error=f"Unsupported LLM provider: {prov}",
                )

            latency_ms = int((time.monotonic() - started_at) * 1000)
            total_tok = in_tok + out_tok
            cost_usd = cls.calculate_cost_usd(mod, in_tok, out_tok)
            parsed_json = cls._parse_json_object(out_text)
            return LLMResult(
                data=parsed_json,
                provider=prov,
                model=mod,
                input_tokens=in_tok,
                output_tokens=out_tok,
                total_tokens=total_tok,
                cost_usd=cost_usd,
                latency_ms=latency_ms,
                status="success" if parsed_json is not None else "empty_or_invalid_json",
                raw_text=out_text,
            )
        except Exception as exc:
            latency_ms = int((time.monotonic() - started_at) * 1000)
            http_status = cls._extract_http_status(exc)
            sanitized_err = cls._sanitize_error(exc)
            logger.warning(
                "LLM call failed (provider=%s, model=%s, http_status=%s): %s",
                prov,
                mod,
                http_status,
                sanitized_err,
            )
            return LLMResult(
                data=None,
                provider=prov,
                model=mod,
                latency_ms=latency_ms,
                status="error",
                error=sanitized_err,
                http_status=http_status,
            )

    @staticmethod
    def _call_gemini(
        api_key: str,
        model: str,
        prompt: str,
        file_bytes: Optional[bytes],
        mime_type: Optional[str],
        raw_text: Optional[str],
    ) -> Tuple[str, int, int]:
        try:
            from google import genai
            from google.genai import types

            client = genai.Client(api_key=api_key)
            contents: List[Any] = [prompt]
            if file_bytes and mime_type and (mime_type == "application/pdf" or mime_type.startswith("image/")):
                contents.append(types.Part.from_bytes(data=file_bytes, mime_type=mime_type))
            elif raw_text:
                contents.append(raw_text[:6000])

            resp = client.models.generate_content(
                model=model,
                contents=contents,
                config=types.GenerateContentConfig(
                    temperature=0.0,
                    response_mime_type="application/json",
                ),
            )
            txt = (getattr(resp, "text", None) or "").strip()
            usage = getattr(resp, "usage_metadata", None)
            in_tok = int(getattr(usage, "prompt_token_count", 0) or 0)
            out_tok = int(getattr(usage, "candidates_token_count", 0) or 0)
            return txt, in_tok, out_tok
        except ImportError:
            parts: List[Dict[str, Any]] = [{"text": prompt}]
            if file_bytes and mime_type and (mime_type == "application/pdf" or mime_type.startswith("image/")):
                parts.append({
                    "inline_data": {
                        "mime_type": mime_type,
                        "data": base64.b64encode(file_bytes).decode("ascii"),
                    }
                })
            elif raw_text:
                parts.append({"text": raw_text[:6000]})

            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            resp = httpx.post(
                url,
                json={
                    "contents": [{"parts": parts}],
                    "generationConfig": {"temperature": 0.0, "responseMimeType": "application/json"},
                },
                timeout=30.0,
            )
            resp.raise_for_status()
            body = resp.json()
            cands = body.get("candidates") or []
            cand_parts = (((cands[0] if cands else {}).get("content") or {}).get("parts") or [])
            txt = ((cand_parts[0].get("text") if cand_parts else "") or "").strip()
            usage = body.get("usageMetadata") or {}
            in_tok = int(usage.get("promptTokenCount") or 0)
            out_tok = int(usage.get("candidatesTokenCount") or 0)
            return txt, in_tok, out_tok

    @staticmethod
    def _call_openai(
        api_key: str,
        model: str,
        base_url: str,
        prompt: str,
        file_bytes: Optional[bytes],
        mime_type: Optional[str],
        raw_text: Optional[str],
    ) -> Tuple[str, int, int]:
        content: List[Dict[str, Any]] = [{"type": "text", "text": prompt}]
        if file_bytes and mime_type and mime_type.startswith("image/"):
            b64 = base64.b64encode(file_bytes).decode("ascii")
            content.append({
                "type": "image_url",
                "image_url": {"url": f"data:{mime_type};base64,{b64}"},
            })
        elif raw_text:
            content.append({"type": "text", "text": raw_text[:6000]})

        endpoint = f"{base_url.rstrip('/')}/chat/completions"
        resp = httpx.post(
            endpoint,
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": model,
                "temperature": 0.0,
                "response_format": {"type": "json_object"},
                "messages": [{"role": "user", "content": content}],
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        body = resp.json()
        choices = body.get("choices") or []
        txt = (((choices[0] if choices else {}).get("message") or {}).get("content") or "").strip()
        usage = body.get("usage") or {}
        in_tok = int(usage.get("prompt_tokens") or 0)
        out_tok = int(usage.get("completion_tokens") or 0)
        return txt, in_tok, out_tok

    @staticmethod
    def _call_anthropic(
        api_key: str,
        model: str,
        prompt: str,
        file_bytes: Optional[bytes],
        mime_type: Optional[str],
        raw_text: Optional[str],
    ) -> Tuple[str, int, int]:
        content: List[Dict[str, Any]] = []
        if file_bytes and mime_type and mime_type.startswith("image/"):
            content.append({
                "type": "image",
                "source": {
                    "type": "base64",
                    "media_type": mime_type,
                    "data": base64.b64encode(file_bytes).decode("ascii"),
                },
            })
        elif file_bytes and mime_type == "application/pdf":
            content.append({
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.b64encode(file_bytes).decode("ascii"),
                },
            })
        elif raw_text:
            content.append({"type": "text", "text": raw_text[:6000]})
        content.append({"type": "text", "text": prompt})

        resp = httpx.post(
            "https://api.anthropic.com/v1/messages",
            headers={
                "x-api-key": api_key,
                "anthropic-version": "2023-06-01",
                "Content-Type": "application/json",
            },
            json={
                "model": model,
                "max_tokens": 1024,
                "temperature": 0.0,
                "messages": [{"role": "user", "content": content}],
            },
            timeout=30.0,
        )
        resp.raise_for_status()
        body = resp.json()
        blocks = body.get("content") or []
        txt = "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()
        usage = body.get("usage") or {}
        in_tok = int(usage.get("input_tokens") or 0)
        out_tok = int(usage.get("output_tokens") or 0)
        return txt, in_tok, out_tok

    @staticmethod
    def record_usage(
        supabase: Any,
        tenant_id: str,
        llm_meta: Dict[str, Any],
        candidate_id: Optional[str] = None,
        file_name: Optional[str] = None,
        operation: str = "resume_fallback",
    ) -> Optional[Dict[str, Any]]:
        """Persist per-tenant LLM token usage and cost to llm_usage_logs."""
        if not supabase or not tenant_id or not llm_meta:
            return None
        payload = {
            "tenant_id": tenant_id,
            "candidate_id": candidate_id,
            "operation": operation,
            "provider": llm_meta.get("provider") or "unknown",
            "model": llm_meta.get("model") or "unknown",
            "input_tokens": int(llm_meta.get("input_tokens") or 0),
            "output_tokens": int(llm_meta.get("output_tokens") or 0),
            "total_tokens": int(llm_meta.get("total_tokens") or 0),
            "cost_usd": float(llm_meta.get("cost_usd") or 0.0),
            "file_name": file_name,
            "fields_filled": llm_meta.get("fields_filled") or [],
            "latency_ms": int(llm_meta.get("latency_ms") or 0),
            "status": llm_meta.get("status") or "success",
        }
        try:
            res = supabase.table("llm_usage_logs").insert(payload).execute()
            return (res.data or [payload])[0]
        except Exception as exc:
            logger.warning("Failed to record LLM usage log for tenant %s: %s", tenant_id, exc)
            return None
