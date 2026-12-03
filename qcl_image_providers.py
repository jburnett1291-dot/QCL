"""Server-side multi-provider image generation with free open-model support.

Supports:
1. Cloudflare Workers AI (free daily 10,000 Neurons quota — FLUX.1 Schnell / FLUX.2)
2. AI Horde (100% free community GPU cluster — SDXL / FLUX.1 Schnell, works anonymously)
3. Gemini (optional fallback if GEMINI_API_KEY is set)
4. OpenAI (optional fallback if OPENAI_API_KEY is set)
"""

from __future__ import annotations

import base64
import io
import re
import time
from typing import Callable, Optional

from PIL import Image, ImageOps


class ImageProviderError(RuntimeError):
    """Safe-to-display image generation error."""


STYLE_PRESETS = {
    "Galaxy": (
        "Cosmic dark-nebula sports trading card portrait, glowing cyan and gold "
        "rim lighting, subtle starfield atmosphere, dramatic athletic pose, "
        "high-detail semi-realistic comic illustration."
    ),
    "Arena": (
        "Packed championship basketball arena spotlight, dramatic overhead rim "
        "lights, glossy hardwood reflections, broadcast sports photography "
        "blended with crisp graphic illustration."
    ),
    "Comic": (
        "Bold ink outlines, vibrant cel-shaded basketball illustration, "
        "dynamic court energy, high-contrast sports poster aesthetic."
    ),
    "Clean": (
        "Clean studio sports media-day portrait on a sleek dark slate backdrop, "
        "sharp jersey detail, balanced rim lighting."
    ),
}

DEFAULT_ORDER = ("cloudflare", "aihorde", "gemini", "openai")
_FAILOVER_STATUSES = {401, 402, 403, 429, 500, 502, 503, 504}


def provider_order(config: Callable[[str], object]) -> list[str]:
    raw = str(config("QCL_IMAGE_PROVIDER_ORDER") or "").strip()
    if not raw:
        return list(DEFAULT_ORDER)
    items = [
        item.strip().casefold()
        for item in re.split(r"[\s,;]+", raw)
        if item.strip()
    ]
    valid = [item for item in items if item in {"cloudflare", "aihorde", "gemini", "openai"}]
    return valid or list(DEFAULT_ORDER)


def _has_cloudflare(config: Callable[[str], object]) -> bool:
    return bool(
        str(config("CLOUDFLARE_ACCOUNT_ID") or "").strip()
        and str(config("CLOUDFLARE_API_TOKEN") or "").strip()
    )


def _has_aihorde(config: Callable[[str], object]) -> bool:
    # AI Horde works out-of-the-box with the public anonymous key "0000000000"
    # unless explicitly disabled via QCL_AIHORDE_ENABLED = "false".
    flag = str(config("QCL_AIHORDE_ENABLED") or "true").strip().casefold()
    return flag not in {"0", "false", "no", "off"}


def configured_providers(config: Callable[[str], object]) -> list[str]:
    available = []
    for name in provider_order(config):
        if name == "cloudflare" and _has_cloudflare(config):
            available.append("cloudflare")
        elif name == "aihorde" and _has_aihorde(config):
            available.append("aihorde")
        elif name == "gemini" and str(config("GEMINI_API_KEY") or "").strip():
            available.append("gemini")
        elif name == "openai" and str(config("OPENAI_API_KEY") or "").strip():
            available.append("openai")
    return available


def build_artwork_prompt(
    player_name: str,
    team_name: str,
    style_name: str,
    user_description: str,
    has_reference: bool = False,
) -> str:
    style_desc = STYLE_PRESETS.get(style_name, STYLE_PRESETS["Galaxy"])
    detail = re.sub(r"\s+", " ", str(user_description or "")).strip()
    ref_clause = (
        "Preserve the subject's likeness, hairstyle, and facial features from the "
        "provided reference photo. "
        if has_reference
        else ""
    )
    parts = [
        f"Basketball player portrait for {player_name}"
        + (f" ({team_name})" if team_name else "")
        + ".",
        style_desc,
        ref_clause,
        detail,
        "Vertical 3:4 portrait framing.",
        "CRITICAL: Do NOT render any text, letters, numbers, watermarks, "
        "scoreboards, names, or stat boxes anywhere in the image.",
    ]
    return " ".join(part for part in parts if part).strip()


def _normalize_png(raw_bytes: bytes) -> bytes:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img).convert("RGBA")
            img.thumbnail((1024, 1365))
            out = io.BytesIO()
            img.save(out, format="PNG")
            return out.getvalue()
    except Exception:
        raise ImageProviderError(
            "The image provider returned unreadable image data."
        ) from None


class _ProviderHttpError(ImageProviderError):
    def __init__(self, provider: str, status_code: int):
        self.provider = provider
        self.status_code = status_code
        super().__init__(f"{provider} returned HTTP {status_code}.")


def _generate_cloudflare(
    http,
    config: Callable[[str], object],
    prompt: str,
) -> bytes:
    account_id = str(config("CLOUDFLARE_ACCOUNT_ID") or "").strip()
    api_token = str(config("CLOUDFLARE_API_TOKEN") or "").strip()
    if not account_id or not api_token:
        raise ImageProviderError("Cloudflare Workers AI credentials are not configured.")

    model = str(
        config("QCL_CLOUDFLARE_IMAGE_MODEL") or "@cf/black-forest-labs/flux-1-schnell"
    ).strip()
    url = f"https://api.cloudflare.com/client/v4/accounts/{account_id}/ai/run/{model}"
    response = http.request(
        "POST",
        url,
        headers={
            "Authorization": f"Bearer {api_token}",
            "Content-Type": "application/json",
        },
        json={"prompt": prompt, "steps": 4},
        timeout=45,
    )
    if response.status_code != 200:
        raise _ProviderHttpError("Cloudflare Workers AI", response.status_code)

    payload = response.json()
    result = payload.get("result") or {}
    b64 = result.get("image")
    if b64:
        return _normalize_png(base64.b64decode(b64))

    raise ImageProviderError("Cloudflare Workers AI returned no image data.")


def _generate_aihorde(
    http,
    config: Callable[[str], object],
    prompt: str,
) -> bytes:
    api_key = str(config("AIHORDE_API_KEY") or "0000000000").strip()
    model = str(config("QCL_AIHORDE_MODEL") or "AlbedoBase XL 3.1").strip()
    headers = {
        "apikey": api_key,
        "Client-Agent": "QCL-Admin-Center:1.0:qcl",
        "Content-Type": "application/json",
    }
    # Anonymous keys are capped at 576x576; registered keys can request larger.
    width, height = (512, 576) if api_key == "0000000000" else (768, 1024)

    submit = http.request(
        "POST",
        "https://aihorde.net/api/v2/generate/async",
        headers=headers,
        json={
            "prompt": f"{prompt} ### text, watermark, letters, numbers, blurry, deformed",
            "params": {
                "sampler_name": "k_euler_a",
                "steps": 24,
                "cfg_scale": 7.0,
                "width": width,
                "height": height,
                "n": 1,
            },
            "models": [model],
            "nsfw": False,
            "censor_nsfw": True,
            "r2": True,
        },
        timeout=30,
    )
    if submit.status_code not in {200, 202}:
        raise _ProviderHttpError("AI Horde", submit.status_code)

    job_id = str((submit.json() or {}).get("id") or "").strip()
    if not job_id:
        raise ImageProviderError("AI Horde did not return a job ID.")

    deadline = time.time() + 75
    while time.time() < deadline:
        time.sleep(3)
        check = http.request(
            "GET",
            f"https://aihorde.net/api/v2/generate/check/{job_id}",
            headers=headers,
            timeout=20,
        )
        if check.status_code == 200 and (check.json() or {}).get("done"):
            status = http.request(
                "GET",
                f"https://aihorde.net/api/v2/generate/status/{job_id}",
                headers=headers,
                timeout=25,
            )
            if status.status_code != 200:
                raise _ProviderHttpError("AI Horde", status.status_code)
            gens = (status.json() or {}).get("generations") or []
            if not gens:
                raise ImageProviderError("AI Horde finished with no generations.")
            img_val = str(gens[0].get("img") or "")
            if img_val.startswith("http"):
                dl = http.request("GET", img_val, timeout=25)
                if dl.status_code == 200 and getattr(dl, "content", None):
                    return _normalize_png(dl.content)
            elif img_val:
                return _normalize_png(base64.b64decode(img_val))
            raise ImageProviderError("AI Horde generation could not be downloaded.")

    raise ImageProviderError("AI Horde queue timed out; try again or switch provider.")


def _generate_gemini(
    http,
    config: Callable[[str], object],
    prompt: str,
    reference_bytes: Optional[bytes] = None,
) -> bytes:
    api_key = str(config("GEMINI_API_KEY") or "").strip()
    if not api_key:
        raise ImageProviderError("GEMINI_API_KEY is not configured.")

    model = str(
        config("QCL_GEMINI_IMAGE_MODEL") or "gemini-2.5-flash-image"
    ).strip()
    parts: list[dict] = [{"text": prompt}]
    if reference_bytes:
        ref_png = _normalize_png(reference_bytes)
        parts.append(
            {
                "inline_data": {
                    "mime_type": "image/png",
                    "data": base64.b64encode(ref_png).decode("ascii"),
                }
            }
        )

    url = (
        f"https://generativelanguage.googleapis.com/v1beta/models/"
        f"{model}:generateContent?key={api_key}"
    )
    response = http.request(
        "POST",
        url,
        headers={"Content-Type": "application/json"},
        json={
            "contents": [{"parts": parts}],
            "generationConfig": {"responseModalities": ["IMAGE"]},
        },
        timeout=45,
    )
    if response.status_code != 200:
        raise _ProviderHttpError("Gemini", response.status_code)

    payload = response.json()
    for candidate in payload.get("candidates") or []:
        content = candidate.get("content") or {}
        for part in content.get("parts") or []:
            inline = part.get("inlineData") or part.get("inline_data") or {}
            b64 = inline.get("data")
            if b64:
                return _normalize_png(base64.b64decode(b64))

    raise ImageProviderError("Gemini returned no image in its response.")


def _generate_openai(
    http,
    config: Callable[[str], object],
    prompt: str,
    reference_bytes: Optional[bytes] = None,
) -> bytes:
    api_key = str(config("OPENAI_API_KEY") or "").strip()
    if not api_key:
        raise ImageProviderError("OPENAI_API_KEY is not configured.")

    model = str(config("QCL_OPENAI_IMAGE_MODEL") or "gpt-image-1").strip()
    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }

    if reference_bytes:
        ref_png = _normalize_png(reference_bytes)
        data_uri = "data:image/png;base64," + base64.b64encode(ref_png).decode("ascii")
        response = http.request(
            "POST",
            "https://api.openai.com/v1/images/edits",
            headers=headers,
            json={
                "model": model,
                "prompt": prompt,
                "images": [{"image_url": data_uri}],
                "size": "1024x1536",
            },
            timeout=60,
        )
    else:
        response = http.request(
            "POST",
            "https://api.openai.com/v1/images/generations",
            headers=headers,
            json={
                "model": model,
                "prompt": prompt,
                "size": "1024x1536",
            },
            timeout=60,
        )

    if response.status_code != 200:
        raise _ProviderHttpError("OpenAI", response.status_code)

    payload = response.json()
    items = payload.get("data") or []
    if items and items[0].get("b64_json"):
        return _normalize_png(base64.b64decode(items[0]["b64_json"]))

    raise ImageProviderError("OpenAI returned no image data.")


def generate_player_artwork(
    http,
    config: Callable[[str], object],
    *,
    player_name: str,
    team_name: str,
    style_name: str,
    description: str,
    reference_bytes: Optional[bytes] = None,
    preferred_provider: str = "auto",
) -> tuple[bytes, str, list[str]]:
    """Generate PNG artwork using free/open providers with automatic failover."""
    order = provider_order(config)
    if preferred_provider and preferred_provider != "auto":
        chosen = preferred_provider.casefold()
        order = [chosen] + [p for p in order if p != chosen]

    prompt = build_artwork_prompt(
        player_name=player_name,
        team_name=team_name,
        style_name=style_name,
        user_description=description,
        has_reference=bool(reference_bytes),
    )

    warnings: list[str] = []
    tried = 0

    for provider in order:
        if provider == "cloudflare" and not _has_cloudflare(config):
            continue
        if provider == "aihorde" and not _has_aihorde(config):
            continue
        if provider == "gemini" and not str(config("GEMINI_API_KEY") or "").strip():
            continue
        if provider == "openai" and not str(config("OPENAI_API_KEY") or "").strip():
            continue

        tried += 1
        try:
            if provider == "cloudflare":
                png = _generate_cloudflare(http, config, prompt)
                return png, "Cloudflare Workers AI (FLUX)", warnings
            if provider == "aihorde":
                png = _generate_aihorde(http, config, prompt)
                return png, "AI Horde (Free Open Cluster)", warnings
            if provider == "gemini":
                png = _generate_gemini(http, config, prompt, reference_bytes)
                return png, "Gemini", warnings
            if provider == "openai":
                png = _generate_openai(http, config, prompt, reference_bytes)
                return png, "OpenAI", warnings
        except _ProviderHttpError as exc:
            if exc.status_code in _FAILOVER_STATUSES:
                warnings.append(
                    f"{exc.provider} unavailable (HTTP {exc.status_code}) — switched to next provider."
                )
                continue
            raise
        except ImageProviderError as exc:
            warnings.append(str(exc))
            continue

    if tried == 0:
        raise ImageProviderError(
            "No image provider is enabled. Configure Cloudflare Workers AI or enable AI Horde in secrets.toml."
        )

    raise ImageProviderError(
        "All configured image providers failed or hit daily limits. "
        + " ".join(warnings)
    )