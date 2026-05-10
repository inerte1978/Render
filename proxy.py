#!/usr/bin/env python3
"""
Proxy para ezplayer.stream → desplegable en Render.com (gratis)
Resuelve la URL real del stream (m3u8) a partir del código de video
y redirige a OTT Navigator / ExoPlayer directamente.

Endpoints:
  GET /play/<video_id>          → redirige al stream m3u8
  GET /health                   → health check para Render
"""

import re
import json
import httpx
import asyncio
from fastapi import FastAPI, HTTPException
from fastapi.responses import RedirectResponse, JSONResponse
import uvicorn

app = FastAPI(title="EzPlayer Proxy")

# ─────────────────────────────────────────────────────────────────
#  CONFIGURACIÓN
# ─────────────────────────────────────────────────────────────────

EZPLAYER_BASE   = "https://scorpions.ezplayer.stream"
PLAYER_API      = f"{EZPLAYER_BASE}/api/v1/player"
VIDEO_API       = f"{EZPLAYER_BASE}/api/v1/video"

HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) "
        "Chrome/124.0.0.0 Safari/537.36"
    ),
    "Referer": EZPLAYER_BASE,
    "Origin":  EZPLAYER_BASE,
}

# Cache simple en memoria para no volver a resolver el mismo ID
_cache: dict[str, str] = {}

# ─────────────────────────────────────────────────────────────────
#  RESOLUCIÓN DE STREAM
# ─────────────────────────────────────────────────────────────────

async def resolver_stream(video_id: str) -> str:
    """
    Intenta obtener la URL real del stream m3u8 a partir del video_id.
    Estrategia:
      1. Llamar a /api/v1/video?id=<video_id> y buscar campo con URL m3u8
      2. Si falla, buscar en la página del player directamente
    """
    if video_id in _cache:
        return _cache[video_id]

    async with httpx.AsyncClient(headers=HEADERS, timeout=15, follow_redirects=True) as client:

        # ── Intento 1: API de video ──────────────────────────────
        try:
            r = await client.get(
                VIDEO_API,
                params={"id": video_id, "w": "1920", "h": "1080", "r": ""},
            )
            if r.status_code == 200:
                url = _extraer_m3u8(r.text)
                if url:
                    _cache[video_id] = url
                    return url
                # A veces devuelve JSON
                try:
                    data = r.json()
                    url = _buscar_url_en_dict(data)
                    if url:
                        _cache[video_id] = url
                        return url
                except Exception:
                    pass
        except Exception:
            pass

        # ── Intento 2: Página HTML del player ───────────────────
        try:
            r = await client.get(f"{EZPLAYER_BASE}/#{video_id}")
            if r.status_code == 200:
                url = _extraer_m3u8(r.text)
                if url:
                    _cache[video_id] = url
                    return url
                # Buscar token en el HTML para llamar a /api/v1/player
                token = _extraer_token(r.text)
                if token:
                    rp = await client.get(PLAYER_API, params={"t": token})
                    if rp.status_code == 200:
                        url = _extraer_m3u8(rp.text)
                        if not url:
                            try:
                                url = _buscar_url_en_dict(rp.json())
                            except Exception:
                                pass
                        if url:
                            _cache[video_id] = url
                            return url
        except Exception:
            pass

    raise HTTPException(status_code=404, detail=f"No se pudo resolver el stream para id={video_id}")


def _extraer_m3u8(texto: str) -> str:
    """Busca la primera URL m3u8/mp4 en un texto."""
    # m3u8
    m = re.search(r'https?://[^\s\'"<>]+\.(?:m3u8|txt)(?:\?[^\s\'"<>]*)?', texto)
    if m:
        return m.group(0)
    # mp4
    m = re.search(r'https?://[^\s\'"<>]+\.mp4(?:\?[^\s\'"<>]*)?', texto)
    if m:
        return m.group(0)
    return ""


def _extraer_token(html: str) -> str:
    """Extrae el token 't' de llamadas a /api/v1/player en el HTML."""
    m = re.search(r'/api/v1/player\?t=([\w\d]+)', html)
    return m.group(1) if m else ""


def _buscar_url_en_dict(data, _depth=0) -> str:
    """Busca recursivamente una URL m3u8/mp4 en un dict/lista JSON."""
    if _depth > 5:
        return ""
    if isinstance(data, str):
        return data if (".m3u8" in data or ".mp4" in data or ".txt" in data) and data.startswith("http") else ""
    if isinstance(data, list):
        for item in data:
            r = _buscar_url_en_dict(item, _depth + 1)
            if r:
                return r
    if isinstance(data, dict):
        # Primero buscar claves obvias
        for key in ("url", "src", "source", "file", "stream", "hls", "m3u8", "link"):
            if key in data:
                r = _buscar_url_en_dict(data[key], _depth + 1)
                if r:
                    return r
        for v in data.values():
            r = _buscar_url_en_dict(v, _depth + 1)
            if r:
                return r
    return ""


# ─────────────────────────────────────────────────────────────────
#  RUTAS
# ─────────────────────────────────────────────────────────────────

@app.get("/health")
async def health():
    return {"status": "ok"}


@app.get("/play/{video_id}")
async def play(video_id: str):
    """
    Resuelve el stream y redirige.
    OTT Navigator / ExoPlayer seguirá la redirección automáticamente.
    """
    stream_url = await resolver_stream(video_id)
    return RedirectResponse(url=stream_url, status_code=302)


@app.get("/resolve/{video_id}")
async def resolve(video_id: str):
    """Devuelve la URL resuelta como JSON (útil para debug)."""
    stream_url = await resolver_stream(video_id)
    return JSONResponse({"id": video_id, "url": stream_url})


# ─────────────────────────────────────────────────────────────────
#  ARRANQUE LOCAL (para pruebas)
# ─────────────────────────────────────────────────────────────────

if __name__ == "__main__":
    uvicorn.run("proxy:app", host="0.0.0.0", port=8080, reload=True)
