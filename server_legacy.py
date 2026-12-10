from pathlib import Path
import json
import os
import sqlite3
import uuid
import re
import time
import unicodedata
import requests
import pytesseract
import io
import zipfile

from PIL import Image, ImageEnhance, ImageFilter, ImageOps
from io import BytesIO
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs, unquote
from email.utils import formatdate
import base64
import hashlib

try:
    from rapidfuzz.fuzz import ratio as _fuzz_ratio
except Exception:
    from difflib import SequenceMatcher
    def _fuzz_ratio(a,b): return SequenceMatcher(None,a,b).ratio()*100


# ============================================================
# CIME DOS MUNDOS 5.0 BETA SMART VISION
# BIBLIOTECA INTELIGENTE + OCR + PROGRESSO + CACHE + QA
# ============================================================

BASE = os.path.dirname(os.path.abspath(__file__))

# Em Vercel, o código publicado é somente leitura. Dados mutáveis precisam ir para /tmp.
DATA_DIR = os.getenv("CIME_DATA_DIR") or os.path.join(BASE, "CimeDados")
os.makedirs(DATA_DIR, exist_ok=True)
DB = os.path.join(DATA_DIR, "cime.db")
MEDIA = os.path.join(DATA_DIR, "media")

PORT = int(os.getenv("CIME_PORT", "8790"))

TESSERACT = r"C:\Program Files\Tesseract-OCR\tesseract.exe"

MAX_UPLOAD_SIZE = 15 * 1024 * 1024

JIKAN_URL = "https://api.jikan.moe/v4"
ANILIST_URL = "https://graphql.anilist.co"
JIKAN_TIMEOUT = 2
ANILIST_TIMEOUT = 3
CACHE_TTL_SECONDS = 30 * 24 * 60 * 60
KNOWN_ANIME_ALIASES = {
    "wistoria": {
        "canonical": "Tsue to Tsurugi no Wistoria",
        "english": "Wistoria: Wand and Sword",
        "aliases": ["Tsue to Tsurugi no Wistoria", "Wistoria: Wand and Sword", "Wistoria"]
    },
    "shadows house": {
        "canonical": "Shadows House",
        "english": "SHADOWS HOUSE",
        "aliases": ["Shadows House", "Shadow House", "シャドーハウス"]
    },
    "your name": {
        "canonical": "Your Name.",
        "english": "Your Name.",
        "aliases": ["Your Name", "Your Name.", "Kimi no Na wa.", "Kimi no Na wa", "君の名は。"]
    }
}


USER_AGENT = "CimeDosMundos/5.0 BETA SMART VISION PT"

OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "").strip()
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY", "").strip()
GEMINI_VISION_MODEL = os.getenv("GEMINI_VISION_MODEL", "gemini-3.8-flash").strip()
OPENAI_VISION_MODEL = os.getenv("OPENAI_VISION_MODEL", "gpt-5.6-sol").strip()
OPENAI_RESEARCH_MODEL = os.getenv("OPENAI_RESEARCH_MODEL", "gpt-5.6-sol").strip()
OPENAI_RESPONSES_URL = "https://api.openai.com/v1/responses"
OPENAI_VISION_TIMEOUT = 8
OPENAI_VISION_DEEP_TIMEOUT = 12
OPENAI_RESEARCH_TIMEOUT = 12
OPENAI_VISION_MAX_IMAGE = 10 * 1024 * 1024
OPENAI_RESEARCH_CACHE_TTL = 7 * 24 * 60 * 60
TMDB_TOKEN = os.getenv("TMDB_ACCESS_TOKEN", os.getenv("TMDB_TOKEN", "")).strip()
TMDB_API_KEY = os.getenv("TMDB_API_KEY", "").strip()

def tmdb_configured():
    """Reavalia as credenciais em runtime para suportar Vercel e testes isolados."""
    token=str(TMDB_TOKEN or os.getenv("TMDB_ACCESS_TOKEN") or os.getenv("TMDB_TOKEN") or "").strip()
    api_key=str(TMDB_API_KEY or os.getenv("TMDB_API_KEY") or "").strip()
    return bool(token or api_key)
KITSU_URL = "https://kitsu.io/api/edge"
KITSU_TIMEOUT = 3
SEARCH_MIN_CONFIDENCE = 62



# ============================================================
# IA VISUAL — OPENAI VISION
# ============================================================
VISION_SCHEMA = {
    "type": "object",
    "properties": {
        "recognized": {"type": "boolean"},
        "title": {"type": "string"},
        "aliases": {"type": "array", "items": {"type": "string"}},
        "category": {"type": "string", "enum": ["Anime", "Série", "Filme", "Desenho", ""]},
        "confidence": {"type": "number"},
        "season": {"type": ["integer", "null"]},
        "season_title": {"type": "string"},
        "arc": {"type": "string"},
        "episode": {"type": ["integer", "null"]},
        "season_evidence": {"type": "string"},
        "evidence": {"type": "string"},
        "visible_title_text": {"type": "string"},
        "alternatives": {"type": "array", "items": {
            "type": "object",
            "properties": {
                "title": {"type": "string"},
                "confidence": {"type": "number"},
                "evidence": {"type": "string"}
            },
            "required": ["title", "confidence", "evidence"],
            "additionalProperties": False
        }}
    },
    "required": ["recognized", "title", "aliases", "category", "confidence", "season", "season_title", "arc", "episode", "season_evidence", "evidence", "visible_title_text", "alternatives"],
    "additionalProperties": False
}

RESEARCH_SCHEMA = {
    "type": "object",
    "properties": {
        "found": {"type": "boolean"},
        "canonical_title": {"type": "string"},
        "title_english": {"type": "string"},
        "title_japanese": {"type": "string"},
        "aliases": {"type": "array", "items": {"type": "string"}},
        "category": {"type": "string", "enum": ["Anime", "Série", "Filme", "Desenho", ""]},
        "year": {"type": ["integer", "null"]},
        "status": {"type": "string"},
        "episodes": {"type": ["integer", "null"]},
        "score": {"type": ["number", "null"]},
        "genres": {"type": "array", "items": {"type": "string"}},
        "season": {"type": "string"},
        "season_number": {"type": ["integer", "null"]},
        "synopsis_pt": {"type": "string"},
        "cover_url": {"type": "string"},
        "release_status": {"type": "string"},
        "release_date": {"type": "string"},
        "next_season_number": {"type": ["integer", "null"]},
        "next_season_title": {"type": "string"},
        "confidence": {"type": "number"},
        "sources": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "url": {"type": "string"}},
            "required": ["title", "url"], "additionalProperties": False
        }}
    },
    "required": ["found", "canonical_title", "title_english", "title_japanese", "aliases", "category", "year", "status", "episodes", "score", "genres", "season", "season_number", "synopsis_pt", "cover_url", "release_status", "release_date", "next_season_number", "next_season_title", "confidence", "sources"],
    "additionalProperties": False
}

VISION_SYSTEM = """Você é a visão inteligente do Cime dos Mundos. Analise a imagem inteira como um humano, não apenas OCR.
OBJETIVO: identificar o anime, série, filme ou desenho principal mostrado na imagem.
REGRAS CRÍTICAS:
- NUNCA traduza o título para outra língua. Preserve o nome oficial/mais conhecido.
- Ignore botões, comentários, horários, curtidas, nomes de usuários, descrições, menus, legendas da interface e frases de conversa.
- Use o contexto visual: capa/poster, personagens, logotipo, layout, texto e idioma.
- Se o texto visível estiver quebrado, reconstrua usando o contexto visual.
- Se houver mais de uma obra, escolha a obra principal e descreva a evidência.
- Não transforme uma frase comum em título.
- Se o título estiver ilegível ou ausente, use personagens, logotipo, composição, cores, cenário e estilo como evidência visual; não dependa exclusivamente do OCR.
- Compare mentalmente as várias vistas da mesma imagem e não trate um crop como uma imagem diferente.
- Tente identificar explicitamente a TEMPORADA/SEASON. Procure pistas como \"Season 2\", \"2nd Season\", \"2ª temporada\", \"S2\", subtítulo do arco, ano e ordem da franquia.
- Se a temporada não estiver visível, deixe season nulo em vez de inventar.
- Se um arco corresponder inequivocamente a uma temporada conhecida, informe season, season_title e a evidência usada.
- Tente identificar episódio/capítulo quando houver marcação visível como EP 05, E05, Episode 5 ou equivalente.
- Na resposta season_evidence deve entrar o trecho visual que sustentou a temporada; se não houver, deixe vazio.
- Quando houver dúvida, forneça até 3 alternativas reais e distintas no campo alternatives.
- Nunca invente uma obra só porque ela parece visualmente parecida.
- Videoclipes, AMVs, músicas, trailers e vídeos promocionais NÃO são animes/episódios por si só; identifique a obra de origem somente quando personagens, título ou cena permitirem confirmar isso.
- Se a imagem mostrar um videoclipe ou material musical sem evidência clara de uma obra de anime, recognized=false e title vazio.
- Se não houver evidência suficiente, recognized=false e title vazio.
- confidence deve representar sua confiança real entre 0 e 1.
"""

def vision_configured():
    return bool(OPENAI_API_KEY)

def _prepare_vision_image(image_bytes):
    image = Image.open(BytesIO(image_bytes)).convert("RGB")
    # Mantém detalhes suficientes para texto pequeno sem mandar uma imagem gigantesca.
    image.thumbnail((1600, 1600), Image.Resampling.LANCZOS)
    out = BytesIO()
    image.save(out, format="JPEG", quality=90, optimize=True)
    data = out.getvalue()
    if len(data) > OPENAI_VISION_MAX_IMAGE:
        out = BytesIO()
        image.save(out, format="JPEG", quality=78, optimize=True)
        data = out.getvalue()
    return data

def _parse_json_from_text(text):
    text = str(text or "").strip()
    text = re.sub(r"^```(?:json)?\s*", "", text)
    text = re.sub(r"\s*```$", "", text)
    try:
        return json.loads(text)
    except Exception:
        m = re.search(r"\{.*\}", text, flags=re.S)
        if m:
            try: return json.loads(m.group(0))
            except Exception: pass
    return {}

def _response_output_text(data):
    if isinstance(data, dict) and data.get("output_text"):
        return str(data.get("output_text"))
    parts=[]
    for item in (data.get("output",[]) if isinstance(data,dict) else []):
        for c in (item.get("content",[]) if isinstance(item,dict) else []):
            if isinstance(c,dict) and c.get("text"):
                parts.append(str(c.get("text")))
    return "\n".join(parts).strip()

def _openai_headers():
    return {"Authorization": f"Bearer {OPENAI_API_KEY}", "Content-Type": "application/json"}

def _valid_ai_title(title):
    title=str(title or "").strip()
    if not title: return False
    try:
        if _is_ui_phrase(title) or _looks_like_sentence(title): return False
    except Exception:
        pass
    if len(title)>120 or len(title.split())>12: return False
    return True

def _ocr_cache_key(image_bytes, mode="anchor"):
    return hashlib.sha256(("ocr:" + mode + ":").encode("utf-8") + image_bytes).hexdigest()

def _ocr_cache_get(image_bytes, mode="anchor"):
    key=_ocr_cache_key(image_bytes, mode)
    try:
        c=db(); row=c.execute("SELECT data,created_at FROM ocr_cache WHERE image_sha=? AND mode=?",(key,mode)).fetchone(); c.close()
        if row and time.time()-float(row["created_at"]) < CACHE_TTL_SECONDS:
            return json.loads(row["data"])
    except Exception:
        pass
    return None

def _ocr_cache_put(image_bytes, data, mode="anchor"):
    try:
        key=_ocr_cache_key(image_bytes, mode)
        c=db(); c.execute("INSERT OR REPLACE INTO ocr_cache(image_sha,mode,data,created_at) VALUES(?,?,?,?)",(key,mode,json.dumps(data,ensure_ascii=False),time.time())); c.commit(); c.close()
    except Exception:
        pass

def _vision_cache_key(image_bytes, mode="fast"):
    return hashlib.sha256((mode + ":").encode("utf-8") + image_bytes).hexdigest()

def _vision_cache_get(image_bytes, mode="fast"):
    key=_vision_cache_key(image_bytes, mode)
    try:
        c=db(); row=c.execute("SELECT data,created_at FROM ai_vision_cache WHERE image_sha=?",(key,)).fetchone(); c.close()
        if row and time.time()-float(row["created_at"]) < 30*24*60*60:
            data=json.loads(row["data"]); data["cached"]=True; data["vision_mode"]=mode; return data
    except Exception: pass
    return None

def _vision_cache_put(image_bytes,data, mode="fast"):
    try:
        key=_vision_cache_key(image_bytes, mode)
        c=db(); c.execute("INSERT OR REPLACE INTO ai_vision_cache(image_sha,data,created_at) VALUES(?,?,?)",(key,json.dumps(data,ensure_ascii=False),time.time())); c.commit(); c.close()
    except Exception: pass

def _prepare_vision_views(image_bytes, deep=False):
    """Fast = uma única vista inteira. Deep = inteira + regiões de título/arco."""
    # Corrige a orientação EXIF antes de recortar ou enviar a imagem para a IA.
    image=ImageOps.exif_transpose(Image.open(BytesIO(image_bytes))).convert("RGB")
    image.thumbnail((1280,1280) if not deep else (1600,1600), Image.Resampling.LANCZOS)
    w,h=image.size
    if not deep:
        boxes=[("full",(0,0,w,h))]
    else:
        boxes=[("full",(0,0,w,h)),("top",(0,0,w,max(1,int(h*0.38)))),("bottom",(0,int(h*0.58),w,h))]
    views=[]
    for name,box in boxes:
        crop=image.crop(box)
        crop.thumbnail((1350,1350) if not deep else (1450,1450), Image.Resampling.LANCZOS)
        out=BytesIO(); crop.save(out,format="JPEG",quality=84 if not deep else 80,optimize=True)
        views.append((name,out.getvalue()))
    return views

def _assess_photo_quality(image):
    """Sinaliza nova foto somente quando há evidência objetiva de baixa qualidade."""
    try:
        w,h=image.size
        small=(w<640 or h<360)
        gray=ImageOps.grayscale(image)
        gray.thumbnail((512,512),Image.Resampling.LANCZOS)
        edges=gray.filter(ImageFilter.FIND_EDGES)
        hist=edges.histogram()
        total=max(1,sum(hist))
        mean=sum(i*n for i,n in enumerate(hist))/total
        variance=sum(((i-mean)**2)*n for i,n in enumerate(hist))/total
        luminance_hist=gray.histogram()
        pixels=max(1,sum(luminance_hist))
        brightness=sum(i*n for i,n in enumerate(luminance_hist))/pixels
        low_contrast=(brightness<24 or brightness>248)
        blurry=variance<14
        issues=[]
        if small: issues.append("resolução muito baixa")
        if blurry: issues.append("imagem muito desfocada")
        if low_contrast: issues.append("imagem muito escura ou clara")
        return {"recommend_new_photo":bool(issues),"issues":issues,
                "width":int(w),"height":int(h),"edge_variance":round(variance,1)}
    except Exception:
        # Falha na medição não significa que a foto esteja ruim.
        return {"recommend_new_photo":False,"issues":[]}


def inspect_uploaded_image(image_bytes):
    """Lê a imagem inteira e devolve metadados seguros para diagnóstico do upload."""
    if not isinstance(image_bytes, (bytes, bytearray)) or not image_bytes:
        raise ValueError("Imagem vazia ou arquivo não recebido.")

    try:
        with Image.open(BytesIO(image_bytes)) as source:
            image_format = str(source.format or "UNKNOWN").upper()
            original_mode = str(source.mode or "UNKNOWN")
            original_width, original_height = source.size
            if original_width < 1 or original_height < 1:
                raise ValueError("A imagem não possui dimensões válidas.")

            # load() força a decodificação dos pixels: verify() sozinho não garante
            # que todo o conteúdo possa ser efetivamente lido.
            source.load()
            try:
                orientation = int(source.getexif().get(274, 1) or 1)
            except Exception:
                orientation = 1

            oriented = ImageOps.exif_transpose(source)
            try:
                width, height = oriented.size
                if width < 1 or height < 1:
                    raise ValueError("A imagem não possui dimensões válidas.")
                # O pipeline visual trabalha em RGB. A forma H x W x 3 é
                # equivalente às dimensões de uma matriz de imagem com 3 canais.
                normalized = oriented.convert("RGB")
                try:
                    channels = len(normalized.getbands())
                    return {
                        "format": image_format,
                        "source_mode": original_mode,
                        "mode": normalized.mode,
                        "width": int(width),
                        "height": int(height),
                        "channels": int(channels),
                        "shape_hwc": [int(height), int(width), int(channels)],
                        "bytes": int(len(image_bytes)),
                        "megapixels": round((width * height) / 1000000, 2),
                        "exif_orientation": orientation,
                        "orientation_corrected": orientation not in (0, 1),
                        "decoder": "Pillow",
                        "photo_quality": _assess_photo_quality(normalized)
                    }
                finally:
                    normalized.close()
            finally:
                if oriented is not source:
                    oriented.close()
    except ValueError:
        raise
    except Exception as error:
        raise ValueError("O arquivo enviado não é uma imagem válida ou está danificado.") from error


def openai_vision_analyze(image_bytes, ocr_hint="", deep=False):
    mode="deep" if deep else "fast"
    cached=_vision_cache_get(image_bytes, mode) if vision_configured() else None
    if cached is not None:
        return cached
    if not vision_configured():
        return {"configured":False,"recognized":False,"reason":"OPENAI_API_KEY não configurada.","vision_mode":mode}
    try:
        views=_prepare_vision_views(image_bytes, deep=deep)
        depth_note = "ANÁLISE PROFUNDA: use todas as vistas, confirme a franquia e temporada/arco." if deep else "CAMINHO RÁPIDO: use a vista inteira e responda sem procurar detalhes desnecessários."
        prompt=VISION_SYSTEM + "\n" + depth_note + "\nOCR local auxiliar (pode estar errado): " + str(ocr_hint or "")[:1800]
        content=[{"type":"input_text","text":prompt + "\nAs imagens abaixo são recortes da MESMA imagem original; não confunda texto promocional com o título da obra."}]
        for name,data in views:
            content.append({"type":"input_text","text":f"Vista: {name}"})
            content.append({"type":"input_image","image_url":f"data:image/jpeg;base64,{base64.b64encode(data).decode('ascii')}"})
        payload={
            "model": OPENAI_VISION_MODEL,
            "reasoning":{"effort":"low" if not deep else "medium"},
            "input":[{"role":"user","content":content}],
            "text":{"format":{"type":"json_schema","name":"cime_vision","strict":True,"schema":VISION_SCHEMA}}
        }
        timeout=OPENAI_VISION_DEEP_TIMEOUT if deep else OPENAI_VISION_TIMEOUT
        r=requests.post(OPENAI_RESPONSES_URL, headers=_openai_headers(), json=payload, timeout=timeout)
        if not r.ok:
            return {"configured":True,"recognized":False,"error":f"OpenAI Vision HTTP {r.status_code}","model":OPENAI_VISION_MODEL,"vision_mode":mode}
        data=r.json(); obj=_parse_json_from_text(_response_output_text(data))
        title=str(obj.get("title") or "").strip()
        try: conf=max(0,min(1,float(obj.get("confidence") or 0)))
        except Exception: conf=0.0
        valid_title=_valid_ai_title(title)
        recognized=bool(obj.get("recognized")) and valid_title and conf>=0.70
        aliases=[str(x).strip() for x in (obj.get("aliases") or []) if str(x).strip()][:8]
        alternatives=[]
        for a in (obj.get("alternatives") or [])[:4]:
            try:
                at=str(a.get("title") or "").strip(); ac=max(0.0,min(1.0,float(a.get("confidence") or 0)))
                if at and _valid_ai_title(at): alternatives.append({"title":at,"confidence":ac,"evidence":str(a.get("evidence") or "")})
            except Exception: continue
        season=obj.get("season")
        season_title=str(obj.get("season_title") or "")
        arc=str(obj.get("arc") or "")
        season_evidence=str(obj.get("season_evidence") or "")
        hint=infer_season_from_title_text(" ".join([title,season_title,arc,str(obj.get("visible_title_text") or "")]))
        if season is None and hint.get("verified_hint"): season=hint.get("season")
        if not season_title and hint.get("season_title"): season_title=hint.get("season_title")
        if not arc and hint.get("arc"): arc=hint.get("arc")
        result={"configured":True,"recognized":recognized,
                "title":title if recognized else "","title_raw":title if valid_title else "",
                "aliases":aliases,"category":str(obj.get("category") or ""),"confidence":conf,
                "season":season,"season_title":season_title,"arc":arc,"episode":obj.get("episode"),"season_evidence":season_evidence,
                "evidence":str(obj.get("evidence") or ""),"visible_title_text":str(obj.get("visible_title_text") or ""),
                "alternatives":alternatives,"model":OPENAI_VISION_MODEL,"cached":False,"vision_mode":mode}
        _vision_cache_put(image_bytes,result,mode)
        return result
    except Exception as e:
        return {"configured":True,"recognized":False,"error":str(e),"model":OPENAI_VISION_MODEL,"vision_mode":mode}


def gemini_vision_configured():
    return bool(GEMINI_API_KEY)


def gemini_vision_analyze(image_bytes, ocr_hint="", deep=False):
    """Fallback visual com Gemini quando OpenAI não está configurada."""
    mode="gemini_deep" if deep else "gemini_fast"
    if not gemini_vision_configured():
        return {"configured":False,"recognized":False,"reason":"GEMINI_API_KEY não configurada.","vision_mode":mode}
    cached=_vision_cache_get(image_bytes,mode)
    if cached is not None:
        cached["provider"]="Gemini"
        return cached
    try:
        views=_prepare_vision_views(image_bytes,deep=deep)
        prompt=(
            "Você identifica animes, séries, filmes e desenhos em imagens. "
            "Identifique a obra principal usando texto, logotipo, personagens, cenário e composição visual. "
            "Não dependa somente de OCR: use as pistas visuais quando o título estiver ausente ou estilizado. "
            "Não invente: se a evidência não sustentar uma identificação, retorne recognized=false e title vazio. "
            "Preserve o título oficial; não traduza nem reescreva o nome. Ignore menus, nomes de perfis, legendas da interface e botões. "
            "Tente identificar a temporada apenas quando houver pista visível ou inequívoca; caso contrário use null. "
            "Responda APENAS com JSON válido neste formato: "
            '{"recognized":false,"title":"","aliases":[],"category":"","confidence":0.0,'
            '"season":null,"season_title":"","arc":"","episode":null,"evidence":"","visible_title_text":"","alternatives":[]} '
            "category deve ser Anime, Série, Filme, Desenho ou string vazia. "
            "confidence deve ser decimal entre 0 e 1 e representar a confiança real. "
            "aliases deve conter no máximo 5 nomes oficiais alternativos. alternatives deve conter até 3 objetos "
            'com "title" e "confidence".'
        )
        if deep:
            prompt+=" Faça uma segunda análise mais cuidadosa das três vistas da mesma imagem e compare as pistas entre elas."
        if ocr_hint:
            prompt+="\nTexto OCR auxiliar (pode conter erros; use apenas como pista): "+str(ocr_hint)[:1500]
        parts=[{"text":prompt}]
        for name,data in views:
            parts.append({"text":"Vista da imagem: "+name})
            parts.append({"inline_data":{"mime_type":"image/jpeg","data":base64.b64encode(data).decode("ascii")}})
        payload={
            "contents":[{"role":"user","parts":parts}],
            "generationConfig":{"responseMimeType":"application/json","thinkingConfig":{"thinkingLevel":"low" if not deep else "medium"}}
        }
        endpoint="https://generativelanguage.googleapis.com/v1beta/models/"+GEMINI_VISION_MODEL+":generateContent"
        response=requests.post(endpoint,headers={"x-goog-api-key":GEMINI_API_KEY,"Content-Type":"application/json"},json=payload,timeout=22 if deep else 16)
        if not response.ok:
            detail=""
            try: detail=str((response.json().get("error") or {}).get("message") or "")[:240]
            except Exception: pass
            result={"configured":True,"recognized":False,"error":"Gemini Vision HTTP "+str(response.status_code)+((": "+detail) if detail else ""),"model":GEMINI_VISION_MODEL,"vision_mode":mode,"provider":"Gemini"}
            return result
        body=response.json()
        text="\n".join(str(p.get("text") or "") for candidate in (body.get("candidates") or []) for p in ((candidate.get("content") or {}).get("parts") or []) if p.get("text"))
        obj=_parse_json_from_text(text)
        title=str(obj.get("title") or "").strip()
        try: confidence=max(0.0,min(1.0,float(obj.get("confidence") or 0)))
        except Exception: confidence=0.0
        valid=_valid_ai_title(title)
        recognized=bool(obj.get("recognized")) and valid and confidence>=0.68
        aliases=[str(value).strip() for value in (obj.get("aliases") or []) if str(value).strip()][:5]
        alternatives=[]
        for item in (obj.get("alternatives") or [])[:3]:
            if not isinstance(item,dict): continue
            candidate_title=str(item.get("title") or "").strip()
            try: candidate_confidence=max(0.0,min(1.0,float(item.get("confidence") or 0)))
            except Exception: candidate_confidence=0.0
            if _valid_ai_title(candidate_title):
                alternatives.append({"title":candidate_title,"confidence":candidate_confidence,"evidence":""})
        season=obj.get("season")
        try:
            if season is not None: season=max(1,min(99,int(season)))
        except Exception: season=None
        result={
            "configured":True,"recognized":recognized,
            "title":title if recognized else "",
            "title_raw":title if valid else "",
            "aliases":aliases,"category":str(obj.get("category") or ""),
            "confidence":confidence,"season":season,
            "season_title":str(obj.get("season_title") or ""),
            "arc":str(obj.get("arc") or ""),
            "episode":obj.get("episode"),
            "season_evidence":"",
            "evidence":str(obj.get("evidence") or ""),
            "visible_title_text":str(obj.get("visible_title_text") or ""),
            "alternatives":alternatives,
            "model":GEMINI_VISION_MODEL,"cached":False,
            "vision_mode":mode,"provider":"Gemini"
        }
        hint=infer_season_from_title_text(" ".join([title,result["season_title"],result["arc"],result["visible_title_text"]]))
        if result["season"] is None and hint.get("verified_hint"): result["season"]=hint.get("season")
        if not result["season_title"] and hint.get("season_title"): result["season_title"]=hint.get("season_title")
        if not result["arc"] and hint.get("arc"): result["arc"]=hint.get("arc")
        _vision_cache_put(image_bytes,result,mode)
        return result
    except Exception as error:
        return {"configured":True,"recognized":False,"error":str(error)[:320],"model":GEMINI_VISION_MODEL,"vision_mode":mode,"provider":"Gemini"}


def image_vision_configured():
    """True quando pelo menos um provedor de visão está disponível."""
    return bool(vision_configured() or gemini_vision_configured())


def image_vision_analyze(image_bytes, ocr_hint="", deep=False):
    """Executa visão com fallback entre provedores e conserva o melhor resultado."""
    attempts=[]
    errors=[]

    if vision_configured():
        try:
            result=openai_vision_analyze(image_bytes,ocr_hint,deep)
            if isinstance(result,dict):
                result=dict(result)
                result.setdefault("provider","OpenAI")
                attempts.append(("OpenAI",result))
                try: confidence=float(result.get("confidence") or 0)
                except Exception: confidence=0.0
                # Uma identificação muito forte não precisa pagar uma segunda chamada.
                if result.get("recognized") and confidence>=0.90:
                    result["providers_tried"]=["OpenAI"]
                    result["fallback_used"]=False
                    return result
                if result.get("error"):
                    errors.append("OpenAI: "+str(result["error"])[:240])
            else:
                errors.append("OpenAI: resposta inválida.")
        except Exception as error:
            errors.append("OpenAI: "+str(error)[:240])

    if gemini_vision_configured():
        try:
            result=gemini_vision_analyze(image_bytes,ocr_hint,deep)
            if isinstance(result,dict):
                result=dict(result)
                result.setdefault("provider","Gemini")
                attempts.append(("Gemini",result))
                if result.get("error"):
                    errors.append("Gemini: "+str(result["error"])[:240])
            else:
                errors.append("Gemini: resposta inválida.")
        except Exception as error:
            errors.append("Gemini: "+str(error)[:240])

    if not attempts:
        message="Nenhum provedor de IA visual está configurado nesta implantação."
        if errors:
            message+=" "+ " | ".join(errors[:2])
        return {
            "configured":image_vision_configured(),
            "recognized":False,
            "error":message,
            "providers_tried":[],
            "vision_mode":"deep" if deep else "fast"
        }

    def rank(entry):
        result=entry[1]
        try: confidence=max(0.0,min(1.0,float(result.get("confidence") or 0)))
        except Exception: confidence=0.0
        return (1 if result.get("recognized") else 0,confidence)

    provider,best=max(attempts,key=rank)
    best=dict(best)
    best.setdefault("provider",provider)
    best["providers_tried"]=[name for name,_ in attempts]
    best["fallback_used"]=len(attempts)>1 or (provider=="Gemini" and bool(errors))
    if errors:
        best["fallback_errors"]=errors[:3]
    return best


def is_trace_moe_screenshot_candidate(image_bytes):
    """Evita enviar pôsteres/capas verticais ao mecanismo de busca de cenas."""
    try:
        image=ImageOps.exif_transpose(Image.open(BytesIO(image_bytes)))
        width,height=image.size
        if width<320 or height<180:
            return False
        ratio=float(width)/max(1,float(height))
        # Cenas originais costumam ser 16:9 ou 4:3. Capas verticais,
        # thumbnails quadradas e banners panorâmicos não são bons candidatos.
        return 1.20<=ratio<=2.15
    except Exception:
        return False


def trace_moe_identify(image_bytes):
    """Busca reversa de cenas de anime; normaliza formatos e orientação antes do envio."""
    try:
        source=ImageOps.exif_transpose(Image.open(BytesIO(image_bytes))).convert("RGB")
        source.thumbnail((1600,1600),Image.Resampling.LANCZOS)
        normalized=BytesIO()
        source.save(normalized,format="JPEG",quality=88,optimize=True)
        visual_bytes=normalized.getvalue()
        response=requests.post(
            "https://api.trace.moe/search",
            params={"anilistInfo":"1","cutBorders":"1"},
            files={"image":("cime-recognition.jpg",visual_bytes,"image/jpeg")},
            headers={"User-Agent":USER_AGENT,"Accept":"application/json"},
            timeout=(3,8)
        )
        if not response.ok:
            return {"configured":True,"recognized":False,"provider":"trace.moe","error":f"HTTP {response.status_code}"}
        payload=response.json()
        matches=payload.get("result") or []
        if not matches:
            return {"configured":True,"recognized":False,"provider":"trace.moe","reason":"Nenhuma cena compatível no catálogo visual."}
        best=matches[0] if isinstance(matches[0],dict) else {}
        try: similarity=max(0.0,min(1.0,float(best.get("similarity") or 0)))
        except Exception: similarity=0.0
        anilist=best.get("anilist") or {}
        # trace.moe também indexa vídeos musicais. Eles não podem ser tratados
        # como episódio de anime, mesmo quando há semelhança visual.
        anilist_format=str(anilist.get("format") or "").strip().upper()
        if anilist_format == "MUSIC":
            return {"configured":True,"recognized":False,"provider":"trace.moe",
                    "similarity":similarity,"reason":"A correspondência visual pertence a um videoclipe, não a um anime."}
        titles=anilist.get("title") or {}
        english=str(titles.get("english") or "").strip()
        romaji=str(titles.get("romaji") or "").strip()
        native=str(titles.get("native") or "").strip()
        title=english or romaji or native
        if not title or similarity<0.92:
            return {"configured":True,"recognized":False,"provider":"trace.moe","similarity":similarity,
                    "trace_format":anilist_format,
                    "reason":"A semelhança visual ficou abaixo do limite reforçado de confirmação."}
        aliases=[name for name in (english,romaji,native) if name and name!=title]
        filename=str(best.get("filename") or "")
        season_hint=infer_season_from_title_text(filename)
        season=season_hint.get("season") if season_hint.get("verified_hint") else None
        return {
            "configured":True,"recognized":True,"title":title,"title_raw":title,
            "aliases":aliases[:5],"category":"Anime","confidence":similarity,
            "season":season,"season_title":season_hint.get("season_title") or "",
            "arc":season_hint.get("arc") or "","episode":best.get("episode"),
            "season_evidence":filename,"evidence":f"Cena compatível ({similarity:.0%})",
            "visible_title_text":"","alternatives":[],"model":"trace.moe",
            "provider":"trace.moe","vision_mode":"reverse_scene_search",
            "trace_similarity":similarity,"trace_episode":best.get("episode"),
            "trace_anilist_id":anilist.get("id"),"trace_filename":filename,
            "trace_format":anilist_format
        }
    except requests.Timeout:
        return {"configured":True,"recognized":False,"provider":"trace.moe","error":"A busca visual demorou mais que o limite."}
    except Exception as error:
        return {"configured":True,"recognized":False,"provider":"trace.moe","error":str(error)[:240]}


# ============================================================
# IA OPENAI — VISÃO + PESQUISA WEB EM UMA ÚNICA ETAPA
# ============================================================
COMBINED_SCHEMA = {
    "type": "object",
    "properties": {
        "recognized": {"type": "boolean"},
        "verified": {"type": "boolean"},
        "canonical_title": {"type": "string"},
        "title_english": {"type": "string"},
        "title_japanese": {"type": "string"},
        "aliases": {"type": "array", "items": {"type": "string"}},
        "category": {"type": "string", "enum": ["Anime", "Série", "Filme", "Desenho", ""]},
        "season": {"type": ["integer", "null"]},
        "episode": {"type": ["integer", "null"]},
        "year": {"type": ["integer", "null"]},
        "status": {"type": "string"},
        "episodes": {"type": ["integer", "null"]},
        "score": {"type": ["number", "null"]},
        "genres": {"type": "array", "items": {"type": "string"}},
        "synopsis_pt": {"type": "string"},
        "cover_url": {"type": "string"},
        "release_status": {"type": "string"},
        "release_date": {"type": "string"},
        "next_season_number": {"type": ["integer", "null"]},
        "next_season_title": {"type": "string"},
        "confidence": {"type": "number"},
        "evidence": {"type": "string"},
        "sources": {"type": "array", "items": {
            "type": "object",
            "properties": {"title": {"type": "string"}, "url": {"type": "string"}},
            "required": ["title", "url"],
            "additionalProperties": False
        }}
    },
    "required": [
        "recognized", "verified", "canonical_title", "title_english", "title_japanese", "aliases",
        "category", "season", "episode", "year", "status", "episodes", "score", "genres",
        "synopsis_pt", "cover_url", "release_status", "release_date", "next_season_number",
        "next_season_title", "confidence", "evidence", "sources"
    ],
    "additionalProperties": False
}

COMBINED_SYSTEM = """Você é a IA principal do Cime dos Mundos. Você recebe UMA imagem e precisa fazer duas coisas: (1) entender visualmente qual obra está sendo mostrada e (2) confirmar essa obra pesquisando na web. Não use OCR como autoridade; OCR é apenas uma pista.

REGRAS DE IDENTIFICAÇÃO:
- Analise a imagem inteira como um humano.
- Procure o título principal na capa, logo, cabeçalho, poster ou página de streaming.
- Ignore botões, comentários, horários, curtidas, menus, nomes de usuários, descrições e textos secundários.
- NÃO traduza títulos. "Fire Force" continua "Fire Force". Um título traduzido só pode ser tratado como alias para procurar o título oficial.
- Se houver texto quebrado, reconstrua pelo contexto visual.
- Não aceite um trecho genérico como título (ex.: "Arte da", "Curtir", "Apareceu").
- Videoclipes, AMVs, músicas, trailers e vídeos promocionais não são automaticamente animes. Não use o título da música como título do anime.
- Se a imagem mostrar um videoclipe sem evidência clara da obra de origem, recognized=false, found=false e canonical_title vazio.
- Se a imagem não permitir uma identificação confiável, recognized=false.
- Se houver temporada/arco visível (por exemplo, "Swordsmith Village"), identifique temporada e arco separadamente.
- Nunca deduza uma temporada apenas por aparência do personagem; use texto visível e conhecimento verificável.

REGRAS DE PESQUISA:
- Depois de formular o título provável, pesquise na web para confirmar a obra.
- Não aceite uma coincidência apenas porque uma palavra é igual.
- Prefira fontes oficiais e bases fortes: site oficial, MyAnimeList/Jikan, AniList, Crunchyroll e bases reconhecidas; para séries/filmes use fontes apropriadas.
- Se houver várias temporadas, trate-as como uma única série e identifique a temporada correta.
- Para próxima temporada, informe a data oficial somente quando existir; nunca invente.
- Traduza somente a sinopse e rótulos para português do Brasil.
- Retorne somente o objeto JSON conforme o esquema.
"""

def openai_vision_web_identify(image_bytes, ocr_hint=""):
    if not vision_configured():
        return {"configured": False, "recognized": False, "found": False, "reason": "OPENAI_API_KEY não configurada."}
    try:
        prepared = _prepare_vision_image(image_bytes)
        b64 = base64.b64encode(prepared).decode("ascii")
        hint = str(ocr_hint or "").strip()[:1600]
        prompt = COMBINED_SYSTEM
        if hint:
            prompt += "\n\nOCR auxiliar (pode estar errado; nunca trate como autoridade):\n" + hint
        payload = {
            "model": OPENAI_VISION_MODEL,
            "reasoning": {"effort": "low"},
            "tools": [{"type": "web_search"}],
            "input": [{"role": "user", "content": [
                {"type": "input_text", "text": prompt},
                {"type": "input_image", "image_url": f"data:image/jpeg;base64,{b64}"}
            ]}],
            "text": {"format": {"type": "json_schema", "name": "cime_vision_web", "strict": True, "schema": COMBINED_SCHEMA}}
        }
        r = requests.post(OPENAI_RESPONSES_URL, headers=_openai_headers(), json=payload, timeout=OPENAI_VISION_TIMEOUT)
        if not r.ok:
            return {"configured": True, "recognized": False, "found": False, "error": f"OpenAI Vision+Web HTTP {r.status_code}", "model": OPENAI_VISION_MODEL}
        data = r.json()
        obj = _parse_json_from_text(_response_output_text(data))
        title = str(obj.get("canonical_title") or "").strip()
        try: conf = max(0.0, min(1.0, float(obj.get("confidence") or 0)))
        except Exception: conf = 0.0
        recognized = bool(obj.get("recognized")) and _valid_ai_title(title) and conf >= 0.72
        found = bool(obj.get("verified")) and recognized and bool(title)
        return {
            "configured": True,
            "recognized": recognized,
            "found": found,
            "title": title if recognized else "",
            "canonical_title": title if found else (title if recognized else ""),
            "title_english": str(obj.get("title_english") or "").strip(),
            "title_japanese": str(obj.get("title_japanese") or "").strip(),
            "aliases": [str(x).strip() for x in (obj.get("aliases") or []) if str(x).strip()][:8],
            "category": str(obj.get("category") or ""),
            "season": obj.get("season"),
            "season_number": obj.get("season"),
            "episode": obj.get("episode"),
            "year": obj.get("year"),
            "status": str(obj.get("status") or ""),
            "episodes": obj.get("episodes"),
            "score": obj.get("score"),
            "genres": [str(x).strip() for x in (obj.get("genres") or []) if str(x).strip()][:12],
            "synopsis_pt": str(obj.get("synopsis_pt") or ""),
            "cover_url": str(obj.get("cover_url") or ""),
            "release_status": str(obj.get("release_status") or ""),
            "release_date": str(obj.get("release_date") or ""),
            "next_season_number": obj.get("next_season_number"),
            "next_season_title": str(obj.get("next_season_title") or ""),
            "confidence": conf,
            "evidence": str(obj.get("evidence") or ""),
            "sources": obj.get("sources") if isinstance(obj.get("sources"), list) else [],
            "model": OPENAI_VISION_MODEL,
            "combined": True,
        }
    except Exception as e:
        return {"configured": True, "recognized": False, "found": False, "error": str(e), "model": OPENAI_VISION_MODEL}

def _cache_ai_get(query):
    key=normalizar_texto(query)
    if not key: return None
    try:
        conn=db(); row=conn.execute("SELECT data,created_at FROM ai_research_cache WHERE query=?",(key,)).fetchone(); conn.close()
        if row and time.time()-float(row["created_at"]) < OPENAI_RESEARCH_CACHE_TTL:
            return json.loads(row["data"])
    except Exception: pass
    return None

def _cache_ai_put(query, data):
    key=normalizar_texto(query)
    if not key: return
    try:
        conn=db(); conn.execute("INSERT OR REPLACE INTO ai_research_cache(query,data,created_at) VALUES(?,?,?)",(key,json.dumps(data,ensure_ascii=False),time.time())); conn.commit(); conn.close()
    except Exception: pass

def openai_web_research(title, aliases=None, category_hint=""):
    if not vision_configured():
        return {"configured":False,"found":False,"reason":"OPENAI_API_KEY não configurada."}
    title=str(title or "").strip()
    if not title: return {"configured":True,"found":False,"reason":"Título vazio."}
    cached=_cache_ai_get(title)
    if cached is not None:
        cached["cached"]=True; return cached
    aliases=[str(x).strip() for x in (aliases or []) if str(x).strip()][:5]
    alias_text=", ".join(aliases)
    prompt=f"""Você é o pesquisador do Cime dos Mundos. Pesquise na web e identifique com alta precisão esta obra: {title!r}.
Possíveis títulos alternativos: {alias_text or 'nenhum'}.
Tipo sugerido: {category_hint or 'desconhecido'}.
REGRAS:
1) O título retornado deve ser o nome oficial/mais conhecido, nunca uma tradução inventada.
2) Confirme que a obra realmente existe e que corresponde ao título pesquisado; não aceite resultados apenas porque compartilham uma palavra genérica.
3) Priorize fontes oficiais (site do estúdio/distribuidora/emissora), bases conhecidas e páginas recentes; use múltiplas fontes quando houver dúvida.
4) Para anime, priorize MyAnimeList/Jikan, AniList e fonte oficial; para séries, use fonte oficial/TVMaze/IMDb quando relevante; para filmes, fontes oficiais/IMDb/Wikidata quando úteis.
5) Se for uma próxima temporada, procure anúncio oficial e data de estreia. Se a data não existir, diga explicitamente que ainda não foi anunciada; nunca invente.
6) Traduza apenas a sinopse para português do Brasil e os rótulos de gêneros/status para a interface.
7) Retorne JSON seguindo exatamente o esquema solicitado. Se a evidência não for suficiente, found=false.
"""
    payload={
        "model": OPENAI_RESEARCH_MODEL,
        "tools":[{"type":"web_search"}],
        "input":prompt,
        "text":{"format":{"type":"json_schema","name":"cime_research","strict":True,"schema":RESEARCH_SCHEMA}}
    }
    try:
        r=requests.post(OPENAI_RESPONSES_URL,headers=_openai_headers(),json=payload,timeout=OPENAI_RESEARCH_TIMEOUT)
        if not r.ok:
            return {"configured":True,"found":False,"error":f"OpenAI Web Search HTTP {r.status_code}","model":OPENAI_RESEARCH_MODEL}
        data=r.json(); obj=_parse_json_from_text(_response_output_text(data))
        result={"configured":True,"found":bool(obj.get("found")),"canonical_title":str(obj.get("canonical_title") or "").strip(),"title":str(obj.get("canonical_title") or "").strip(),"title_english":str(obj.get("title_english") or "").strip(),"title_japanese":str(obj.get("title_japanese") or "").strip(),"aliases":[str(x).strip() for x in (obj.get("aliases") or []) if str(x).strip()][:8],"category":str(obj.get("category") or ""),"year":obj.get("year"),"status":str(obj.get("status") or ""),"episodes":obj.get("episodes"),"score":obj.get("score"),"genres":[str(x).strip() for x in (obj.get("genres") or []) if str(x).strip()],"season":str(obj.get("season") or ""),"season_number":obj.get("season_number"),"synopsis_pt":str(obj.get("synopsis_pt") or ""),"cover_url":str(obj.get("cover_url") or ""),"release_status":str(obj.get("release_status") or ""),"release_date":str(obj.get("release_date") or ""),"next_season_number":obj.get("next_season_number"),"next_season_title":str(obj.get("next_season_title") or ""),"confidence":obj.get("confidence"),"sources":obj.get("sources") if isinstance(obj.get("sources"),list) else [],"model":OPENAI_RESEARCH_MODEL,"cached":False}
        if result["found"] and result["canonical_title"]:
            _cache_ai_put(title,result)
        return result
    except Exception as e:
        return {"configured":True,"found":False,"error":str(e),"model":OPENAI_RESEARCH_MODEL}

# ============================================================
# CONFIGURAÇÃO DO TESSERACT
# ============================================================

def _find_tesseract():
    """Encontra o Tesseract de forma portável (Windows/Linux/macOS)."""
    candidates = [
        os.getenv("TESSERACT_CMD", "").strip(),
        TESSERACT,
        r"C:\Program Files\Tesseract-OCR\tesseract.exe",
        r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
        "/usr/bin/tesseract",
        "/usr/local/bin/tesseract",
        "/opt/homebrew/bin/tesseract",
    ]
    for path in candidates:
        if path and os.path.isfile(path):
            return path
    try:
        import shutil
        found = shutil.which("tesseract")
        if found:
            return found
    except Exception:
        pass
    return ""

_TESSERACT_EXECUTABLE = _find_tesseract()
TESSERACT = _TESSERACT_EXECUTABLE or TESSERACT
TESSERACT_AVAILABLE = bool(_TESSERACT_EXECUTABLE)
pytesseract.pytesseract.tesseract_cmd = TESSERACT

def _ocr_language():
    """Escolhe o melhor idioma instalado sem quebrar em máquinas sem por.traineddata."""
    try:
        langs = set(pytesseract.get_languages(config=""))
    except Exception:
        langs = set()
    if "por" in langs and "eng" in langs:
        return "por+eng"
    if "eng" in langs:
        return "eng"
    if "por" in langs:
        return "por"
    return "eng"

OCR_LANGUAGE = _ocr_language()


# ============================================================
# PASTAS
# ============================================================

os.makedirs(MEDIA, exist_ok=True)


# ============================================================
# BANCO DE DADOS
# ============================================================

def db():
    conn = sqlite3.connect(
        DB,
        timeout=10
    )

    conn.row_factory = sqlite3.Row

    return conn


def init_db():

    conn = db()

    conn.execute("""
        CREATE TABLE IF NOT EXISTS titles (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL,
            category TEXT NOT NULL DEFAULT 'Anime',
            status TEXT NOT NULL DEFAULT 'Quero assistir',
            rating REAL,
            start_date TEXT,
            end_date TEXT,
            cover TEXT,
            notes TEXT DEFAULT '',
            created_at TEXT NOT NULL
        )
    """)

    conn.execute("CREATE TABLE IF NOT EXISTS anime_cache (query TEXT PRIMARY KEY, data TEXT NOT NULL, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS ai_research_cache (query TEXT PRIMARY KEY, data TEXT NOT NULL, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS ai_vision_cache (image_sha TEXT PRIMARY KEY, data TEXT NOT NULL, created_at REAL NOT NULL)")
    conn.execute("CREATE TABLE IF NOT EXISTS ocr_cache (image_sha TEXT PRIMARY KEY, mode TEXT NOT NULL, data TEXT NOT NULL, created_at REAL NOT NULL)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ocr_cache_created ON ocr_cache(created_at)")
    conn.execute("""CREATE TABLE IF NOT EXISTS watch_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        title_id INTEGER NOT NULL,
        season INTEGER NOT NULL DEFAULT 1,
        episode INTEGER NOT NULL DEFAULT 0,
        watched_at TEXT NOT NULL,
        FOREIGN KEY(title_id) REFERENCES titles(id) ON DELETE CASCADE
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_history_title ON watch_history(title_id, watched_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_history_watched_at ON watch_history(watched_at DESC)")
    conn.execute("""CREATE TABLE IF NOT EXISTS imported_history (
        id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT NOT NULL, source_title TEXT NOT NULL, watched_at TEXT DEFAULT '', profile TEXT DEFAULT '', season INTEGER, episode INTEGER, title_id INTEGER, created_at TEXT NOT NULL,
        UNIQUE(source,source_title,watched_at,profile)
    )""")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_imported_history_source ON imported_history(source, created_at DESC)")
    try:
        conn.execute("DELETE FROM watch_history WHERE id NOT IN (SELECT MIN(id) FROM watch_history GROUP BY title_id, season, episode)")
        conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_history_episode ON watch_history(title_id, season, episode)")
    except sqlite3.IntegrityError:
        pass

    # Migração segura: versões anteriores não tinham o total de episódios.
    cols = {row[1] for row in conn.execute("PRAGMA table_info(titles)").fetchall()}
    if "episodes" not in cols:
        conn.execute("ALTER TABLE titles ADD COLUMN episodes INTEGER")

    migrations = {
        "current_episode": "INTEGER NOT NULL DEFAULT 0",
        "current_season": "INTEGER NOT NULL DEFAULT 1",
        "total_seasons": "INTEGER",
        "favorite": "INTEGER NOT NULL DEFAULT 0",
        "last_watched_at": "TEXT DEFAULT ''",
        "title_english": "TEXT DEFAULT ''",
        "title_japanese": "TEXT DEFAULT ''",
        "title_romaji": "TEXT DEFAULT ''",
        "banner": "TEXT DEFAULT ''",
        "external_ids": "TEXT DEFAULT '{}'",
        "release_status": "TEXT DEFAULT ''",
        "release_date": "TEXT DEFAULT ''",
        "synopsis": "TEXT DEFAULT ''",
        "year": "INTEGER",
        "season": "TEXT DEFAULT ''",
        "duration": "TEXT DEFAULT ''",
        "genres": "TEXT DEFAULT ''",
        "source_id": "TEXT DEFAULT ''",
        "watch_rate": "REAL DEFAULT 2",
        "completed_at": "TEXT DEFAULT ''",
        "franchise_key": "TEXT DEFAULT ''",
        "season_covers": "TEXT DEFAULT '[]'",
        "seasons_json": "TEXT DEFAULT '[]'",
        "total_episodes": "INTEGER",
        "synopsis_pt": "TEXT DEFAULT ''",
        "local_cover_photos": "TEXT DEFAULT '[]'",
        "cover_collage": "TEXT DEFAULT ''",
        "history_sources": "TEXT DEFAULT '[]'"
    }
    for col, definition in migrations.items():
        if col not in cols:
            conn.execute(f"ALTER TABLE titles ADD COLUMN {col} {definition}")

    conn.execute("CREATE INDEX IF NOT EXISTS idx_titles_status ON titles(status)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_titles_favorite ON titles(favorite)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_titles_source_id ON titles(source_id)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_titles_last_watched ON titles(last_watched_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_titles_category ON titles(category)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_titles_created ON titles(created_at DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_titles_franchise ON titles(franchise_key)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_imported_history_title ON imported_history(title_id, created_at DESC)")

    conn.commit()
    conn.close()
    try:
        migrate_franchise_groups()
        repair_all_progress_positions()
    except Exception as e:
        print("Migração/reparo de temporadas ignorado:", e)


# ============================================================
# BIBLIOTECA
# ============================================================

_LIBRARY_CACHE = {}
_LIBRARY_CACHE_LIMIT = 4

def _library_db_stamp():
    try:
        conn=db(); row=conn.execute('PRAGMA database_list').fetchone(); path=str(row[2] or '') if row else str(DB); conn.close()
    except Exception:
        path=str(DB)
    return (path,)

def invalidate_library_cache():
    _LIBRARY_CACHE.clear()

def _library_cached(key, builder):
    hit = _LIBRARY_CACHE.get(key)
    if hit is not None:
        return hit
    value = builder()
    _LIBRARY_CACHE[key] = value
    while len(_LIBRARY_CACHE) > _LIBRARY_CACHE_LIMIT:
        _LIBRARY_CACHE.pop(next(iter(_LIBRARY_CACHE)))
    return value

def all_titles():
    stamp = _library_db_stamp()
    key = ('titles', stamp)
    return _library_cached(key, lambda: _load_all_titles())

def _load_all_titles():
    conn = db()
    rows = conn.execute("""
        SELECT *
        FROM titles
        ORDER BY favorite DESC, id DESC
    """).fetchall()
    conn.close()
    return [dict(row) for row in rows]


def get_title(title_id):

    conn = db()

    row = conn.execute(
        """
        SELECT *
        FROM titles
        WHERE id = ?
        """,
        (title_id,)
    ).fetchone()

    conn.close()

    if not row:
        return None

    return dict(row)


def hoje_br():
    return datetime.now().strftime("%d/%m/%Y")


def _int_or_none(value, default=None, minimum=0):
    try:
        if value in (None, ""):
            return default
        value = int(value)
        return value if value >= minimum else default
    except Exception:
        return default


def _norm_name(value):
    return normalizar_texto(str(value or ""))


def find_existing_title(name, source_id=""):
    conn = db()
    row = None
    if source_id:
        row = conn.execute("SELECT * FROM titles WHERE source_id=? ORDER BY id DESC LIMIT 1", (str(source_id),)).fetchone()
    if not row:
        n = _norm_name(name)
        for candidate in conn.execute("SELECT * FROM titles ORDER BY id DESC").fetchall():
            if _norm_name(candidate["name"]) == n or (candidate["title_english"] and _norm_name(candidate["title_english"]) == n):
                row = candidate
                break
    conn.close()
    return dict(row) if row else None


def _auto_datas(status, start_date, end_date):
    status = str(status or "").strip()
    start_date = str(start_date or "").strip()
    end_date = str(end_date or "").strip()
    if status == "Assistindo" and not start_date:
        start_date = hoje_br()
    if status == "Concluído" and not end_date:
        end_date = hoje_br()
        if not start_date:
            start_date = hoje_br()
    return start_date, end_date



def _season_marker_number(value):
    raw=str(value or "").strip().lower()
    if raw in {"il","ll","li"}:
        raw="ii"
    if raw.isdigit():
        return max(1,int(raw))
    roman={"i":1,"ii":2,"iii":3,"iv":4,"v":5,"vi":6,"vii":7,"viii":8,"ix":9,"x":10}
    return roman.get(raw)

def season_number_from_title(name):
    t = normalizar_texto(str(name or ""))
    patterns = (
        r"\b(?:season|temporada)\s*(\d{1,2}|[ivxl]{1,5}|il|ll|li)\b",
        r"\bs\s*(\d{1,2})\b",
        r"\b(\d+)(?:st|nd|rd|th)\s+season\b",
    )
    for pattern in patterns:
        m=re.search(pattern,t,re.I)
        if m:
            number=_season_marker_number(m.group(1))
            if number:
                return number
    return 1

def franchise_key_from_title(name):
    t = normalizar_texto(str(name or ""))
    t = re.sub(r"\b(?:season|temporada)\s*(?:\d{1,2}|[ivxl]{1,5}|il|ll|li)\b|\bs\s*\d{1,2}\b|\b\d+(?:st|nd|rd|th)\s+season\b", " ", t)
    t = re.sub(r"\s+", " ", t).strip()
    if "wistoria" in t or "tsue to tsurugi no wistoria" in t:
        return "tsue to tsurugi no wistoria"
    return t

def _json_load(value, default):
    try: return json.loads(value) if value else default
    except Exception: return default

def _season_entry_from_row(row):
    d=dict(row)
    return {"season":season_number_from_title(d.get("name") or d.get("title_english") or ""), "name":d.get("name") or "", "title_english":d.get("title_english") or "", "episodes":d.get("episodes"), "score":d.get("rating"), "status":d.get("status") or "", "year":d.get("year"), "season_name":d.get("season") or "", "cover":d.get("cover") or "", "source_id":d.get("source_id") or "", "synopsis":d.get("synopsis") or "", "synopsis_pt":d.get("synopsis_pt") or ""}

def _merge_season_entries(entries):
    merged={}
    for item in entries:
        try:n=max(1,int(item.get("season") or 1))
        except Exception:n=1
        if n not in merged: merged[n]=dict(item)
        else:
            for k,v in item.items():
                if v not in (None,"",[],{}): merged[n][k]=v
    return [merged[k] for k in sorted(merged)]


def _season_entries(row):
    raw=_json_load(row.get("seasons_json"),[]) if row else []
    if not raw and row:
        raw=[_season_entry_from_row(row)]
    return _merge_season_entries(raw)

def _season_info(row, season_number):
    try: wanted=max(1,int(season_number or 1))
    except Exception: wanted=1
    entries=_season_entries(row)
    for e in entries:
        try:
            if int(e.get("season") or 1)==wanted:
                return e
        except Exception:
            continue
    return None

def _next_known_season(row, season_number):
    entries=_season_entries(row)
    for e in entries:
        try:
            n=int(e.get("season") or 1)
        except Exception:
            continue
        if n>int(season_number or 1) and _int_or_none(e.get("episodes"),None):
            return e
    return None

def _normalize_progress_position(row, season_number, episode):
    season=max(1,int(season_number or 1)); ep=max(0,int(episode or 0)); status=row.get("status") or "Quero assistir"
    # When a season is complete, move automatically to the next season that has a known episode count.
    for _ in range(10):
        info=_season_info(row, season)
        season_eps=_int_or_none((info or {}).get("episodes"), None)
        if not season_eps or ep < season_eps:
            break
        next_info=_season_info(row, season+1)
        next_eps=_int_or_none((next_info or {}).get("episodes"), None)
        if next_info and next_eps:
            season += 1
            ep = 0
            status = "Assistindo"
            continue
        if next_info and not next_eps:
            ep = season_eps
            status = "Aguardando"
        else:
            ep = season_eps
            status = "Concluído"
        break
    return season, ep, status

def _sanitize_seasons_from_payload(row, payload):
    current=_season_entries(row)
    if payload in (None, ""):
        return current
    try:
        incoming=json.loads(payload) if isinstance(payload,str) else payload
    except Exception:
        incoming=current
    if not isinstance(incoming,list):
        return current
    by={int(e.get("season") or 1):dict(e) for e in current if isinstance(e,dict)}
    for item in incoming:
        if not isinstance(item,dict): continue
        try:n=max(1,int(item.get("season") or 1))
        except Exception:continue
        base=dict(by.get(n,{}))
        base.update({k:v for k,v in item.items() if v not in (None,)})
        base["season"]=n
        base["episodes"]=_int_or_none(base.get("episodes"), None)
        try: base["score"]=float(base.get("score")) if base.get("score") not in (None,"") else None
        except Exception: base["score"]=None
        by[n]=base
    return [by[k] for k in sorted(by)]

def _franchise_payload(row=None, new_data=None):
    entries=[]
    if row:
        existing=_json_load(row.get("seasons_json"),[])
        entries.extend(existing or [_season_entry_from_row(row)])
    if new_data is not None:
        rating=new_data.get("rating")
        try: rating=float(rating) if rating not in (None,"") else None
        except Exception: rating=None
        entries.append({"season":season_number_from_title(new_data.get("name","")), "name":str(new_data.get("name", "")), "title_english":str(new_data.get("title_english","") or ""), "episodes":_int_or_none(new_data.get("episodes"),None), "score":rating, "status":str(new_data.get("status","")), "year":_int_or_none(new_data.get("year"),None), "season_name":str(new_data.get("season","") or ""), "cover":str(new_data.get("cover","") or ""), "source_id":str(new_data.get("source_id","") or ""), "synopsis":str(new_data.get("synopsis","") or ""), "synopsis_pt":str(new_data.get("synopsis_pt","") or "")})
    entries=_merge_season_entries(entries)
    covers=[e.get("cover") for e in entries if e.get("cover")]
    return entries,covers

def repair_all_progress_positions():
    """Converte progresso antigo baseado no total da série para temporada/episódio."""
    conn = db()
    rows = [dict(r) for r in conn.execute("SELECT * FROM titles").fetchall()]
    for row in rows:
        seasons = _season_entries(row)
        if not seasons:
            continue
        current_season = max(1, int(row.get("current_season") or 1))
        current_episode = max(0, int(row.get("current_episode") or 0))
        # Se o valor antigo ultrapassar o total da temporada atual, trate como progresso global.
        current_info = _season_info(row, current_season)
        current_eps = _int_or_none((current_info or {}).get("episodes"), None)
        if current_eps and current_episode > current_eps:
            remaining = current_episode
            chosen = current_season
            for e in seasons:
                n = int(e.get("season") or 1)
                eps = _int_or_none(e.get("episodes"), None)
                if not eps:
                    continue
                if n < current_season:
                    continue
                if remaining > eps:
                    remaining -= eps
                    chosen = n + 1
                else:
                    chosen = n
                    break
            if chosen > current_season:
                current_season = chosen
                current_episode = max(0, remaining if chosen == current_season else 0)
        tmp = dict(row); tmp["seasons_json"] = json.dumps(seasons, ensure_ascii=False)
        current_season, current_episode, status = _normalize_progress_position(tmp, current_season, current_episode)
        info = _season_info(tmp, current_season)
        season_eps = _int_or_none((info or {}).get("episodes"), None)
        if season_eps is not None:
            conn.execute("UPDATE titles SET current_season=?, current_episode=?, episodes=? WHERE id=?", (current_season, min(current_episode, season_eps), season_eps, row["id"]))
        else:
            conn.execute("UPDATE titles SET current_season=?, current_episode=? WHERE id=?", (current_season, current_episode, row["id"]))
        if status in ("Assistindo", "Aguardando", "Concluído"):
            conn.execute("UPDATE titles SET status=? WHERE id=?", (status, row["id"]))
    conn.commit(); conn.close()

def migrate_franchise_groups():
    conn=db(); rows=[dict(r) for r in conn.execute("SELECT * FROM titles ORDER BY id ASC").fetchall()]; groups={}
    for row in rows: groups.setdefault(row.get("franchise_key") or franchise_key_from_title(row.get("name","")) or f"title:{row['id']}",[]).append(row)
    for key,items in groups.items():
        all_entries=[]
        for item in items: all_entries.extend(_json_load(item.get("seasons_json"),[]) or [_season_entry_from_row(item)])
        entries=_merge_season_entries(all_entries); covers=[e.get("cover") for e in entries if e.get("cover")]
        base=next((i for i in items if season_number_from_title(i.get("name",""))==1 and "season" not in normalizar_texto(i.get("name",""))),items[0])
        total_eps=sum(int(e.get("episodes") or 0) for e in entries) or (base.get("episodes") or None)
        first_eps=next((int(e.get("episodes")) for e in entries if int(e.get("season") or 1)==1 and e.get("episodes") is not None), base.get("episodes"))
        conn.execute("""UPDATE titles SET name=?, title_english=?, cover=?, franchise_key=?, season_covers=?, seasons_json=?, total_seasons=?, episodes=?, total_episodes=?, rating=?, status=?, source_id=?, synopsis=?, synopsis_pt=? WHERE id=?""", (base.get("name") or items[0].get("name"), base.get("title_english") or "", covers[0] if covers else base.get("cover") or "", key, json.dumps(covers,ensure_ascii=False), json.dumps(entries,ensure_ascii=False), len(entries), first_eps, total_eps, base.get("rating"), base.get("status"), base.get("source_id") or "", base.get("synopsis") or "", base.get("synopsis_pt") or "", items[0]["id"]))
        for item in items[1:]: conn.execute("DELETE FROM titles WHERE id=?",(item["id"],))
    conn.commit(); conn.close()

def find_franchise_title(name):
    key=franchise_key_from_title(name); conn=db(); row=conn.execute("SELECT * FROM titles WHERE franchise_key=? ORDER BY id ASC LIMIT 1",(key,)).fetchone(); conn.close(); return dict(row) if row else None

def group_existing_title_data(title_id,new_data):
    row=get_title(title_id)
    if not row:return None
    entries,covers=_franchise_payload(row=row,new_data=new_data)
    local_old=_safe_local_photo_paths(row.get("local_cover_photos")) if "_safe_local_photo_paths" in globals() else []
    local_new=_safe_local_photo_paths(new_data.get("local_cover_photos")) if "_safe_local_photo_paths" in globals() else []
    local_all=local_old+local_new
    local_collage=build_cover_collage(local_all) if local_all else ""
    base=next((e for e in entries if int(e.get("season") or 1)==1),entries[0])
    total_eps=sum(int(e.get("episodes") or 0) for e in entries) or row.get("episodes") or None
    first_eps=next((int(e.get("episodes")) for e in entries if int(e.get("season") or 1)==1 and e.get("episodes") is not None), _int_or_none(base.get("episodes"), row.get("episodes")))
    conn=db(); conn.execute("""UPDATE titles SET name=?, title_english=?, cover=?, franchise_key=?, season_covers=?, seasons_json=?, total_seasons=?, episodes=?, total_episodes=?, synopsis=?, synopsis_pt=?, local_cover_photos=?, cover_collage=? WHERE id=?""", (base.get("name") or row["name"], base.get("title_english") or row.get("title_english") or "", local_collage or (covers[0] if covers else row.get("cover") or ""), franchise_key_from_title(base.get("name") or row["name"]), json.dumps(covers,ensure_ascii=False), json.dumps(entries,ensure_ascii=False), len(entries), first_eps, total_eps, base.get("synopsis") or row.get("synopsis") or "", base.get("synopsis_pt") or row.get("synopsis_pt") or "", json.dumps(local_all,ensure_ascii=False), local_collage, title_id)); conn.commit(); conn.close(); return get_title(title_id)


def _safe_local_photo_paths(value):
    if value in (None, '', []): return []
    try: raw=json.loads(value) if isinstance(value,str) else value
    except Exception: raw=[]
    if not isinstance(raw,list): raw=[raw]
    out=[]; seen=set()
    for item in raw:
        if isinstance(item,str): path=item; season=None
        elif isinstance(item,dict): path=str(item.get('path') or '').strip(); season=item.get('season')
        else: continue
        if not path.startswith('/media/'): continue
        name=path[len('/media/'):]
        if not name or '/' in name or '\\' in name: continue
        try: season=int(season) if season not in (None,'') else None
        except Exception: season=None
        k=(name,season)
        if k not in seen:
            seen.add(k); out.append({'path':'/media/'+name,'season':season})
    return out

def _media_path(public_path):
    if not str(public_path or '').startswith('/media/'): return None
    name=str(public_path)[7:]
    if not name or '/' in name or '\\' in name: return None
    p=Path(os.fspath(MEDIA))/name
    return p if p.exists() and p.is_file() else None

def build_cover_collage(items):
    items=_safe_local_photo_paths(items)
    loaded=[]
    for item in items[:8]:
        p=_media_path(item['path'])
        if not p: continue
        try:
            im=Image.open(p).convert('RGB')
            loaded.append((item,im.copy()))
        except Exception: pass
    if not loaded: return ''
    maxw=900; gap=6; thumbs=[]; total=0; width=0
    for item,im in loaded:
        im.thumbnail((maxw,maxw),Image.Resampling.LANCZOS)
        width=max(width,im.width); total+=im.height
        thumbs.append((item,im))
    total+=gap*max(0,len(thumbs)-1)
    canvas=Image.new('RGB',(width,total),(7,10,17)); y=0
    for _,im in thumbs:
        canvas.paste(im,((width-im.width)//2,y)); y+=im.height+gap
    name='cover_stack_'+uuid.uuid4().hex+'.jpg'; out=Path(os.fspath(MEDIA))/name
    canvas.save(out,'JPEG',quality=90,optimize=True)
    return '/media/'+name

def attach_local_cover_photos(title_id, items):
    row=get_title(title_id)
    if not row: return None
    merged=_safe_local_photo_paths(row.get('local_cover_photos'))+_safe_local_photo_paths(items)
    clean=[]; seen=set()
    for x in merged:
        k=(x['path'],x.get('season'))
        if k not in seen: seen.add(k); clean.append(x)
    collage=build_cover_collage(clean)
    conn=db(); conn.execute('UPDATE titles SET local_cover_photos=?, cover_collage=?, cover=? WHERE id=?',(json.dumps(clean,ensure_ascii=False),collage,collage or row.get('cover',''),title_id)); conn.commit(); conn.close()
    return get_title(title_id)

def _parse_import_series_title(title):
    """Retorna (titulo_base, temporada_detectada)."""
    raw=str(title or '').strip()
    if not raw:
        return '', None
    season_patterns=[
        r'\s*(?:[:\-]\s*)?(?:temporada|season|s)\s*(\d+)\s*(?:[:\-]?\s*)?(?:episode|episódio|ep\.?|e)\s*\d+\b.*$',
        r'\s*[:\-]\s*(?:temporada|season)\s*(\d+)\b.*$',
        r'\s*[:\-]\s*(?:t|s)\s*(\d+)\s*(?:[:\-].*)?$',
    ]
    for pat in season_patterns:
        m=re.search(pat, raw, flags=re.I)
        if m:
            try:n=max(1,int(m.group(1)))
            except Exception:n=1
            base=raw[:m.start()].strip(' :-')
            if base:
                return base, n
    ep_patterns=[
        r'\s*(?:[:\-]\s*)?(?:episode|episódio|ep\.?)[\s\-:]*\d+.*$',
        r'\s*(?:[:\-]\s*)?s\d+\s*e\d+.*$',
    ]
    for pat in ep_patterns:
        cleaned=re.sub(pat,'',raw,flags=re.I).strip(' :-')
        if cleaned and cleaned.lower()!=raw.lower():
            return cleaned, None
    return raw, None

def _canonical_import_title(title):
    return _parse_import_series_title(title)[0]

def _infer_import_category(title, rows):
    if any(r.get('season') or r.get('episode') for r in rows):
        return 'Série'
    if any(re.search(r'\b(?:episode|episódio|ep\.?|s\d+e\d+|temporada|season)\b', str(r.get('title','')), re.I) for r in rows):
        return 'Série'
    return 'Filme/Série'

def _find_import_title_id(conn, title):
    target=normalizar_texto(title); best=None; best_score=0
    rows=conn.execute('SELECT id,name,title_english,title_japanese FROM titles').fetchall()
    for r in rows:
        for nm in (r['name'] or '', r['title_english'] or '', r['title_japanese'] or ''):
            rn=normalizar_texto(nm)
            if not rn: continue
            score=100.0 if rn==target else (92.0 if rn in target or target in rn else float(_fuzz_ratio(rn,target)))
            if score>best_score:
                best_score=score; best=r['id']
    return best if best_score>=82 else None

def search_user_recognition_catalog(query, limit=8):
    """Busca títulos da biblioteca e nomes originais do histórico Netflix/Tomato da conta atual."""
    query=str(query or "").strip()
    if not query:
        return []
    conn=None
    try:
        conn=db()
        rows=conn.execute("""
            SELECT t.*,
              (SELECT GROUP_CONCAT(source_title, char(31))
                 FROM (SELECT DISTINCT source_title FROM imported_history ih
                       WHERE ih.title_id=t.id AND source_title!='')) AS recognition_aliases,
              (SELECT GROUP_CONCAT(DISTINCT lower(source))
                 FROM imported_history ih WHERE ih.title_id=t.id) AS recognition_sources
            FROM titles t
            ORDER BY COALESCE(NULLIF(t.last_watched_at,''), t.created_at) DESC
        """).fetchall()
    except Exception as error:
        print("Catálogo pessoal de reconhecimento indisponível:",error)
        return []
    finally:
        if conn is not None:
            try: conn.close()
            except Exception: pass

    found=[]
    for raw in rows:
        row=dict(raw)
        aliases=[]
        for value in (row.get("name"),row.get("title_english"),row.get("title_japanese")):
            value=str(value or "").strip()
            if value and value not in aliases:
                aliases.append(value)
        for value in str(row.get("recognition_aliases") or "").split(chr(31)):
            value=value.strip()
            if value and value not in aliases:
                aliases.append(value)
        best=0.0
        for alias in aliases:
            score=_title_match_score(query,{"title":alias})
            if score>best: best=score
        if best < 82:
            continue

        sources={x.strip().lower() for x in str(row.get("recognition_sources") or "").split(",") if x.strip()}
        source_labels=[]
        if "netflix" in sources: source_labels.append("Netflix")
        if "tomato" in sources: source_labels.append("Tomato")
        if "crunchyroll" in sources: source_labels.append("Crunchyroll")
        source_label=("Histórico "+ " + ".join(source_labels)) if source_labels else "Biblioteca pessoal"
        genres=row.get("genres") or []
        if isinstance(genres,str):
            try:
                parsed=json.loads(genres)
                genres=parsed if isinstance(parsed,list) else [x.strip() for x in genres.split(",") if x.strip()]
            except Exception:
                genres=[x.strip() for x in genres.split(",") if x.strip()]
        seasons=row.get("seasons_json") or "[]"
        try:
            seasons=json.loads(seasons) if isinstance(seasons,str) else seasons
        except Exception:
            seasons=[]
        found.append({
            "id":"cime-library:"+str(row.get("id")),
            "library_title_id":row.get("id"),
            "title":row.get("name") or aliases[0],
            "name":row.get("name") or aliases[0],
            "title_english":row.get("title_english") or "",
            "title_japanese":row.get("title_japanese") or "",
            "episodes":row.get("episodes") or row.get("total_episodes"),
            "status":row.get("status") or "",
            "score":row.get("rating"),
            "year":row.get("year"),
            "type":row.get("category") or "Anime",
            "category":row.get("category") or "Anime",
            "cover":row.get("cover") or "",
            "synopsis":row.get("synopsis") or "",
            "synopsis_pt":row.get("synopsis_pt") or row.get("synopsis") or "",
            "genres":genres if isinstance(genres,list) else [],
            "season":row.get("season") or "",
            "season_number":row.get("current_season") or 1,
            "seasons":seasons if isinstance(seasons,list) else [],
            "source":source_label,
            "_match_score":round(float(best),2)
        })
    found.sort(key=lambda item:(item.get("_match_score",0),bool(item.get("cover"))),reverse=True)
    return found[:max(1,min(12,int(limit or 8)))]


def consolidate_imported_seasons():
    """Junta títulos importados que tenham marcador explícito de temporada."""
    conn=db()
    rows=[dict(r) for r in conn.execute("SELECT DISTINCT t.* FROM titles t JOIN imported_history h ON h.title_id=t.id WHERE lower(h.source)=?",('netflix',)).fetchall()]
    groups={}
    for row in rows:
        base,sn=_parse_import_series_title(row.get('name') or '')
        if sn is not None:
            groups.setdefault(normalizar_texto(base),[]).append((row,sn))
    merged_groups=0; removed=0
    for _,items in groups.items():
        if len(items)<2: continue
        target=min(items,key=lambda x:str(x[0].get('created_at') or ''))[0]
        target_id=int(target['id'])
        for row,sn in items:
            rid=int(row['id'])
            if rid==target_id: continue
            parsed_base,_=_parse_import_series_title(row.get('name') or '')
            existing=_season_entries(target)
            # Prefer the per-season rating/cover from the source row when available.
            entry=_season_entry_from_row(row); entry['season']=int(sn or 1); entry['name']=parsed_base
            by={int(e.get('season') or 1):dict(e) for e in existing}
            current=by.get(int(sn or 1),{})
            for k,v in entry.items():
                if v not in (None,'',[],{}):
                    if k=='score' and current.get('score') not in (None,''): continue
                    current[k]=v
            by[int(sn or 1)]=current
            seasons=[by[k] for k in sorted(by)]
            covers=[e.get('cover') for e in seasons if e.get('cover')]
            history_sources=_json_load(target.get('history_sources'),[]) if target else []
            if not isinstance(history_sources,list): history_sources=[]
            if 'netflix' not in history_sources: history_sources.append('netflix')
            conn.execute("UPDATE titles SET name=?,franchise_key=?,season_covers=?,seasons_json=?,total_seasons=?,cover=?,history_sources=? WHERE id=?",
                         (parsed_base,franchise_key_from_title(parsed_base),json.dumps(covers,ensure_ascii=False),json.dumps(seasons,ensure_ascii=False),len(seasons),target.get('cover') or (covers[0] if covers else ''),json.dumps(history_sources,ensure_ascii=False),target_id))
            conn.execute('UPDATE imported_history SET title_id=? WHERE title_id=?',(target_id,rid))
            conn.execute('UPDATE watch_history SET title_id=? WHERE title_id=?',(target_id,rid))
            conn.execute('DELETE FROM titles WHERE id=?',(rid,))
            removed+=1
            target=dict(conn.execute('SELECT * FROM titles WHERE id=?',(target_id,)).fetchone())
        # Final normalization for the target.
        target=dict(conn.execute('SELECT * FROM titles WHERE id=?',(target_id,)).fetchone())
        base,_=_parse_import_series_title(target.get('name') or '')
        seasons=_season_entries(target)
        covers=[e.get('cover') for e in seasons if e.get('cover')]
        conn.execute("UPDATE titles SET name=?,franchise_key=?,season_covers=?,seasons_json=?,total_seasons=?,cover=? WHERE id=?",
                     (base,franchise_key_from_title(base),json.dumps(covers,ensure_ascii=False),json.dumps(seasons,ensure_ascii=False),len(seasons),target.get('cover') or (covers[0] if covers else ''),target_id))
        merged_groups+=1
    rows=[dict(r) for r in conn.execute("SELECT * FROM titles ORDER BY id ASC").fetchall()]
    dup_groups={}
    for r in rows:
        key=(_norm_name(r.get('name')), str(r.get('category') or '').lower())
        if key[0] and r.get('history_sources') not in (None,'','[]'):
            dup_groups.setdefault(key,[]).append(r)
    for items in dup_groups.values():
        if len(items)<2: continue
        keep=items[0]
        for dup in items[1:]:
            if int(dup['id'])==int(keep['id']): continue
            conn.execute('UPDATE imported_history SET title_id=? WHERE title_id=?',(keep['id'],dup['id']))
            conn.execute('UPDATE watch_history SET title_id=? WHERE title_id=?',(keep['id'],dup['id']))
            if not keep.get('cover') and dup.get('cover'):
                conn.execute('UPDATE titles SET cover=? WHERE id=?',(dup.get('cover'),keep['id']))
            conn.execute('DELETE FROM titles WHERE id=?',(dup['id'],))
            removed+=1
    conn.commit(); conn.close()
    return {'groups_merged':merged_groups,'titles_removed':removed}

def import_external_history(source, entries):
    if source not in ('netflix','tomato'):
        raise ValueError('Fonte não suportada.')
    clean=[]
    for e in list(entries or [])[:10000]:
        title=str(e.get('title') or e.get('name') or '').strip()
        if not title: continue
        clean.append({'title':title,'watched_at':str(e.get('watched_at') or e.get('date') or '').strip(),'profile':str(e.get('profile') or '').strip(),'season':_int_or_none(e.get('season'),None),'episode':_int_or_none(e.get('episode'),None)})
    if not clean: return {'source':source,'imported':0,'created':0,'linked':0,'skipped':0,'errors':0}
    grouped={}
    for e in clean:
        base,detected=_parse_import_series_title(e['title'])
        e['canonical_title']=base
        if e.get('season') is None and detected is not None: e['season']=detected
        grouped.setdefault(normalizar_texto(base),[]).append(e)
    created=linked=skipped=imported=errors=0
    metadata_cache={}
    for _,group in grouped.items():
        representative=group[0]['canonical_title']
        c=db()
        # Only aggregate rows that have not already been imported. Otherwise re-importing
        # a file with one new row can inflate watched_count/current_episode using old rows.
        new_group=[]
        for e0 in group:
            seen_row=c.execute('SELECT 1 FROM imported_history WHERE source=? AND source_title=? AND watched_at=? AND profile=?',(source,e0['title'],e0['watched_at'],e0['profile'])).fetchone()
            if not seen_row:
                new_group.append(e0)
        tid=_find_import_title_id(c,representative)
        row=dict(c.execute('SELECT * FROM titles WHERE id=?',(tid,)).fetchone()) if tid else None
        c.close()
        if not new_group:
            continue
        group=new_group
        if tid:
            linked+=1

        category=_infer_import_category(representative,group)
        # Keep history import independent from external metadata providers.
        # Network lookups for every title can exceed serverless execution limits and
        # cause the browser request to abort. Import first; users can enrich covers
        # and metadata afterward with the library's dedicated update tools.
        meta=metadata_cache.get(normalizar_texto(representative), {})

        if not tid:
            try:
                latest=max((g.get('watched_at') for g in group if g.get('watched_at')),default='')
                total_ep=_int_or_none(meta.get('episodes'),None) if isinstance(meta,dict) else None
                season_num=_int_or_none(meta.get('season_number'),None) if isinstance(meta,dict) else None
                first_watch=min((g.get('watched_at') for g in group if g.get('watched_at')),default='')
                row=add_title({'name':representative,'category':category,'status':'Assistindo','notes':f'Importado do histórico de {source.capitalize()}.','start_date':first_watch,'end_date':'','current_episode':0,'current_season':season_num or 1,'episodes':total_ep,'total_seasons':1,'favorite':0,'last_watched_at':latest,'cover':(meta.get('cover') if isinstance(meta,dict) else '') or ''})
                tid=int(row['id']); created+=1
            except Exception:
                errors+=1; continue

        c=db(); row=dict(c.execute('SELECT * FROM titles WHERE id=?',(tid,)).fetchone())
        existing=_season_entries(row)
        by={int(e.get('season') or 1):dict(e) for e in existing}
        explicit_episodes=[]
        for sn in sorted({int(e.get('season')) for e in group if e.get('season')}):
            chunk=[e for e in group if int(e.get('season') or 1)==sn]
            ent=by.get(sn,{'season':sn,'name':representative,'title_english':'','episodes':None,'score':None,'status':'Assistindo','year':None,'season_name':'','cover':row.get('cover') or '','source_id':'','synopsis':'','synopsis_pt':''})
            ent['season']=sn; ent['name']=representative; ent['watched_count']=len(chunk); ent['last_watched_at']=max((x.get('watched_at') for x in chunk if x.get('watched_at')),default=ent.get('last_watched_at',''))
            if meta and sn == int(meta.get('season_number') or sn):
                if ent.get('episodes') in (None,'') and meta.get('episodes') is not None: ent['episodes']=meta.get('episodes')
                if not ent.get('cover') and meta.get('cover'): ent['cover']=meta.get('cover')
            for x in chunk:
                if x.get('episode'): explicit_episodes.append((sn,int(x['episode'])))
            by[sn]=ent
        if not by:
            # For a plain film/history row, create one synthetic season only when useful to the UI.
            n=int(meta.get('season_number') or 1) if isinstance(meta,dict) else 1
            by[n]={'season':n,'name':representative,'title_english':(meta.get('title_english') if isinstance(meta,dict) else '') or '','episodes':(_int_or_none(meta.get('episodes'),None) if isinstance(meta,dict) else None),'score':None,'status':'Assistindo','year':(_int_or_none(meta.get('year'),None) if isinstance(meta,dict) else None),'season_name':(meta.get('season') if isinstance(meta,dict) else '') or '','cover':(meta.get('cover') if isinstance(meta,dict) else '') or row.get('cover') or '','source_id':str(meta.get('id') or '') if isinstance(meta,dict) else '','synopsis':'','synopsis_pt':''}
        seasons=[by[k] for k in sorted(by)]

        # Infer progress from imported episode rows when the source provides them.
        for season_item in seasons:
            sn=int(season_item.get('season') or 1)
            eps_total=_int_or_none(season_item.get('episodes'),None)
            explicit=[ep for ss,ep in explicit_episodes if ss==sn]
            if explicit:
                season_item['watched_count']=max(int(season_item.get('watched_count') or 0),len(set(explicit)))
                season_item['current_episode']=max(explicit)
                season_item['status']='Concluído' if eps_total and max(explicit)>=eps_total else 'Assistindo'
            else:
                # Netflix/Tomato often provide one row per viewed episode but no explicit number.
                # Count the rows for shows as watched episodes; never mark a movie complete from
                # a single history row because a viewing session may have been partial.
                wc=int(season_item.get('watched_count') or 0)
                if str(category).lower() in ('anime','série','serie','desenho'):
                    season_item['current_episode']=min(wc,eps_total) if eps_total else wc
                    season_item['status']='Concluído' if eps_total and wc>=eps_total else ('Assistindo' if wc>0 else 'Quero assistir')
                else:
                    season_item['current_episode']=0
                    season_item['status']='Assistindo' if wc>0 else 'Quero assistir'

        # Overall series status is based on known season completion, while movies with a single
        # history row remain “Assistindo” unless the source supplies explicit completion data.
        known=[e for e in seasons if _int_or_none(e.get('episodes'),None)]
        all_known_complete=bool(known) and all(int(e.get('current_episode') or 0)>=int(e.get('episodes') or 0) for e in known)
        # Qualquer registro do histórico representa consumo iniciado. Só marcamos
        # como concluído quando o total conhecido foi efetivamente atingido.
        overall_status='Concluído' if all_known_complete else ('Assistindo' if group else 'Quero assistir')

        covers=[e.get('cover') for e in seasons if e.get('cover')]
        history_sources=_json_load(row.get('history_sources'),[]) if row else []
        if not isinstance(history_sources,list): history_sources=[]
        if source not in history_sources: history_sources.append(source)
        latest=max((e.get('watched_at') for e in group if e.get('watched_at')),default=row.get('last_watched_at') or '')
        first_watch=min((e.get('watched_at') for e in group if e.get('watched_at')),default=row.get('start_date') or '')
        total_episodes=sum(int(e.get('episodes') or 0) for e in seasons) or _int_or_none(row.get('total_episodes'),None)
        current_season=max((int(e.get('season') or 1) for e in seasons if int(e.get('current_episode') or 0)>0),default=int(row.get('current_season') or 1))
        current_ep=max((int(e.get('current_episode') or 0) for e in seasons if int(e.get('season') or 1)==current_season),default=0)
        end_date=latest if overall_status=='Concluído' else row.get('end_date') or ''
        updates=(representative,row.get('category') or category,franchise_key_from_title(representative),json.dumps(covers,ensure_ascii=False),json.dumps(seasons,ensure_ascii=False),len(seasons),row.get('cover') or (covers[0] if covers else ''),json.dumps(history_sources,ensure_ascii=False),latest,first_watch,end_date,total_episodes,current_season,current_ep,overall_status,tid)
        c.execute('UPDATE titles SET name=?,category=?,franchise_key=?,season_covers=?,seasons_json=?,total_seasons=?,cover=?,history_sources=?,last_watched_at=?,start_date=COALESCE(NULLIF(start_date,""),?),end_date=?,total_episodes=?,current_season=?,current_episode=?,status=? WHERE id=?',updates)
        for e in group:
            when=e['watched_at']; profile=e['profile']
            exists=c.execute('SELECT 1 FROM imported_history WHERE source=? AND source_title=? AND watched_at=? AND profile=?',(source,e['title'],when,profile)).fetchone()
            if exists:
                skipped+=1; continue
            now=datetime.now().isoformat(timespec='seconds')
            c.execute('INSERT INTO imported_history(source,source_title,watched_at,profile,season,episode,title_id,created_at) VALUES(?,?,?,?,?,?,?,?)',(source,e['title'],when,profile,e.get('season'),e.get('episode'),tid,now)); imported+=1
            if when: c.execute('UPDATE titles SET last_watched_at=? WHERE id=?',(when,tid))
            ep=e.get('episode')
            if ep and int(ep)>0:
                season=int(e.get('season') or 1); c.execute('INSERT OR IGNORE INTO watch_history(title_id,season,episode,watched_at) VALUES(?,?,?,?)',(tid,season,int(ep),when or now))
        c.commit(); c.close()
    try: consolidation=consolidate_imported_seasons()
    except Exception: consolidation={'groups_merged':0,'titles_removed':0}
    return {'source':source,'imported':imported,'created':created,'linked':linked,'skipped':skipped,'errors':errors,'unique_titles':len(grouped),**consolidation}

def imported_history_rows(limit=25, offset=0):
    limit=max(1,min(100,int(limit or 25)))
    offset=max(0,int(offset or 0))
    conn=db()
    total=int(conn.execute('SELECT COUNT(*) FROM imported_history').fetchone()[0] or 0)
    counts={str(r['source'] or '').lower():int(r['n'] or 0) for r in conn.execute('SELECT lower(source) AS source, COUNT(*) AS n FROM imported_history GROUP BY lower(source)').fetchall()}
    rows=[dict(r) for r in conn.execute('SELECT * FROM imported_history ORDER BY watched_at DESC, id DESC LIMIT ? OFFSET ?',(limit,offset)).fetchall()]
    conn.close()
    return {'rows':rows,'total':total,'netflix':counts.get('netflix',0),'tomato':counts.get('tomato',0),'limit':limit,'offset':offset}

def add_title(data):
    name = str(data.get("name", "")).strip()
    if not name:
        raise ValueError("Nome é obrigatório.")

    rating = data.get("rating")
    try:
        rating = float(rating) if rating not in (None, "") else None
        if rating is not None and not 0 <= rating <= 10:
            rating = None
    except Exception:
        rating = None

    episodes = _int_or_none(data.get("episodes"), None)
    current_episode = _int_or_none(data.get("current_episode"), 0)
    current_season = max(1, _int_or_none(data.get("current_season"), 1))
    total_seasons = _int_or_none(data.get("total_seasons"), 1)
    favorite = 1 if str(data.get("favorite", "0")).lower() in ("1", "true", "yes", "sim") else 0
    status = data.get("status", "Quero assistir")
    source_id = str(data.get("source_id", ""))
    existing = find_existing_title(name, source_id) or find_franchise_title(name)
    if existing:
        return group_existing_title_data(existing["id"], data)
    # Preserve the complete season editor when a title is created.
    incoming_seasons = _sanitize_seasons_from_payload({"seasons_json": "[]"}, data.get("seasons_json"))
    if not incoming_seasons:
        incoming_seasons = [{"season": season_number_from_title(name), "name": name, "title_english": data.get("title_english", ""), "episodes": episodes, "score": rating, "status": status, "year": _int_or_none(data.get("year"), None), "season_name": data.get("season", ""), "cover": data.get("cover", ""), "source_id": source_id, "synopsis": data.get("synopsis", ""), "synopsis_pt": data.get("synopsis_pt", "")} ]
    incoming_seasons = _merge_season_entries(incoming_seasons)
    total_seasons = max(int(total_seasons or 1), len(incoming_seasons))
    total_episodes = sum(int(e.get("episodes") or 0) for e in incoming_seasons) or episodes
    season_covers = [e.get("cover") for e in incoming_seasons if e.get("cover")]
    start_date, end_date = _auto_datas(status, data.get("start_date", ""), data.get("end_date", ""))
    if episodes is not None:
        current_episode = min(current_episode, episodes)
    if status == "Concluído" and episodes:
        current_episode = episodes

    conn = db()
    cur = conn.execute("""
        INSERT INTO titles(
            name, category, status, rating, start_date, end_date, cover,
            notes, episodes, current_episode, current_season, total_seasons,
            favorite, last_watched_at, watch_rate, completed_at, title_english, title_japanese, title_romaji, banner, external_ids, release_status, release_date, synopsis, synopsis_pt,
            year, season, duration, genres, source_id, franchise_key, season_covers, seasons_json, total_episodes, local_cover_photos, cover_collage, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (
        name,
        data.get("category", "Anime"),
        status,
        rating,
        start_date,
        end_date,
        (build_cover_collage(_safe_local_photo_paths(data.get("local_cover_photos"))) or data.get("cover", "")),
        data.get("notes", ""),
        episodes,
        current_episode,
        current_season,
        total_seasons,
        favorite,
        datetime.now().isoformat(timespec="seconds") if current_episode else "",
        float(data.get("watch_rate") or 2),
        end_date if status == "Concluído" else "",
        data.get("title_english", ""),
        data.get("title_japanese", ""),
        data.get("title_romaji", ""),
        data.get("banner", ""),
        json.dumps(data.get("external_ids") if isinstance(data.get("external_ids"), dict) else {}, ensure_ascii=False),
        data.get("release_status", ""),
        data.get("release_date", ""),
        data.get("synopsis", ""),
        data.get("synopsis_pt", ""),
        _int_or_none(data.get("year"), None),
        data.get("season", ""),
        data.get("duration", ""),
        ", ".join(map(str, data.get("genres", []))) if isinstance(data.get("genres"), (list, tuple)) else str(data.get("genres", "")),
        str(data.get("source_id", "")),
        franchise_key_from_title(name),
        json.dumps(season_covers, ensure_ascii=False),
        json.dumps(incoming_seasons, ensure_ascii=False),
        total_episodes,
        json.dumps(_safe_local_photo_paths(data.get("local_cover_photos")), ensure_ascii=False),
        build_cover_collage(_safe_local_photo_paths(data.get("local_cover_photos"))),
        datetime.now().isoformat(timespec="seconds")
    ))
    conn.commit()
    row = conn.execute("SELECT * FROM titles WHERE id = ?", (cur.lastrowid,)).fetchone()
    conn.close()
    return dict(row)


def record_watch_history(title_id, season, episode):
    episode=int(episode or 0)
    if episode <= 0:
        return
    conn=db()
    conn.execute("INSERT OR IGNORE INTO watch_history(title_id, season, episode, watched_at) VALUES(?,?,?,?)", (int(title_id), int(season or 1), episode, datetime.now().isoformat(timespec="seconds")))
    conn.commit(); conn.close()

def record_watch_progress(title_id, season, old_episode, new_episode):
    old_episode=max(0,int(old_episode or 0)); new_episode=max(0,int(new_episode or 0))
    if new_episode <= old_episode:
        return
    conn=db(); now=datetime.now().isoformat(timespec="seconds")
    for ep in range(old_episode+1, new_episode+1):
        conn.execute("INSERT OR IGNORE INTO watch_history(title_id, season, episode, watched_at) VALUES(?,?,?,?)", (int(title_id), int(season or 1), ep, now))
    conn.commit(); conn.close()


def title_history(title_id):
    conn=db()
    rows=conn.execute("SELECT season,episode,watched_at FROM watch_history WHERE title_id=? ORDER BY watched_at DESC LIMIT 1000", (int(title_id),)).fetchall()
    conn.close()
    return [dict(r) for r in rows]


def _sync_season_statuses(entries, current_season, overall_status, current_episode=0):
    """Mantém os status das temporadas coerentes com a posição atual."""
    cur=max(1,int(current_season or 1)); ep=max(0,int(current_episode or 0)); out=[]
    for item in entries:
        e=dict(item)
        try:n=max(1,int(e.get("season") or 1))
        except Exception:n=1
        eps=_int_or_none(e.get("episodes"),None)
        if n < cur and eps:
            e["status"]="Concluído"
        elif n == cur:
            if overall_status == "Aguardando":
                e["status"]="Aguardando"
            elif overall_status == "Concluído" and eps and ep >= eps:
                e["status"]="Concluído"
            elif ep > 0 or overall_status == "Assistindo":
                e["status"]="Assistindo"
        elif n > cur and e.get("status") == "Assistindo":
            e["status"]="Quero assistir"
        out.append(e)
    return out

def update_title(title_id, data):
    atual = get_title(title_id)
    if not atual:
        return None

    old_episode = int(atual.get("current_episode") or 0)
    old_season = int(atual.get("current_season") or 1)

    name = str(data.get("name", atual["name"])).strip()
    if not name:
        raise ValueError("Nome é obrigatório.")

    rating = data.get("rating", atual.get("rating"))
    try:
        rating = float(rating) if rating not in (None, "") else None
        if rating is not None and not 0 <= rating <= 10:
            rating = None
    except Exception:
        rating = atual.get("rating")

    seasons = _sanitize_seasons_from_payload(atual, data.get("seasons_json"))
    if seasons:
        current_info = next((e for e in seasons if int(e.get("season") or 1)==int(data.get("current_season", atual.get("current_season") or 1))), None)
    else:
        current_info = None
    season1 = next((e for e in seasons if int(e.get("season") or 1)==1), None)
    episodes_default = (current_info or {}).get("episodes") or (season1 or {}).get("episodes") or atual.get("episodes")
    episodes = _int_or_none(data.get("episodes", episodes_default), episodes_default)
    current_episode = _int_or_none(data.get("current_episode", atual.get("current_episode")), atual.get("current_episode") or 0)
    current_season = max(1, _int_or_none(data.get("current_season", atual.get("current_season")), atual.get("current_season") or 1))
    total_seasons = _int_or_none(data.get("total_seasons", len(seasons) or atual.get("total_seasons")), len(seasons) or atual.get("total_seasons"))
    if seasons and data.get("seasons_json") not in (None, ""):
        total_seasons=max(total_seasons or 1, len(seasons))
    favorite = 1 if str(data.get("favorite", atual.get("favorite", 0))).lower() in ("1", "true", "yes", "sim") else 0
    try:
        watch_rate = float(data.get("watch_rate", atual.get("watch_rate", 2)) or 2)
        if watch_rate <= 0: watch_rate = 2
    except Exception:
        watch_rate = float(atual.get("watch_rate") or 2)
    status = data.get("status", atual.get("status", "Quero assistir"))
    start_date, end_date = _auto_datas(status, data.get("start_date", atual.get("start_date")), data.get("end_date", atual.get("end_date")))

    # Keep the episode count relative to the current season and automatically advance seasons.
    if seasons and ("current_episode" in data or "current_season" in data):
        progress_row = dict(atual); progress_row["seasons_json"] = json.dumps(seasons, ensure_ascii=False); current_season, current_episode, normalized_status = _normalize_progress_position(progress_row, current_season, current_episode)
        if status in ("Quero assistir", "Assistindo", "Concluído", "Aguardando"):
            status = normalized_status if current_episode or normalized_status != "Quero assistir" else status
    if episodes is not None:
        current_episode = min(current_episode, episodes)
    if status == "Concluído" and episodes and not _next_known_season(atual, current_season):
        current_episode = episodes
    seasons = _sync_season_statuses(seasons, current_season, status, current_episode)
    completed_at = atual.get("completed_at", "")
    if status == "Concluído":
        completed_at = end_date or hoje_br()
    elif status != "Concluído":
        completed_at = ""
    if current_episode > 0 and not start_date:
        start_date = hoje_br()
    last_watched = atual.get("last_watched_at", "")
    if "current_episode" in data or "current_season" in data:
        last_watched = datetime.now().isoformat(timespec="seconds")

    local_photos = _safe_local_photo_paths(data.get('local_cover_photos', atual.get('local_cover_photos', '[]')))
    local_collage = build_cover_collage(local_photos) if local_photos else atual.get('cover_collage', '')
    conn = db()
    conn.execute("""
        UPDATE titles SET
            name=?, category=?, status=?, rating=?, start_date=?, end_date=?, cover=?, notes=?,
            episodes=?, current_episode=?, current_season=?, total_seasons=?, favorite=?,
            last_watched_at=?, watch_rate=?, completed_at=?, title_english=?, title_japanese=?, title_romaji=?, banner=?, external_ids=?, release_status=?, release_date=?, synopsis=?, synopsis_pt=?, year=?, season=?,
            duration=?, genres=?, source_id=?, season_covers=?, seasons_json=?, total_episodes=?, local_cover_photos=?, cover_collage=?
        WHERE id=?
    """, (
        name,
        data.get("category", atual.get("category", "Anime")),
        status,
        rating,
        start_date,
        end_date,
        (str(data.get("cover") or "").strip() or atual.get("cover", "")),
        data.get("notes", atual.get("notes", "")),
        episodes,
        current_episode,
        current_season,
        total_seasons,
        favorite,
        last_watched,
        watch_rate,
        completed_at,
        data.get("title_english", atual.get("title_english", "")),
        data.get("title_japanese", atual.get("title_japanese", "")),
        data.get("title_romaji", atual.get("title_romaji", "")),
        data.get("banner", atual.get("banner", "")),
        json.dumps({**(_json_load(atual.get("external_ids"), {}) if isinstance(_json_load(atual.get("external_ids"), {}), dict) else {}), **(data.get("external_ids") if isinstance(data.get("external_ids"), dict) else {})}, ensure_ascii=False),
        data.get("release_status", atual.get("release_status", "")),
        data.get("release_date", atual.get("release_date", "")),
        data.get("synopsis", atual.get("synopsis", "")),
        data.get("synopsis_pt", atual.get("synopsis_pt", "")),
        _int_or_none(data.get("year", atual.get("year")), atual.get("year")),
        data.get("season", atual.get("season", "")),
        data.get("duration", atual.get("duration", "")),
        ", ".join(map(str, data.get("genres", []))) if isinstance(data.get("genres"), (list, tuple)) else str(data.get("genres", atual.get("genres", ""))),
        str(data.get("source_id", atual.get("source_id", ""))),
        json.dumps([e.get("cover") for e in seasons if e.get("cover")], ensure_ascii=False),
        json.dumps(seasons, ensure_ascii=False),
        sum(int(e.get("episodes") or 0) for e in seasons) or _int_or_none(data.get("total_episodes", atual.get("total_episodes", episodes)), atual.get("total_episodes", episodes)),
        json.dumps(local_photos, ensure_ascii=False),
        local_collage,
        title_id
    ))
    conn.commit()
    conn.close()

    new_episode = int(current_episode or 0)
    try:
        # Registra avanço normal dentro da temporada atual.
        if int(current_season or 1) == old_season and new_episode > old_episode:
            record_watch_progress(title_id, old_season, old_episode, new_episode)
        # Ao mudar de temporada, guarda o episódio final da anterior quando conhecido.
        elif int(current_season or 1) > old_season:
            old_info = _season_info(dict(atual), old_season)
            old_total = _int_or_none((old_info or {}).get("episodes"), None)
            if old_total and old_episode < old_total:
                record_watch_progress(title_id, old_season, old_episode, old_total)
            elif old_total and old_episode == old_total:
                record_watch_history(title_id, old_season, old_total)
        # Também permite registrar um episódio em qualquer temporada escolhida
        # no painel, mesmo quando ela não é a temporada atual do título.
        if int(current_season or 1) != old_season and new_episode > 0:
            record_watch_progress(title_id, int(current_season or 1), 0, new_episode)
    except Exception as e:
        print("Histórico ignorado:", e)

    return get_title(title_id)


def automatic_watch_rate():
    stamp = _library_db_stamp()
    key = ('watch_rate', stamp)
    def build():
        conn=db()
        rows=conn.execute("SELECT watched_at, season, episode FROM watch_history WHERE watched_at != '' ORDER BY watched_at DESC LIMIT 1000").fetchall()
        conn.close()
        rows=list(reversed(rows))
        from datetime import datetime as _dt
        points=[]; seen=set(); now=_dt.now()
        for r in rows:
            try: dt=_dt.fromisoformat(str(r["watched_at"]))
            except Exception: continue
            if (now-dt).total_seconds() > 30*86400: continue
            k=(dt.date().isoformat(), int(r["season"] or 1), int(r["episode"] or 0))
            if k in seen: continue
            seen.add(k); points.append(dt)
        if not points:
            return {"rate":2.0,"episodes":0,"days":0,"automatic":False}
        days=max(1,(points[-1].date()-points[0].date()).days+1)
        rate=round(max(0.5,min(20.0,len(points)/days)),1)
        return {"rate":rate,"episodes":len(points),"days":days,"automatic":len(points)>=2}
    return _library_cached(key, build)


def library_stats():
    stamp = _library_db_stamp()
    key = ('stats', stamp)
    def build():
        conn = db()
        total = conn.execute("SELECT COUNT(*) FROM titles").fetchone()[0]
        watching = conn.execute("SELECT COUNT(*) FROM titles WHERE status='Assistindo'").fetchone()[0]
        done = conn.execute("SELECT COUNT(*) FROM titles WHERE status='Concluído'").fetchone()[0]
        wanted = conn.execute("SELECT COUNT(*) FROM titles WHERE status='Quero assistir'").fetchone()[0]
        favorites = conn.execute("SELECT COUNT(*) FROM titles WHERE favorite=1").fetchone()[0]
        episodes_watched = conn.execute("SELECT COUNT(*) FROM watch_history").fetchone()[0]
        episodes_total = conn.execute("SELECT COALESCE(SUM(COALESCE(total_episodes,episodes)),0) FROM titles WHERE episodes IS NOT NULL OR total_episodes IS NOT NULL").fetchone()[0]
        ratings = [r[0] for r in conn.execute("SELECT rating FROM titles WHERE rating IS NOT NULL").fetchall()]
        rows = conn.execute("SELECT current_episode,episodes FROM titles").fetchall()
        progress_total = 0; progress_count = 0
        for r in rows:
            if r[1]:
                progress_total += min(int(r[0] or 0), int(r[1])) / int(r[1])
                progress_count += 1
        conn.close()
        completion = round((progress_total / progress_count) * 100) if progress_count else 0
        return {"total": total, "watching": watching, "done": done, "wanted": wanted,
                "favorites": favorites, "episodes_watched": int(episodes_watched or 0),
                "episodes_total": int(episodes_total or 0),
                "average_rating": round(sum(ratings)/len(ratings), 1) if ratings else None,
                "completion": completion}
    return _library_cached(key, build)


def get_cache_by_id(anime_id):
    return cache_get("id:" + str(anime_id))


def delete_title(title_id):

    atual = get_title(title_id)

    old_episode = int(atual.get("current_episode") or 0) if atual else 0
    old_season = int(atual.get("current_season") or 1) if atual else 1

    if not atual:
        return False

    conn = db()

    for table in ('watch_history','imported_history'):
        try:
            conn.execute(f"DELETE FROM {table} WHERE title_id = ?", (title_id,))
        except Exception:
            pass
    conn.execute(
        """
        DELETE FROM titles
        WHERE id = ?
        """,
        (title_id,)
    )

    conn.commit()
    conn.close()

    return True


# ============================================================
# OCR / LEITURA VISUAL 4.22
# ============================================================

PALAVRAS_IGNORADAS = {
    "comentários","comentarios","curtido","curtir","favoritado","legendado","dublado",
    "season","temporada","episódio","episodio","episódios","episodios","minutos",
    "ação","acao","aventura","fantasia","escolar","home","pesquisar","assistir",
    "assistindo","compartilhar","seguir","seguindo","perfil","likes","like","views",
    "visualizações","visualizacoes","download","baixar","próximo","proximo","anterior",
    "descrição","descricao","sinopse","continue","continuar","clique","clicar","cliquei",
    "veja","ver","confira","assista","agora","aqui","novo","nova","vídeo","video",
    "imagem","tela","selecionar","selecionado","resultado","resultados","apareceu","aparecer",
    "todos","adicionar","identificar","configura","configuração","configuracoes","estatísticas",
    "estatisticas","biblioteca","coleção","colecao","suas","historico","histórico","próximo","proximo"
}

STREAMING_UI_TERMS = {
    "crunchyroll", "novidade", "novidades", "populares", "transmissão simultânea",
    "transmissao simultanea", "categorias", "jogos", "começar a assistir",
    "comecar a assistir", "mais detalhes", "classificação média", "classificacao media",
    "áudio", "audio", "legendas", "esc"
}

UI_PHRASES = {
    "curtir", "curtido", "favoritado", "comentarios", "comentarios 0", "adicionar", "biblioteca",
    "continuar", "continuar assistindo", "cavaleiros apareceu", "clique", "pesquisar", "configuracoes",
    "estatisticas", "resultado", "resultados", "veja mais", "assista agora", "novo episodio", "novo episódio"
}

TITLE_SIGNAL_WORDS = {
    "tsue","tsurugi","wistoria","wand","sword","fire","force","enen","shouboutai",
    "jujutsu","kaisen","one","piece","solo","leveling","attack","titan","demon","slayer",
    "naruto","bleach","dragon","ball","clover","hero","academia","my","isekai","monogatari"
}

def limpar_linha(texto):
    if not texto: return ""
    texto=re.sub(r"[\r\n\t]+"," ",str(texto).strip())
    texto=re.sub(r"\s+"," ",texto)
    return texto.strip(" -|•·—–")

def normalizar_texto(texto):
    texto=str(texto or "").lower()
    texto=re.sub(r"[^a-z0-9à-ÿ]+"," ",texto)
    return re.sub(r"\s+"," ",texto).strip()

def parece_horario(texto):
    return bool(re.fullmatch(r"\d{1,2}[:.]\d{2}",str(texto).strip()))

def _strip_streaming_ui_terms(texto):
    """Remove apenas rótulos conhecidos da interface, preservando o texto do título."""
    value=str(texto or "")
    value=re.sub(r"[\s_-]+"," ",value)
    for term in sorted(STREAMING_UI_TERMS,key=len,reverse=True):
        pattern=r"(?<!\w)"+re.escape(term.lower())+r"(?!\w)"
        value=re.sub(pattern," ",value,flags=re.IGNORECASE)
    return re.sub(r"\s+"," ",value).strip(" \t\r\n-|•·—–")


def _is_ui_phrase(texto):
    n=normalizar_texto(_strip_streaming_ui_terms(texto))
    if not n: return True
    if n in UI_PHRASES: return True
    words=n.split()
    if any(w in PALAVRAS_IGNORADAS for w in words) and len(words)<=3:
        return True
    return False


APP_CONTEXT_TERMS = {
    "cime", "mundos", "biblioteca", "colecao", "coleção", "pesquisar", "descobrir",
    "adicionar", "identificar", "imagem", "estatisticas", "estatísticas", "configuracoes",
    "configurações", "assistindo", "concluidos", "concluídos", "favoritos", "generos",
    "gêneros", "historico", "histórico", "continue", "continuar", "recentes", "ritmo",
    "temporada", "episodio", "episódio", "media", "média", "nota", "biblioteca",
}

def _context_penalty(words):
    low=[normalizar_texto(w) for w in words]
    hits=sum(1 for w in low if w in APP_CONTEXT_TERMS)
    return min(65, hits*14)

def _looks_like_sentence(text):
    n=normalizar_texto(text)
    words=n.split()
    if not words: return True
    if len(words) >= 9: return True
    # Frases com verbos/pontuação tendem a ser descrição, legenda ou interface.
    sentence_words={
        "vamos","fazer","de","da","do","das","dos","você","voce","isso",
        "está","esta","não","nao","vai","ser","para","com","que","quando",
        "onde","como","agora","aqui","melhor","melhorar","aparece","apareceu",
        "clique","clicar","abrir","fechar","continuar","pesquisar","assistir",
    }
    hits=sum(1 for w in words if w in sentence_words)
    if hits>=2: return True
    context_hits=sum(1 for w in words if w in APP_CONTEXT_TERMS)
    if context_hits>=2: return True
    if any(w in {"inteligente","encontre","acompanhe","descubra","sobrecarregar","sobrecarregar","tela"} for w in words):
        return True
    if re.search(r"[,!?]", text) and hits>=1: return True
    return False

def _candidate_quality(text, conf=0, height=0, words=None, relative_top=0.5):
    cleaned=_strip_streaming_ui_terms(text)
    n=normalizar_texto(cleaned)
    ws=n.split()
    if not ws: return -999
    if parece_lixo(cleaned): return -999
    if _looks_like_sentence(cleaned): return -999
    if height < 15 and not any(w in TITLE_SIGNAL_WORDS for w in ws): return -999
    score=float(conf)*0.65
    # Blocos altos recebem prioridade maior que menus, legendas e sinopses pequenas.
    if 2<=len(ws)<=6: score += 24
    elif len(ws)==1: score += 6
    if 7<=len(ws)<=8: score -= 12
    if height>=52: score += 28
    elif height>=38: score += 22
    elif height>=28: score += 14
    elif height>=20: score += 7
    else: score -= 5
    score += max(0, 10-abs(relative_top-0.45)*15)
    score -= _context_penalty(ws)
    if any(w in TITLE_SIGNAL_WORDS for w in ws): score += 16
    if re.search(r"\b(19|20)\d{2}\b", cleaned): score -= 22
    if sum(ch in cleaned for ch in ".:;")>=2: score -= 10
    return score


def parece_lixo(texto):
    low=normalizar_texto(texto)
    if not low or parece_horario(texto) or _is_ui_phrase(texto): return True
    words=low.split(); letters=sum(c.isalpha() for c in texto); nums=sum(c.isdigit() for c in texto)
    if letters < 4 or nums > letters*2 or len(words)>12: return True
    if re.search(r"\b(19|20)\d{2}\b", low) and len(words)<=4: return True
    ruido={"apareceu","aparecer","clique","clicar","veja","confira","assista","assistir","assistindo","continuar","pesquisar","selecionar","resultado","resultados","curtir","curtido","favoritado"}
    if any(w in ruido for w in words) and len(words)<=8: return True
    if texto.count(',')+texto.count('!')+texto.count('?')>=2 and len(words)<=8: return True
    return False

def _resize_for_ocr(image,max_width=2400):
    image=image.convert("RGB"); w,h=image.size
    if w>max_width:
        r=max_width/w; image=image.resize((max(1,int(w*r)),max(1,int(h*r))),Image.Resampling.LANCZOS)
    return image

def _ocr_pass(image,psm=11):
    try:
        d=pytesseract.image_to_data(
            image,
            lang=OCR_LANGUAGE,
            config=f"--oem 3 --psm {psm} -c preserve_interword_spaces=1",
            output_type=pytesseract.Output.DICT
        )
    except Exception as e:
        print("Erro OCR:",e); return []
    out=[]
    for i,t in enumerate(d.get("text",[])):
        t=limpar_linha(t)
        if not t: continue
        try: conf=float(d["conf"][i])
        except Exception: conf=-1
        if conf<12: continue
        out.append({
            "text":t,"conf":conf,
            "left":int(d["left"][i]),"top":int(d["top"][i]),
            "width":int(d["width"][i]),"height":int(d["height"][i]),
            "line":(d["block_num"][i],d["par_num"][i],d["line_num"][i])
        })
    return out

def _group_ocr_lines(words):
    groups={}
    for w in words: groups.setdefault(w["line"],[]).append(w)
    lines=[]
    for g in groups.values():
        g.sort(key=lambda x:x["left"])
        txt=limpar_linha(" ".join(x["text"] for x in g))
        if txt:
            lines.append((txt,sum(x["conf"] for x in g)/len(g),min(x["top"] for x in g),g))
    return lines

def _otsu_threshold(gray):
    """Calcula um limiar automático para separar texto e fundo sem OpenCV."""
    histogram=gray.histogram()
    total=sum(histogram)
    if total<=0: return 150
    total_moment=sum(level*count for level,count in enumerate(histogram))
    background_weight=0
    background_moment=0
    best_variance=-1.0
    threshold=150
    for level,count in enumerate(histogram):
        background_weight+=count
        if background_weight<=0: continue
        foreground_weight=total-background_weight
        if foreground_weight<=0: break
        background_moment+=level*count
        mean_background=background_moment/background_weight
        mean_foreground=(total_moment-background_moment)/foreground_weight
        variance=background_weight*foreground_weight*((mean_background-mean_foreground)**2)
        if variance>best_variance:
            best_variance=variance
            threshold=level
    return max(70,min(220,int(threshold)))


def preparar_imagem_para_ocr(imagem_pil):
    """Gera uma vista binária auxiliar para OCR; não substitui a imagem RGB original."""
    if not isinstance(imagem_pil,Image.Image):
        raise TypeError("A preparação para OCR exige uma imagem Pillow.")
    largura,altura=imagem_pil.size
    if largura<1 or altura<1:
        raise ValueError("A imagem não possui dimensões válidas.")

    working=imagem_pil
    resized=None
    gray=None
    auto=None
    contrast=None
    sharpened=None
    binary=None
    try:
        # Amplia capturas pequenas, mas limita a maior dimensão para controlar memória.
        if largura<1280:
            fator=min(1280.0/largura,3200.0/max(largura,altura))
            if fator>1:
                nova_largura=max(1,int(round(largura*fator)))
                nova_altura=max(1,int(round(altura*fator)))
                resized=imagem_pil.resize((nova_largura,nova_altura),Image.Resampling.LANCZOS)
                working=resized

        gray=ImageOps.grayscale(working)
        auto=ImageOps.autocontrast(gray,cutoff=1)
        contrast=ImageEnhance.Contrast(auto).enhance(1.8)
        sharpened=contrast.filter(ImageFilter.SHARPEN)
        threshold=_otsu_threshold(sharpened)
        binary=sharpened.point(lambda pixel:255 if pixel>threshold else 0)

        # Normaliza a polaridade para texto escuro em fundo claro. Esta é uma
        # variante auxiliar: a imagem colorida original continua intacta.
        histogram=binary.histogram()
        if histogram[255] < (binary.width*binary.height)/2:
            normalized=ImageOps.invert(binary)
            binary.close()
            binary=normalized
        return binary
    except Exception:
        if binary is not None:
            binary.close()
        raise
    finally:
        for temporary in (resized,gray,auto,contrast,sharpened):
            if temporary is not None:
                try: temporary.close()
                except Exception: pass


def _prepare_variants(image):
    """Variantes complementares; preserva a imagem original e acrescenta OCR binário adaptativo."""
    gray=ImageOps.grayscale(image)
    contrast=ImageEnhance.Contrast(gray).enhance(1.8)
    sharp=contrast.filter(ImageFilter.SHARPEN)
    auto=ImageOps.autocontrast(sharp)
    up=gray.resize((min(3200,max(1,gray.width*2)),min(3200,max(1,gray.height*2))),Image.Resampling.LANCZOS)
    up=ImageOps.autocontrast(ImageEnhance.Contrast(up).enhance(1.45))
    # Esta saída é usada só em um passe OCR seletivo; visão e demais passes
    # continuam recebendo as cores e os detalhes originais.
    binary=preparar_imagem_para_ocr(image)
    return [image, auto, up, binary]



def _smart_title_regions(image):
    """Cria regiões candidatas sem depender de OpenCV: topo, centro e faixa de maior contraste."""
    w,h=image.size
    regions=[]
    bands=[(0.0,0.32),(0.20,0.62),(0.45,0.90)]
    gray=ImageOps.grayscale(image)
    for idx,(a,b) in enumerate(bands):
        y1,y2=int(h*a),int(h*b)
        if y2-y1 >= 30:
            crop=image.crop((0,y1,w,y2))
            regions.append((f"band_{idx}",crop,y1))
    # Uma região central larga costuma conter logos/títulos sobre personagens.
    y1=int(h*0.22); y2=int(h*0.72)
    regions.append(("title_center",image.crop((0,y1,w,y2)),y1))
    return regions

def _candidate_windows(words):
    """Monta grupos de palavras próximos para recuperar títulos quebrados pelo OCR."""
    if not words: return []
    seq=sorted(words,key=lambda x:(x["top"],x["left"]))
    out=[]
    for i in range(len(seq)):
        chunk=[]
        for j in range(i,min(i+10,len(seq))):
            w=seq[j]
            if chunk and abs(w["top"]-chunk[-1]["top"])>max(
                34,int((w["height"]+chunk[-1]["height"])/2)*2
            ):
                break
            chunk.append(w)
            txt=limpar_linha(" ".join(x["text"] for x in chunk))
            if 2<=len(txt.split())<=8 and 5<=len(txt)<=80:
                conf=sum(x["conf"] for x in chunk)/len(chunk)
                out.append((txt,conf,chunk[0]["top"],chunk))
    return out

def _candidate_quality(text, conf=0, height=0, words=None, relative_top=0.5):
    n=normalizar_texto(text)
    ws=n.split()
    if not ws: return -999
    if parece_lixo(text): return -999
    sentence_like = _looks_like_sentence(text)
    # Títulos muito longos (novels/adaptações) podem passar de 9 palavras.
    # Só liberamos esse caso quando o texto veio de um bloco visual grande e confiável.
    if sentence_like:
        long_title_exception = len(ws) >= 9 and height >= 34 and float(conf) >= 58 and not re.search(r'[,!?]{2,}', text)
        if not long_title_exception:
            return -999
    if height<15 and not any(w in TITLE_SIGNAL_WORDS for w in ws): return -999

    score=float(conf)*0.68
    if 3<=len(ws)<=6:
        score += 31
    elif len(ws)==2:
        score += 20
    elif len(ws)==1:
        score += 7
    elif 7<=len(ws)<=9:
        score -= 4
    elif 10<=len(ws)<=14:
        score += 4 if height >= 34 else -6
    else:
        score -= 20

    if height>=52: score += 28
    elif height>=38: score += 22
    elif height>=28: score += 14
    elif height>=20: score += 7

    score += max(0,10-abs(relative_top-0.42)*18)
    score -= _context_penalty(ws)
    if any(w in TITLE_SIGNAL_WORDS for w in ws): score += 18
    if re.search(r"\b(19|20)\d{2}\b",text): score -= 22
    if sum(ch in text for ch in ".:;")>=2: score -= 10
    return score

def _assemble_large_text_runs(words):
    """Reconstrói títulos quebrados em várias linhas/blocos usando palavras maiores."""
    big=[w for w in words if w.get("height",0)>=24 and w.get("conf",0)>=45]
    if not big: return []
    big=sorted(big,key=lambda x:(x["top"],x["left"]))
    lines=[]
    for w in big:
        center=w["top"]+w.get("height",0)/2
        placed=False
        for line in lines:
            if abs(center-line["center"]) <= max(26, w.get("height",0)*0.75):
                line["words"].append(w); line["center"]=(line["center"]+center)/2; placed=True; break
        if not placed:
            lines.append({"center":center,"words":[w]})
    for line in lines: line["words"].sort(key=lambda x:x["left"])
    lines.sort(key=lambda x:x["center"])
    out=[]
    for i in range(len(lines)):
        group=[]; last=None
        for j in range(i,min(i+4,len(lines))):
            cur=lines[j]
            if last is not None and cur["center"]-last > 95: break
            group.append(cur); last=cur["center"]
            txt=limpar_linha(" ".join(limpar_linha(" ".join(w["text"] for w in ln["words"])) for ln in group))
            if 2<=len(txt.split())<=18 and len(txt)<=150:
                conf=sum(w["conf"] for ln in group for w in ln["words"])/max(1,sum(len(ln["words"]) for ln in group))
                height=max((w.get("height",0) for ln in group for w in ln["words"]),default=0)
                top=min((w["top"] for ln in group for w in ln["words"]),default=0)
                out.append((txt,conf,height,top))
    return out[:30]


def _evaluate_ocr_words(words,image_h):
    if not words: return []
    lines=[]
    for txt,conf,top,line_words in _group_ocr_lines(words):
        heights=[max(1,x.get("height",0)) for x in line_words]
        height=max(heights) if heights else 0
        rel=top/max(1,image_h)
        score=_candidate_quality(txt,conf,height,line_words,rel)
        if score>-999:
            lines.append((score,txt,conf,height,top,line_words))
    for txt,conf,top,chunk in _candidate_windows(words):
        height=max((x.get("height",0) for x in chunk),default=0)
        rel=top/max(1,image_h)
        score=_candidate_quality(txt,conf,height,chunk,rel)-3
        if score>-999:
            lines.append((score,txt,conf,height,top,chunk))
    lines.sort(key=lambda x:x[0],reverse=True)

    out=[];seen=set()
    for item in lines:
        score,txt,*_=item
        key=normalizar_texto(txt)
        if not key or key in seen: continue
        threshold=58 if len(key.split())>=2 else 68
        if score<threshold: continue
        seen.add(key)
        out.append(item)
        if len(out)>=12: break
    return out

def _ocr_candidate_text(items):
    return "\n".join(x[1] for x in items[:8])

def read_image_anchor_text(image_bytes):
    """OCR rápido para a primeira identificação.
    Primeiro lê a imagem inteira em até 1280 px; só faz recortes extras
    quando o primeiro passe não encontrou uma pista forte.
    """
    if not TESSERACT_AVAILABLE:
        return ""
    cached=_ocr_cache_get(image_bytes,"anchor")
    if cached is not None:
        return str(cached)
    try:
        image=_resize_for_ocr(ImageOps.exif_transpose(Image.open(BytesIO(image_bytes))),max_width=1280)
        text=pytesseract.image_to_string(image,lang=OCR_LANGUAGE,config='--oem 3 --psm 6 -c preserve_interword_spaces=1')
        text=str(text or '').strip()
        low=normalizar_texto(text)
        known=canonical_title_from_text(text) or ''
        season_hit=infer_season_from_title_text(text)

        # Se já temos título ou temporada, não gastamos uma segunda bateria de OCR.
        if known or (isinstance(season_hit,dict) and season_hit.get('season')):
            result=((known+' ') if known else '')+text
            result=result[:3600]
            _ocr_cache_put(image_bytes,result,"anchor")
            return result

        # Fallback barato: duas regiões em paralelo apenas quando o quadro inteiro falhou.
        w,h=image.size
        crops=[image.crop((0,0,w,int(h*0.55))), image.crop((0,int(h*0.45),w,h))]
        import concurrent.futures
        with concurrent.futures.ThreadPoolExecutor(max_workers=2) as ex:
            fs=[ex.submit(pytesseract.image_to_string,c,lang=OCR_LANGUAGE,config='--oem 3 --psm 6') for c in crops]
            parts=[]
            for f in fs:
                try: parts.append(f.result())
                except Exception: pass
        text=' '.join([text,*parts]).strip()
        known=canonical_title_from_text(text) or ''
        if known:
            text=known+' '+text
        result=text[:3600]
        _ocr_cache_put(image_bytes,result,"anchor")
        return result
    except Exception:
        return ""

def read_image_candidates(image_bytes):
    """OCR multi-pass: regiões prováveis + variantes + ranking de título. Evita dezenas de passes redundantes."""
    if not TESSERACT_AVAILABLE:
        return []
    cached=_ocr_cache_get(image_bytes,"deep")
    if cached is not None:
        return list(cached) if isinstance(cached,list) else []
    try:
        image=_resize_for_ocr(ImageOps.exif_transpose(Image.open(BytesIO(image_bytes))),max_width=2200)
        w,h=image.size
        all_words=[]

        jobs=[("full",image,0,11),("full_block",image,0,6)]
        jobs.extend((name,crop,yoff,11) for name,crop,yoff in _smart_title_regions(image))

        # Variantes apenas nas duas regiões de maior valor: evita custo explosivo.
        regions=_smart_title_regions(image)
        for idx,(name,crop,yoff) in enumerate(regions[:1]):
            for vidx,var in enumerate(_prepare_variants(crop)[1:]):
                jobs.append((f"{name}_v{vidx}",var,yoff,11))

        import concurrent.futures
        max_workers=min(6,max(2,(os.cpu_count() or 4)//2))
        with concurrent.futures.ThreadPoolExecutor(max_workers=max_workers) as ex:
            futures=[ex.submit(_ocr_pass,img,psm) for _,img,_,psm in jobs]
            for (name,_,yoff,_),fut in zip(jobs,futures):
                try:
                    words=fut.result()
                    for q in words:
                        q["top"]+=yoff
                        q["_pass"]=name
                    all_words.extend(words)
                except Exception as e:
                    print("OCR pass ignorado:",name,e)

        # Deduplicação espacial mais tolerante entre crops sobrepostos.
        dedup=[]; seen=[]
        for q in sorted(all_words,key=lambda x:(x["top"],x["left"],-x["conf"])):
            nk=normalizar_texto(q["text"])
            if not nk: continue
            duplicate=False
            for old in seen[-120:]:
                if nk==old[0] and abs(q["left"]-old[1])<30 and abs(q["top"]-old[2])<30:
                    duplicate=True; break
            if duplicate: continue
            seen.append((nk,q["left"],q["top"])); dedup.append(q)

        ranked=_evaluate_ocr_words(dedup,h)
        raw="\n".join(q["text"] for q in dedup)
        assembled=_assemble_large_text_runs(dedup)
        assembled_keys={normalizar_texto(x[0]) for x in assembled}

        # Não dependemos de uma única linha: cada linha/bloco passa pelo resolvedor
        # de títulos conhecidos. Blocos maiores e com melhor confiança entram primeiro.
        candidates=[]
        known_front=[]
        def add_candidate(txt):
            if txt:
                candidates.append(txt)
                try:
                    ktitle=canonical_title_from_text(txt)
                    if ktitle:
                        known_front.append(ktitle)
                except Exception:
                    pass

        assembled_ranked=sorted(
            assembled,
            key=lambda item:(
                _candidate_quality(item[0],item[1],item[2],None,item[3]/max(1,h)),
                item[2],item[1]
            ),
            reverse=True
        )
        for txt,conf,height,top in assembled_ranked:
            if _candidate_quality(txt,conf,height,None,top/max(1,h)) > -999:
                add_candidate(txt)

        for score,txt,conf,height,top,line_words in ranked:
            add_candidate(txt)

        grouped_lines=_group_ocr_lines(dedup)
        def _line_priority(item):
            txt,conf,top,line_words=item
            font_height=max((word.get("height",0) for word in line_words),default=0)
            quality=_candidate_quality(txt,conf,font_height,line_words,top/max(1,h))
            return (quality,font_height,conf)

        for txt,conf,top,line_words in sorted(grouped_lines,key=_line_priority,reverse=True):
            if conf>=70 and 1<=len(txt.split())<=9 and not _looks_like_sentence(_strip_streaming_ui_terms(txt)):
                add_candidate(txt)

        # Títulos clássicos de uma palavra continuam válidos, inclusive depois do filtro de UI.
        for txt,conf,top,line_words in grouped_lines:
            cleaned=_strip_streaming_ui_terms(txt)
            n=normalizar_texto(cleaned)
            if conf>=68 and len(n.split())==1 and len(n)>=4 and not _is_ui_phrase(cleaned):
                add_candidate(cleaned)

        # O texto integral é fallback: não deve ultrapassar evidências de caixas grandes.
        for txt in _extract_known_title(raw):
            add_candidate(txt)
        result=[];keys=set()
        # Primeiro vêm os títulos que foram reconhecidos por regra/alias/fuzzy.
        # Só depois entram linhas genéricas. Isto evita texto promocional engolir
        # o nome real do anime.
        ordered_candidates=[]
        for c in known_front + candidates:
            if c not in ordered_candidates:
                ordered_candidates.append(c)
        for c in ordered_candidates:
            c=limpar_linha(c)
            if not c: continue
            canonical=canonical_title_from_text(c)
            value=canonical or c
            k=normalizar_texto(value)
            if not k or k in keys: continue
            if not canonical and k not in assembled_keys and (_is_ui_phrase(value) or _looks_like_sentence(value)): continue
            keys.add(k); result.append(value)
            if len(result)>=12: break
        # Fallback tardio e dirigido: só roda a leitura de âncora se o OCR profundo
        # não conseguiu produzir nenhum título conhecido. Isso evita pagar o custo
        # extra na maioria das imagens, mas recupera pôsteres difíceis como logos
        # estilizados/cortados.
        if not any(canonical_title_from_text(x) for x in result):
            anchor = read_image_anchor_text(image_bytes)
            ak = canonical_title_from_text(anchor)
            if ak and ak not in result:
                result.insert(0, ak)
        _ocr_cache_put(image_bytes,result,"deep")
        return result
    except Exception as e:
        print("Erro no OCR:",e)
        return []

def read_image_text(image_bytes):
    return "\n".join(read_image_candidates(image_bytes)[:8])

# Títulos oficiais/aliases: NUNCA traduzir o título para pesquisar.
TITLE_ALIASES = {
    # Correções clássicas de OCR e títulos usados no Brasil.
    "platinum end": "Platinum End",
    "platinumend": "Platinum End",
    "mission yozakura family": "Mission: Yozakura Family",
    "mission yozakura": "Mission: Yozakura Family",
    "yozakura family": "Mission: Yozakura Family",
    "fire force": "Fire Force",
    "enen no shouboutai": "Fire Force",
    "combustao humana": "Fire Force",
    "combustão humana": "Fire Force",
    "forca de fogo": "Fire Force",
    "força de fogo": "Fire Force",
    "bombeiros de fogo": "Fire Force",
    "wistoria wand and sword": "Wistoria: Wand and Sword",
    "tsue to tsurugi no wistoria": "Wistoria: Wand and Sword",
    "demon slayer": "Demon Slayer: Kimetsu no Yaiba",
    "kimetsu no yaiba": "Demon Slayer: Kimetsu no Yaiba",
    "demon layer": "Demon Slayer: Kimetsu no Yaiba",
    "swordsmith village": "Demon Slayer: Kimetsu no Yaiba",
    "swordsmith vil": "Demon Slayer: Kimetsu no Yaiba",
    "jordsmith village": "Demon Slayer: Kimetsu no Yaiba",
    "ordsmith villages": "Demon Slayer: Kimetsu no Yaiba",
    "ordsmith village": "Demon Slayer: Kimetsu no Yaiba",
    "jordon smith village": "Demon Slayer: Kimetsu no Yaiba",
    "my hero academia": "My Hero Academia",
    "boku no hero academia": "My Hero Academia",
    "jujutsu kaisen": "Jujutsu Kaisen",
    "one piece": "One Piece",
    "solo leveling": "Solo Leveling",
    "attack on titan": "Attack on Titan",
    "shingeki no kyojin": "Attack on Titan",
    "naruto": "Naruto",
    "naruto shippuden": "Naruto: Shippuden",
    "bleach": "Bleach",
    "black clover": "Black Clover",
    "dragon ball": "Dragon Ball",
    "dragonball": "Dragon Ball",
    "hunter x hunter": "Hunter x Hunter",
    "death note": "Death Note",
    "spy x family": "SPY x FAMILY",
    "chainsaw man": "Chainsaw Man",
    "blue lock": "Blue Lock",
    "haikyuu": "Haikyu!!",
    "haikyu": "Haikyu!!",
    "tokyo revengers": "Tokyo Revengers",
    "dandadan": "DAN DA DAN",
    "dan da dan": "DAN DA DAN",
    "frieren": "Frieren: Beyond Journey's End",
    "sousou no frieren": "Frieren: Beyond Journey's End",
    "oshi no ko": "[Oshi no Ko]",
    "mushoku tensei": "Mushoku Tensei: Jobless Reincarnation",
    "re zero": "Re:ZERO -Starting Life in Another World-",
    "rezero": "Re:ZERO -Starting Life in Another World-",
    "that time i got reincarnated as a slime": "That Time I Got Reincarnated as a Slime",
    "tensura": "That Time I Got Reincarnated as a Slime",
    "one punch man": "One-Punch Man",
    "mob psycho 100": "Mob Psycho 100",
    "vinland saga": "VINLAND SAGA",
    "dr stone": "Dr. STONE",
    "dr stone": "Dr. STONE",
    "jojos bizarre adventure": "JoJo's Bizarre Adventure",
    "jojo bizarre adventure": "JoJo's Bizarre Adventure",
    "the promised neverland": "The Promised Neverland",
    "classroom of the elite": "Classroom of the Elite",
    "kaguya sama love is war": "Kaguya-sama: Love is War",
    "komi cant communicate": "Komi Can't Communicate",
    "spy family": "SPY x FAMILY",
    "black butler": "Black Butler",
    "blue exorcist": "Blue Exorcist",
    "sakamoto days": "SAKAMOTO DAYS",
    "kaiju no 8": "Kaiju No. 8",
    "kaiju 8": "Kaiju No. 8",
    "wind breaker": "WIND BREAKER",
    "the apothecary diaries": "The Apothecary Diaries",
    "kage no jitsuryokusha ni naritakute": "The Eminence in Shadow",
    "eminence in shadow": "The Eminence in Shadow",
    "danmachi": "Is It Wrong to Try to Pick Up Girls in a Dungeon?",
    "is it wrong to try to pick up girls in a dungeon": "Is It Wrong to Try to Pick Up Girls in a Dungeon?",
    "pokemon": "Pokémon",
    "digimon": "Digimon Adventure",
    "sailor moon": "Sailor Moon",
    "cardcaptor sakura": "Cardcaptor Sakura",
    "inuyasha": "InuYasha",
    "yu yu hakusho": "Yu Yu Hakusho",
    "fullmetal alchemist": "Fullmetal Alchemist: Brotherhood",
    "fullmetal alchemist brotherhood": "Fullmetal Alchemist: Brotherhood",
    "fairy tail": "FAIRY TAIL",
    "magi": "Magi: The Labyrinth of Magic",
    "noragami": "Noragami",
    "sword art online": "Sword Art Online",
    "arte da espada online": "Sword Art Online",
    "arte de espada online": "Sword Art Online",
    "swordartonline": "Sword Art Online",
    "sao": "Sword Art Online",
    "oregairu": "My Teen Romantic Comedy SNAFU",
    "my teen romantic comedy snafu": "My Teen Romantic Comedy SNAFU",
    "rascal does not dream": "Rascal Does Not Dream of Bunny Girl Senpai",
    "bunny girl senpai": "Rascal Does Not Dream of Bunny Girl Senpai",
    "toradora": "Toradora!",
    "your lie in april": "Your Lie in April",
    "anohana": "Anohana: The Flower We Saw That Day",
    "clannad": "Clannad",
    "violet evergarden": "Violet Evergarden",
    "your name": "Your Name.",
    "weathering with you": "Weathering With You",
    "a silent voice": "A Silent Voice",
    "spirited away": "Spirited Away",
    "my neighbor totoro": "My Neighbor Totoro",
    "totoro": "My Neighbor Totoro",
    "howls moving castle": "Howl's Moving Castle",
    "howl moving castle": "Howl's Moving Castle",
    "princess mononoke": "Princess Mononoke",
    "kiki delivery service": "Kiki's Delivery Service",
    "dragon ball z": "Dragon Ball Z",
    "dragon ball super": "Dragon Ball Super",
    "dragon ball daima": "Dragon Ball DAIMA",
    "dragon ball gt": "Dragon Ball GT",
    "boruto": "Boruto: Naruto Next Generations",
    "boruto naruto next generations": "Boruto: Naruto Next Generations",
    "naruto shippuden": "Naruto: Shippuden",
    "samurai champloo": "Samurai Champloo",
    "cowboy bebop": "Cowboy Bebop",
    "trigun": "Trigun",
    "evangelion": "Neon Genesis Evangelion",
    "neon genesis evangelion": "Neon Genesis Evangelion",
    "code geass": "Code Geass",
    "steins gate": "Steins;Gate",
    "erased": "ERASED",
    "parasyte": "Parasyte -the maxim-",
    "tokyo ghoul": "Tokyo Ghoul",
    "tokyo ghoulre": "Tokyo Ghoul:re",
    "akame ga kill": "Akame ga Kill!",
    "assassination classroom": "Assassination Classroom",
    "food wars": "Food Wars!",
    "shokugeki no soma": "Food Wars! Shokugeki no Soma",
    "the seven deadly sins": "The Seven Deadly Sins",
    "seven deadly sins": "The Seven Deadly Sins",
    "record of ragnarok": "Record of Ragnarok",
    "baki": "Baki",
    "baki hanma": "Baki Hanma",
    "kengan ashura": "Kengan Ashura",
    "moriarty the patriot": "Moriarty the Patriot",
    "bungou stray dogs": "Bungo Stray Dogs",
    "bungo stray dogs": "Bungo Stray Dogs",
    "durara": "Durarara!!",
    "durarara": "Durarara!!",
    "seraph of the end": "Seraph of the End",
    "goblin slayer": "Goblin Slayer",
    "overlord": "Overlord",
    "konosuba": "KONOSUBA -An Explosion on This Wonderful World!",
    "konosuba an explosion": "KONOSUBA -An Explosion on This Wonderful World!",
    "the rising of the shield hero": "The Rising of the Shield Hero",
    "shield hero": "The Rising of the Shield Hero",
    "arifureta": "Arifureta: From Commonplace to World's Strongest",
    "saga of tanya the evil": "Saga of Tanya the Evil",
    "tanya the evil": "Saga of Tanya the Evil",
    "no game no life": "No Game No Life",
    "log horizon": "Log Horizon",
    "the devil is a part timer": "The Devil Is a Part-Timer!",
    "devil is a part timer": "The Devil Is a Part-Timer!",
    "the ancient magus bride": "The Ancient Magus' Bride",
    "ancient magus bride": "The Ancient Magus' Bride",
    "to your eternity": "To Your Eternity",
    "the dangers in my heart": "The Dangers in My Heart",
    "insomniacs after school": "Insomniacs After School",
    "horimiya": "Horimiya",
    "skip and loafer": "Skip and Loafer",
    "my dress up darling": "My Dress-Up Darling",
    "dress up darling": "My Dress-Up Darling",
    "rent a girlfriend": "Rent-a-Girlfriend",
    "kakegurui": "Kakegurui",
    "tomodachi game": "Tomodachi Game",
    "summer time rendering": "Summertime Rendering",
    "odd taxi": "ODDTAXI",
    "pluto": "PLUTO",
    "cyberpunk edgerunners": "Cyberpunk: Edgerunners",
    "arcane": "Arcane",
    "kpop demon hunters": "KPop Demon Hunters",
    "pokemon indigo league": "Pokémon",
    "gintama": "Gintama",
    "hellsing": "Hellsing",
    "hellsing ultimate": "Hellsing Ultimate",
    "fate zero": "Fate/Zero",
    "fate stay night": "Fate/stay night",
    "fate stay night unlimited blade works": "Fate/stay night: Unlimited Blade Works",
    "fate grand order": "Fate/Grand Order",
    "monogatari": "Monogatari",
    "bakemonogatari": "Bakemonogatari",
    "made in abyss": "Made in Abyss",
    "86 eighty six": "86 EIGHTY-SIX",
    "eighty six": "86 EIGHTY-SIX",
    "bocchi the rock": "Bocchi the Rock!",
    "k on": "K-ON!",
    "love live": "Love Live! School Idol Project",
    "sound euphonium": "Sound! Euphonium",
    "a place further than the universe": "A Place Further than the Universe",
    "odd taxi": "ODDTAXI",
    "sonny boy": "Sonny Boy",
    "ranking of kings": "Ranking of Kings",
    "toilet bound hanako kun": "Toilet-bound Hanako-kun",
    "hanako kun": "Toilet-bound Hanako-kun",
    "akudama drive": "Akudama Drive",
    "wonder egg priority": "Wonder Egg Priority",
    "lycoris recoil": "Lycoris Recoil",
    "call of the night": "Call of the Night",
    "summertime render": "Summertime Rendering",
    "summertime rendering": "Summertime Rendering",
    "heavenly delusion": "Heavenly Delusion",
    "tengoku daimakyo": "Heavenly Delusion",
    "delicious in dungeon": "Delicious in Dungeon",
    "delicious in dungeon": "Delicious in Dungeon",
    "the weakest tamer began a journey to pick up trash": "The Weakest Tamer Began a Journey to Pick Up Trash",
    "faraway paladin": "The Faraway Paladin",
    "ranking of kings treasure chest": "Ranking of Kings: The Treasure Chest of Courage",
    "sword of the demon hunter": "Sword of the Demon Hunter",
    "wind breaker": "WIND BREAKER",
    "undead unluck": "Undead Unluck",
    "undead unlock": "Undead Unluck",
    "shangri la frontier": "Shangri-La Frontier",
    "shangri la frontier": "Shangri-La Frontier",
    "the wrong way to use healing magic": "The Wrong Way to Use Healing Magic",
    "the unwanted undead adventurer": "The Unwanted Undead Adventurer",
    "solo leveling": "Solo Leveling",
    "tower of god": "Tower of God",
    "god of high school": "The God of High School",
    "noblesse": "Noblesse",
    "lookism": "Lookism",
    "viral hit": "Viral Hit",
    "wind breaker anime": "WIND BREAKER",
    "hell paradise": "Hell's Paradise",
    "jigokuraku": "Hell's Paradise",
    "undead unluck": "Undead Unluck",
    "zom 100": "Zom 100: Bucket List of the Dead",
    "zom100": "Zom 100: Bucket List of the Dead",
    "drifters": "Drifters",
    "golden kamuy": "Golden Kamuy",
    "kingdom": "Kingdom",
    "world trigger": "World Trigger",
    "fire force": "Fire Force",
    "soul eater": "Soul Eater",
    "soul eater not": "Soul Eater NOT!",
    "blue giant": "BLUE GIANT",
    "mashle": "MASHLE: MAGIC AND MUSCLES",
    "mashle magic and muscles": "MASHLE: MAGIC AND MUSCLES",
    "shy": "SHY",
    "the duke of death and his maid": "The Duke of Death and His Maid",
    "my happy marriage": "My Happy Marriage",
    "7th time loop": "7th Time Loop: The Villainess Enjoys a Carefree Life Married to Her Worst Enemy!",
    "7th time loop": "7th Time Loop: The Villainess Enjoys a Carefree Life Married to Her Worst Enemy!",
    "villainess level 99": "Villainess Level 99",
    "why raeliana ended up at the duke mansion": "Why Raeliana Ended Up at the Duke's Mansion",
    "raeliana": "Why Raeliana Ended Up at the Duke's Mansion",
    "my next life as a villainess": "My Next Life as a Villainess",
    "ascendance of a bookworm": "Ascendance of a Bookworm",
    "the saint's magic power is omnipotent": "The Saint's Magic Power is Omnipotent",
    "saints magic power": "The Saint's Magic Power is Omnipotent",
    "snow white with the red hair": "Snow White with the Red Hair",
    "fruits basket": "Fruits Basket",
    "maid sama": "Maid Sama!",
    "kaichou wa maid sama": "Maid Sama!",
    "monthly girls nozaki kun": "Monthly Girls' Nozaki-kun",
    "wotakoi": "Wotakoi: Love Is Hard for Otaku",
    "love is hard for otaku": "Wotakoi: Love Is Hard for Otaku",
    "golden time": "Golden Time",
    "blue spring ride": "Ao Haru Ride",
    "ao haru ride": "Ao Haru Ride",
    "orange": "Orange",
    "relife": "ReLIFE",
    "nana": "NANA",
    "beck mongolian chop squad": "Beck: Mongolian Chop Squad",
    "initial d": "Initial D",
    "mf ghost": "MF GHOST",
    "haibane renmei": "Haibane Renmei",
    "serial experiments lain": "Serial Experiments Lain",
    "texhnolyze": "Texhnolyze",
    "black lagoon": "Black Lagoon",
    "darker than black": "Darker than Black",
    "psycho pass": "Psycho-Pass",
    "ghost in the shell": "Ghost in the Shell",
    "akira": "Akira",
    "perfect blue": "Perfect Blue",
    "paprika": "Paprika",
    "redline": "Redline",
    "promare": "PROMARE",
    "gurren lagann": "Gurren Lagann",
    "kill la kill": "Kill la Kill",
    "darling in the franxx": "DARLING in the FRANXX",
    "little witch academia": "Little Witch Academia",
    "cyborg 009": "Cyborg 009",
    "astro boy": "Astro Boy",
    "doraemon": "Doraemon",
    "crayon shin chan": "Crayon Shin-chan",
    "detective conan": "Detective Conan",
    "case closed": "Case Closed",
    "bakugan": "Bakugan Battle Brawlers",
    "inazuma eleven": "Inazuma Eleven",
    "digimon adventure 02": "Digimon Adventure 02",
    "yu gi oh": "Yu-Gi-Oh!",
    "yu gi oh duel monsters": "Yu-Gi-Oh! Duel Monsters",
    "beyblade": "Beyblade",
    "shaman king": "Shaman King",
    "zatch bell": "Zatch Bell!",
    "pokemon horizons": "Pokémon Horizons",
    "shadows house": "Shadows House",
    "shadow house": "Shadows House",
    "your name": "Your Name.",
    "kimi no na wa": "Your Name.",
    "kimi no na wa.": "Your Name.",
    "your name kimi no na wa": "Your Name.",
}

def _compact(n): return re.sub(r"[^a-z0-9]", "", normalizar_texto(n))

def _edit_distance(a,b):
    a=str(a); b=str(b)
    if a==b: return 0
    if not a: return len(b)
    if not b: return len(a)
    prev=list(range(len(b)+1))
    for i,ca in enumerate(a,1):
        cur=[i]
        for j,cb in enumerate(b,1):
            cur.append(min(cur[-1]+1, prev[j]+1, prev[j-1]+(ca!=cb)))
        prev=cur
    return prev[-1]

def _fuzzy_alias_match(text):
    """Recupera títulos com OCR quebrado, palavras invertidas ou pequenos erros.
    Em empates, prefere o alias mais específico/longo.
    """
    n=normalizar_texto(text)
    if not n: return None
    toks=n.split()
    if not toks: return None
    best=None  # (score, specificity, official)
    def consider(score, alias, official, minimum=80):
        if score < minimum: return
        spec=len(_compact(alias))
        if best is None or score>best[0]+1e-9 or (abs(score-best[0])<=2 and spec>best[1]):
            return (score,spec,official)
        return None
    def token_match_score(a,b):
        a=_compact(a); b=_compact(b)
        if a==b: return 100.0
        d=_edit_distance(a,b); m=max(len(a),len(b),1)
        if d==1 and m<=4: return 80.0
        if d==1 and m<=8: return 90.0
        return float(_fuzz_ratio(a,b))
    for alias,official in TITLE_ALIASES.items():
        at=normalizar_texto(alias).split()
        if not at: continue
        if len(at)==1 and len(at[0])<5: continue
        if len(at)==len(toks) and len(at)>=2:
            remaining=list(at); scores=[]
            for qt in toks:
                if not remaining: break
                vals=[token_match_score(qt,a) for a in remaining]
                j=max(range(len(remaining)), key=lambda i: vals[i])
                scores.append(vals[j]); remaining.pop(j)
            if len(scores)==len(at):
                avg=sum(scores)/len(scores); floor=min(scores)
                cand=consider(avg,alias,official,88 if floor>=76 else 999)
                if cand is not None: best=cand
                if avg>=82 and floor>=72 and any(len(w)>=5 and w in toks for w in at):
                    cand=consider(avg,alias,official,82)
                    if cand is not None: best=cand
        span_len=len(at)
        if len(at)==1 and len(toks)>1:
            continue
        for i in range(max(1, len(toks)-span_len+1)):
            window=toks[i:i+span_len]
            if len(window)!=span_len: continue
            wa=' '.join(window); aa=' '.join(at)
            sc=float(_fuzz_ratio(_compact(wa),_compact(aa)))
            distinctive=sum(1 for w in at if len(w)>=5 and w in window)
            if sc>=88 or (len(at)>=2 and sc>=78 and distinctive>=1):
                cand=consider(sc,alias,official,78 if distinctive else 88)
                if cand is not None: best=cand
        if len(at)==len(toks)+1 and at[-1].isdigit() and len(toks)>=2:
            matched=all(any(token_match_score(q,a)>=86 for a in at) for q in toks)
            if matched:
                cand=consider(91,alias,official,91)
                if cand is not None: best=cand
        if len(at)==1 and len(toks)==1 and len(at[0])>=5:
            sc=token_match_score(toks[0],at[0])
            if sc>=80:
                cand=consider(sc,alias,official,80)
                if cand is not None: best=cand
    return best[2] if best else None

def canonical_title_from_text(text):
    # Remove ruído recorrente de streaming antes de comparar, sem descartar
    # palavras do título que estejam na mesma linha da interface.
    text=_strip_streaming_ui_terms(text)
    n=normalizar_texto(text); compact=_compact(n)
    if "cime dos mundos" in n:
        return None
    # Primeiro: igualdade exata da frase ou versão compactada.
    alias_items=sorted(TITLE_ALIASES.items(), key=lambda kv: len(_compact(kv[0])), reverse=True)
    for alias,official in alias_items:
        a=normalizar_texto(alias)
        if n == a or compact == _compact(a):
            return official
    # Depois: fuzzy forte, antes do fallback por substring. Isso impede
    # "Naruto Shippude" de cair em "Naruto" só porque "naruto" está contido.
    fuzzy=_fuzzy_alias_match(text)
    if fuzzy:
        return fuzzy
    # Em seguida, aliases contidos, ordenados do mais específico para o mais curto.
    for alias,official in alias_items:
        a=normalizar_texto(alias)
        if len(a.split())>=2 and (a in n or _compact(a) in compact):
            return official
    # Terceiro: combinações muito características de uma franquia.
    if "swordsmith" in n or ("swordsmith" in compact and "village" in compact):
        return "Demon Slayer: Kimetsu no Yaiba"
    if "demon" in n and ("layer" in n or "slayer" in n or "kimetsu" in n):
        return "Demon Slayer: Kimetsu no Yaiba"
    words=set(n.split())
    if "tsue" in words and "to" in words: return "Wistoria: Wand and Sword"
    if "wistoria" in words: return "Wistoria: Wand and Sword"
    return None

def infer_season_from_title_text(title_text, category="Anime"):
    """Resolve temporada/arco somente quando houver pista textual confiável."""
    n=normalizar_texto(title_text)
    compact=_compact(n)
    # Explicit season markers.
    patterns=(
        (r"\b(?:season|temporada)\s*0*(\d{1,2}|[ivxl]{1,5})\b", None),
        (r"\bs0*(\d{1,2})\b", None),
        (r"\b0*(\d{1,2})\s*[ªa]\s*temporada\b", None),
        (r"\b0*(\d{1,2})(?:st|nd|rd|th)\s+season\b", None),
        (r"\b(?:season|temporada)\s+([a-z]+)\b", None),
    )
    ordinal_words={"first":1,"second":2,"third":3,"fourth":4,"fifth":5,"primeira":1,"segunda":2,"terceira":3,"quarta":4,"quinta":5}
    roman_numbers={"i":1,"ii":2,"iii":3,"iv":4,"v":5,"vi":6,"vii":7,"viii":8,"ix":9,"x":10}
    for pat,_ in patterns:
        m=re.search(pat,n,re.I)
        if m:
            raw=m.group(1).lower()
            # O Tesseract às vezes lê o numeral romano II como "Il", "ll" ou "li".
            if raw in {"il","ll","li"}: raw="ii"
            try: sn=int(raw)
            except Exception: sn=ordinal_words.get(raw,roman_numbers.get(raw))
            if sn is not None:
                sn=max(1,int(sn))
                return {"season":sn,"season_title":f"Season {sn}","arc":f"Season {sn}","verified_hint":True}

    if "fire force" in n or "enen no shouboutai" in n:
        # Common official naming cues for this franchise. Only explicit text triggers them.
        if any(k in n for k in ("third season","3rd season","season 3","season3","s3","3a temporada","3 temporada","terceira temporada")):
            return {"season":3,"season_title":"Fire Force Season 3","arc":"Fire Force Season 3","verified_hint":True}
        if any(k in n for k in ("second season","2nd season","season 2","season2","s2","2a temporada","2 temporada","segunda temporada")):
            return {"season":2,"season_title":"Fire Force Season 2","arc":"Fire Force Season 2","verified_hint":True}
        if any(k in n for k in ("first season","1st season","season 1","season1","s1","1a temporada","1 temporada","primeira temporada")):
            return {"season":1,"season_title":"Fire Force Season 1","arc":"Fire Force Season 1","verified_hint":True}

    if ("demon slayer" in n or "kimetsu no yaiba" in n or "swordsmith" in n or "swordsmithvil" in compact or "jordsmith vil" in n or "jordsmithvil" in compact or "swordsmith vil" in n or "ordsmith vil" in n):
        if ("swordsmith village" in n or "swordsmith vil" in n or "ordsmith vil" in n or "jordsmith vil" in n or "jordsmithvil" in compact or "swordsmithvil" in compact or "ordsmithvil" in compact):
            return {"season":3,"season_title":"Swordsmith Village Arc","arc":"Swordsmith Village Arc","verified_hint":True}
        if "entertainment district" in n:
            return {"season":2,"season_title":"Entertainment District Arc","arc":"Entertainment District Arc","verified_hint":True}
        if "mugen train" in n:
            return {"season":2,"season_title":"Mugen Train Arc","arc":"Mugen Train Arc","verified_hint":True}
        if "final selection" in n or "infinity castle" in n:
            return {"season":1 if "final selection" in n else None,"season_title":"Infinity Castle","arc":"Infinity Castle","verified_hint":False}
    return {"season":None,"season_title":"","arc":"","verified_hint":False}

def _extract_known_title(text):
    flat=re.sub(r"\s+"," ",text or "")
    canonical=canonical_title_from_text(flat)
    return [canonical] if canonical else []

def translate_synopsis(text):
    text=limpar_linha(text)
    if not text or len(text)<8: return text
    key='synopsis_pt:'+normalizar_texto(text)
    cached=cache_get(key)
    if cached:
        cached_text=str(cached.get('text',text) if isinstance(cached,dict) else text)
        if cached_text and 'QUERY LENGTH LIMIT EXCEEDED' not in cached_text.upper() and 'MAX ALLOWED QUERY' not in cached_text.upper():
            return cached_text

    # MyMemory aceita no máximo 500 caracteres por consulta. Divida a sinopse
    # em blocos menores; nunca transforme a mensagem de limite em sinopse.
    def split_chunks(value, limit=430):
        chunks=[]; current=''
        for paragraph in str(value or '').splitlines():
            sentences=re.split(r'(?<=[.!?])\s+',paragraph.strip())
            for sentence in sentences:
                sentence=sentence.strip()
                if not sentence: continue
                if len(sentence)>limit:
                    words=sentence.split()
                    pieces=[]; piece=''
                    for word in words:
                        candidate=(piece+' '+word).strip()
                        if len(candidate)>limit and piece:
                            pieces.append(piece); piece=word
                        else:
                            piece=candidate
                    if piece: pieces.append(piece)
                else:
                    pieces=[sentence]
                for part in pieces:
                    candidate=(current+' '+part).strip()
                    if len(candidate)>limit and current:
                        chunks.append(current); current=part
                    else:
                        current=candidate
        if current: chunks.append(current)
        return chunks or [str(value)[:limit]]

    def translate_chunk(chunk):
        try:
            if len(chunk)>450: return ''
            response=requests.get(
                'https://api.mymemory.translated.net/get',
                params={'q':chunk,'langpair':'en|pt-BR'},
                timeout=5,
                headers={'User-Agent':USER_AGENT}
            )
            if not response.ok: return ''
            payload=response.json() or {}
            if str(payload.get('responseStatus') or '200') not in ('200','OK'): return ''
            translated=str((payload.get('responseData') or {}).get('translatedText') or '').strip()
            if not translated or 'QUERY LENGTH LIMIT EXCEEDED' in translated.upper(): return ''
            return translated
        except Exception as error:
            print('Tradução de trecho indisponível:',error)
            return ''

    chunks=split_chunks(text)
    try:
        if len(chunks)==1:
            translated_parts=[translate_chunk(chunks[0])]
        else:
            import concurrent.futures
            with concurrent.futures.ThreadPoolExecutor(max_workers=min(4,len(chunks))) as pool:
                translated_parts=list(pool.map(translate_chunk,chunks))
        # Se um trecho falhar, preserve a sinopse original inteira em vez de
        # salvar uma tradução incompleta ou uma mensagem técnica do provedor.
        if not all(translated_parts):
            return text
        translated=' '.join(part.strip() for part in translated_parts).strip()
        if translated and translated.lower()!=text.lower():
            cache_put(key,{'text':translated})
            return translated
    except Exception as error:
        print('Tradução da sinopse indisponível:',error)
    return text

def clean_anime_candidates(text):
    if not text: return []
    raw=" ".join(limpar_linha(x) for x in str(text).splitlines())
    candidates=[]
    alias=canonical_title_from_text(raw)
    if alias: candidates.append(alias)
    patterns=[r"Tsue\s+to\s+Tsurugi\s+no\s+Wistoria",r"Wistoria",r"Jujutsu\s+Kaisen",r"One\s+Piece",r"Solo\s+Leveling",r"Attack\s+on\s+Titan",r"Demon\s+Slayer",r"Naruto",r"Bleach",r"Black\s+Clover",r"Fire\s+Force",r"Enen\s+no\s+Shouboutai"]
    for p in patterns:
        for m in re.findall(p,raw,re.I):
            if m and normalizar_texto(m) not in {normalizar_texto(x) for x in candidates}: candidates.append(m)
    for line in str(text).splitlines():
        line=limpar_linha(line)
        if not line or parece_lixo(line): continue
        parts=re.split(r"\s{2,}|\||•|·|—|–",line)
        for part in parts:
            part=limpar_linha(part); words=normalizar_texto(part).split()
            if (5<=len(part)<=70 and 2<=len(words)<=8 and
                not parece_lixo(part) and not _looks_like_sentence(part) and
                not any(w.isdigit() for w in words)):
                candidates.append(part)
    result=[]; seen=set()
    def rank(x):
        w=normalizar_texto(x).split(); pts=0
        pts+=sum(20 for p in w if p in TITLE_SIGNAL_WORDS)
        pts+=15 if 2<=len(w)<=6 else 0
        pts-=35 if any(v in w for v in {"apareceu","aparecer","clique","veja","confira","assista","resultado","curtir","curtido"}) else 0
        pts-=30 if any(v in w for v in {"comentarios","biblioteca","configuracoes","estatisticas","adicionar"}) else 0
        pts-=20 if len(w)>=7 else 0
        pts-=_context_penalty(w)
        return pts
    for c in sorted(candidates,key=rank,reverse=True):
        k=normalizar_texto(c)
        if k and k not in seen: seen.add(k); result.append(c)
    return result[:8]

# ============================================================
# PESQUISA ONLINE + CACHE + FALLBACK
# ============================================================

def _cache_key(q): return normalizar_texto(q)

def cache_get(q):
    k=_cache_key(q)
    try:
        c=db(); row=c.execute("SELECT data,created_at FROM anime_cache WHERE query=?",(k,)).fetchone(); c.close()
        if row and time.time()-float(row["created_at"])<CACHE_TTL_SECONDS: return json.loads(row["data"])
    except Exception: pass
    return None

def cache_put(q,data):
    k=_cache_key(q)
    if not k: return
    try:
        c=db(); c.execute("CREATE TABLE IF NOT EXISTS anime_cache(query TEXT PRIMARY KEY,data TEXT NOT NULL,created_at REAL NOT NULL)"); c.execute("INSERT OR REPLACE INTO anime_cache VALUES(?,?,?)",(k,json.dumps(data,ensure_ascii=False),time.time())); c.commit(); c.close()
    except Exception as e: print("Cache erro:",e)

def kitsu_search(query, translate=True):
    """Busca anime no Kitsu. Não exige chave e funciona como terceiro fallback."""
    query=str(query or "").strip()
    if not query: return []
    try:
        r=requests.get(KITSU_URL+"/anime", params={"filter[text]":query,"page[limit]":10}, headers={"User-Agent":USER_AGENT,"Accept":"application/vnd.api+json"}, timeout=KITSU_TIMEOUT)
        if not r.ok: return []
        out=[]
        for row in (r.json().get("data") or []):
            a=row.get("attributes") or {}; titles=a.get("titles") or {}
            title=titles.get("canonical") or a.get("canonicalTitle") or ""
            if not title: continue
            cover=((a.get("posterImage") or {}).get("large") or (a.get("posterImage") or {}).get("original") or (a.get("posterImage") or {}).get("medium") or "")
            start=a.get("startDate") or ""
            year=int(start[:4]) if str(start)[:4].isdigit() else None
            out.append({"id":row.get("id"),"title":title,"title_romaji":title,"title_english":titles.get("en") or titles.get("en_jp") or "","title_japanese":titles.get("ja_jp") or "","episodes":a.get("episodeCount"),"status":a.get("status") or "","score":(round(float(a.get("averageRating"))/10,1) if a.get("averageRating") not in (None,"") else None),"year":year,"type":a.get("showType") or "TV","url":"https://kitsu.io/anime/"+str(row.get("id")),"cover":cover,"images":{"kitsu":a.get("posterImage") or {}},"season":None,"aired":{"from":start},"duration":(str(a.get("episodeLength"))+" min") if a.get("episodeLength") else "","synopsis":a.get("synopsis") or "","synopsis_pt":(translate_synopsis(a.get("synopsis") or "") if translate else (a.get("synopsis") or "")),"genres":[],"category":"Anime","source":"Kitsu"})
        return out
    except Exception as e:
        print("Kitsu indisponível:",e); return []

TMDB_GENRES = {
    12:"Adventure",14:"Fantasy",16:"Animation",18:"Drama",27:"Horror",28:"Action",
    35:"Comedy",36:"History",37:"Western",53:"Thriller",80:"Crime",99:"Documentary",
    878:"Science Fiction",9648:"Mystery",10402:"Music",10749:"Romance",10751:"Family",
    10752:"War",10759:"Action & Adventure",10762:"Kids",10763:"News",10764:"Reality",
    10765:"Sci-Fi & Fantasy",10766:"Soap",10767:"Talk",10768:"War & Politics",10770:"TV Movie"
}

def _tmdb_request(path, params=None, timeout=8):
    if not tmdb_configured():
        return None
    query=dict(params or {})
    headers={"accept":"application/json","User-Agent":USER_AGENT}
    token=str(TMDB_TOKEN or os.getenv("TMDB_ACCESS_TOKEN") or os.getenv("TMDB_TOKEN") or "").strip()
    api_key=str(TMDB_API_KEY or os.getenv("TMDB_API_KEY") or "").strip()
    if token:
        headers["Authorization"]="Bearer "+token
    elif api_key:
        query["api_key"]=api_key
    try:
        response=requests.get(
            "https://api.themoviedb.org/3/"+str(path).lstrip("/"),
            params=query,headers=headers,timeout=timeout
        )
        if not response.ok:
            print("TMDB HTTP",response.status_code,"em",path)
            return None
        return response.json()
    except Exception as error:
        print("TMDB indisponível:",str(error)[:180])
        return None

def tmdb_search(query, media_type="multi"):
    """Busca filmes e séries no TMDB; aceita API Read Access Token ou API key."""
    query=str(query or "").strip()
    if not tmdb_configured() or not query:
        return []
    if media_type not in ("movie","tv","multi"):
        media_type="multi"
    payload=_tmdb_request("search/"+media_type,{
        "query":query,"language":"pt-BR","include_adult":"false","page":1
    })
    if not payload:
        return []
    out=[]
    for item in (payload.get("results") or [])[:12]:
        kind=str(item.get("media_type") or media_type).lower()
        if kind not in ("movie","tv"):
            continue
        title=(item.get("title") or item.get("name") or item.get("original_title") or item.get("original_name") or "").strip()
        if not title:
            continue
        date=item.get("release_date") or item.get("first_air_date") or ""
        year=int(date[:4]) if str(date)[:4].isdigit() else None
        poster=("https://image.tmdb.org/t/p/w780"+str(item.get("poster_path"))) if item.get("poster_path") else ""
        backdrop=("https://image.tmdb.org/t/p/w1280"+str(item.get("backdrop_path"))) if item.get("backdrop_path") else ""
        genre_ids=item.get("genre_ids") or []
        genres=[TMDB_GENRES.get(int(g),str(g)) for g in genre_ids if str(g).isdigit()]
        tmdb_id=item.get("id")
        out.append({
            "id":"tmdb:"+str(tmdb_id),
            "title":title,
            "title_english":item.get("original_title") or item.get("original_name") or "",
            "title_japanese":"",
            "episodes":None,
            "status":"",
            "score":float(item.get("vote_average")) if item.get("vote_average") is not None else None,
            "year":year,
            "type":"Filme" if kind=="movie" else "Série",
            "url":"https://www.themoviedb.org/"+("movie/" if kind=="movie" else "tv/")+str(tmdb_id),
            "cover":poster,
            "banner":backdrop,
            "images":{"tmdb":{"poster":poster,"backdrop":backdrop}},
            "season":None,
            "season_number":None,
            "aired":{"from":date},
            "duration":"",
            "synopsis":item.get("overview") or "",
            "synopsis_pt":item.get("overview") or "",
            "genres":genres,
            "category":"Filme" if kind=="movie" else "Série",
            "source":"TMDB",
            "external_ids":{"tmdb":str(tmdb_id)} if tmdb_id is not None else {}
        })
    return out

def tmdb_details(item):
    """Completa uma ficha TMDB com runtime, temporadas, episódios, gêneros e banner."""
    if not isinstance(item,dict) or str(item.get("source") or "").lower()!="tmdb":
        return dict(item or {})
    result=dict(item)
    raw_id=str(result.get("id") or "")
    tmdb_id=raw_id.split(":",1)[1] if raw_id.startswith("tmdb:") else raw_id
    kind="movie" if str(result.get("category") or "").lower()=="filme" else "tv"
    if not tmdb_id.isdigit():
        return result
    details=_tmdb_request(f"{kind}/{tmdb_id}",{"language":"pt-BR","append_to_response":"external_ids"},timeout=9)
    if not isinstance(details,dict):
        return result
    poster_path=details.get("poster_path")
    backdrop_path=details.get("backdrop_path")
    if poster_path:
        result["cover"]="https://image.tmdb.org/t/p/w780"+str(poster_path)
    if backdrop_path:
        result["banner"]="https://image.tmdb.org/t/p/w1280"+str(backdrop_path)
    genres=details.get("genres") or []
    if genres:
        result["genres"]=[g.get("name") for g in genres if isinstance(g,dict) and g.get("name")]
    if details.get("overview"):
        result["synopsis"]=details.get("overview")
        result["synopsis_pt"]=details.get("overview")
    if kind=="movie":
        if details.get("runtime"):
            result["duration"]=str(details.get("runtime"))+" min"
        release=details.get("release_date") or ""
        if str(release)[:4].isdigit():
            result["year"]=int(str(release)[:4])
        result["status"]=details.get("status") or ""
    else:
        run_times=details.get("episode_run_time") or []
        if run_times:
            result["duration"]=str(run_times[0])+" min por episódio"
        first_air=details.get("first_air_date") or ""
        if str(first_air)[:4].isdigit():
            result["year"]=int(str(first_air)[:4])
        result["status"]=details.get("status") or ""
        result["total_seasons"]=details.get("number_of_seasons")
        seasons=[]
        for season in details.get("seasons") or []:
            number=season.get("season_number")
            if number is None or int(number)<1:
                continue
            season_poster=season.get("poster_path")
            season_cover=("https://image.tmdb.org/t/p/w780"+str(season_poster)) if season_poster else ""
            episodes=season.get("episode_count")
            seasons.append({
                "season":int(number),
                "name":season.get("name") or ("Temporada "+str(number)),
                "episodes":episodes,
                "year":int(str(season.get("air_date") or "")[:4]) if str(season.get("air_date") or "")[:4].isdigit() else None,
                "cover":season_cover,
                "season_name":season.get("name") or "",
                "status":result.get("status") or "",
                "source_id":"tmdb:"+str(tmdb_id)+":season:"+str(number)
            })
        if seasons:
            result["seasons"]=seasons
            first=next((x for x in seasons if x["season"]==1),seasons[0])
            result["episodes"]=first.get("episodes")
            result["season_number"]=first.get("season")
        external=details.get("external_ids") or {}
        for key in ("imdb_id","tvdb_id","wikidata_id","facebook_id","instagram_id","twitter_id"):
            if external.get(key):
                result.setdefault("external_ids",{})[key]=external[key]
    result["external_ids"]={**(result.get("external_ids") or {}),"tmdb":str(tmdb_id)}
    return result

def _result_alias_keys(item):
    values=[]
    for field in ("title_english","title_romaji","title","name","title_japanese"):
        value=normalizar_texto(item.get(field) or "")
        if value and len(value)>=3 and value not in values:
            values.append(value)
    return values

def _merge_search_results(*groups):
    """Une registros da mesma obra, mantendo IDs e procedência de cada catálogo."""
    merged=[]
    alias_index={}
    for group in groups:
        for raw in group or []:
            item=dict(raw or {})
            aliases=_result_alias_keys(item)
            if not aliases:
                continue
            match_index=next((alias_index[key] for key in aliases if key in alias_index),None)
            # Algumas APIs devolvem o mesmo anime com pequenas diferenças de pontuação,
            # subtítulo ou transliteração. Fazemos uma segunda comparação conservadora
            # para não mostrar AniList e Kitsu como duas obras diferentes.
            if match_index is None:
                from difflib import SequenceMatcher
                candidate_names=[normalizar_texto(item.get(k) or "") for k in ("title","title_english","title_romaji")]
                candidate_names=[v for v in candidate_names if len(v)>=8]
                candidate_year=item.get("year")
                for idx,existing in enumerate(merged):
                    if normalizar_texto(item.get("category") or "") not in ("",normalizar_texto(existing.get("category") or "")):
                        continue
                    existing_year=existing.get("year")
                    if candidate_year and existing_year and str(candidate_year)[:4]!=str(existing_year)[:4]:
                        continue
                    existing_names=[normalizar_texto(existing.get(k) or "") for k in ("title","title_english","title_romaji")]
                    existing_names=[v for v in existing_names if len(v)>=8]
                    if any(SequenceMatcher(None,a,b).ratio()>=0.94 for a in candidate_names for b in existing_names):
                        match_index=idx
                        break
            source=str(item.get("source") or "catalogo").strip()
            source_ids=dict(item.get("external_ids") or {})
            if item.get("id") not in (None,""):
                source_ids.setdefault(source.lower().replace(" ","_"),str(item.get("id")))
            item["external_ids"]=source_ids
            if match_index is None:
                item["sources"]=list(dict.fromkeys([source]+list(item.get("sources") or [])))
                match_index=len(merged)
                merged.append(item)
            else:
                target=merged[match_index]
                target_ids=dict(target.get("external_ids") or {})
                target_ids.update(source_ids)
                target["external_ids"]=target_ids
                target["sources"]=list(dict.fromkeys(
                    list(target.get("sources") or [target.get("source") or ""])+
                    [source]+list(item.get("sources") or [])
                ))
                for field,value in item.items():
                    if field in ("external_ids","sources"):
                        continue
                    if value in (None,"",[],{}):
                        continue
                    if target.get(field) in (None,"",[],{}):
                        target[field]=value
                target["genres"]=list(dict.fromkeys(
                    list(target.get("genres") or [])+list(item.get("genres") or [])
                ))
                images=dict(target.get("images") or {})
                images.update(item.get("images") or {})
                if images:
                    target["images"]=images
                try:
                    target["_match_score"]=max(
                        float(target.get("_match_score") or 0),
                        float(item.get("_match_score") or 0)
                    )
                except Exception:
                    pass
            for alias in aliases:
                alias_index[alias]=match_index
    return merged

def smart_search_title(title, aliases=None, category_hint="", diagnostics=None, fast_mode=False, year_hint=None):
    """Motor de descoberta: várias bases independentes + IA web só quando necessário."""
    title=str(title or "").strip(); aliases=[str(x).strip() for x in (aliases or []) if str(x).strip()]
    if not title: return [], None
    trace=diagnostics if diagnostics is not None else []
    cat=normalizar_texto(category_hint)
    generic_media=("filme" in cat and "serie" in cat) or cat in {"video","filme ou serie","series e filmes"}
    anime_film=any(term in cat for term in ("filme de animacao","filme animado","filme de anime","anime movie"))
    anime_context=(cat in {"anime","desenho",""} or anime_film)
    queries=[]
    for q in [title]+aliases:
        for v in _search_variants(q):
            if normalizar_texto(v) not in {normalizar_texto(x) for x in queries}: queries.append(v)
    queries=queries[:3 if fast_mode else 5]
    all_results=[]
    for q in queries[:1 if fast_mode else 3]:
        # Caminho rápido: prioriza Jikan porque normalmente já traz capa, episódios,
        # status e ano em uma única chamada. Outras fontes entram apenas como fallback.
        arr=[]
        cached=cache_get(q)
        if cached is not None:
            arr=cached
            trace.append({"source":"Jikan","query":q,"status":"cache_hit","count":len(arr)})
        else:
            data=jikan_request("/anime",{"q":q,"limit":5 if fast_mode else 10})
            if data:
                for a in data.get("data",[]):
                    imgs=a.get("images") or {}; jpg=imgs.get("jpg") or {}; webp=imgs.get("webp") or {}; cover=(jpg.get("large_image_url") or webp.get("large_image_url") or jpg.get("image_url") or webp.get("image_url"))
                    arr.append({"id":a.get("mal_id"),"title":a.get("title"),"title_romaji":a.get("title"),"title_english":a.get("title_english"),"title_japanese":a.get("title_japanese"),"episodes":a.get("episodes"),"status":a.get("status"),"score":a.get("score"),"year":a.get("year"),"type":a.get("type"),"url":a.get("url"),"cover":cover,"images":imgs,"season":a.get("season"),"aired":a.get("aired"),"duration":a.get("duration"),"synopsis":a.get("synopsis"),"synopsis_pt":((a.get("synopsis") or "") if fast_mode else translate_synopsis(a.get("synopsis") or "")),"genres":[g.get("name") for g in (a.get("genres") or [])],"category":"Anime","source":"Jikan"})
                cache_put(q,arr)
            trace.append({"source":"Jikan","query":q,"status":"result" if arr else "no_result","count":len(arr)})
        all_results.extend(arr)
        if fast_mode and not arr:
            local_item={"id":"local:"+normalizar_texto(title).replace(' ','-'),"title":title,"title_english":"","title_japanese":"","episodes":None,"status":"","score":None,"year":None,"type":"TV","cover":"","images":{},"season":None,"aired":{},"duration":"","synopsis":"","synopsis_pt":"","genres":[],"category":category_hint or "Anime","source":"Reconhecimento local"}
            trace.append({"source":"Reconhecimento local","query":q,"status":"instant_fallback","count":1})
            all_results.append(local_item)
    # No caminho rápido para identificação de anime, não bloqueie o usuário esperando
    # TMDB/TVMaze; capas/dados de Jikan/AniList são suficientes para o primeiro resultado.
    # A classificação pode ser mista quando a imagem veio de uma tela Netflix.
    # Neste caso consultamos as fontes de anime e de cinema/séries sem presumir o tipo.
    if (cat in {"filme","serie","series","desenho","animacao / serie",""} or generic_media or anime_film) and not fast_mode:
        media_types=("movie",) if anime_film else (("movie","tv") if generic_media or cat in {"desenho","animacao / serie",""} else (("movie",) if cat=="filme" else ("tv",)))
        for q in queries[:2]:
            for mt in media_types:
                arr=tmdb_search(q,mt)
                trace.append({"source":"TMDB","query":q,"status":"result" if arr else ("not_configured" if not tmdb_configured() else "no_result"),"count":len(arr)})
                all_results.extend(arr)
            if not anime_film and cat not in {"filme"}:
                arr=tvmaze_search(q)
                trace.append({"source":"TVMaze","query":q,"status":"result" if arr else "no_result","count":len(arr)})
                all_results.extend(arr)
    # Fallback de pôster anime: Jikan pode reconhecer o título sem devolver imagem.
    # AniList e Kitsu são consultados também no caminho rápido quando a correspondência
    # principal não tem capa; ambos fornecem posters sem exigir token do usuário.
    def _item_cover_url(item):
        if str(item.get("cover") or "").strip():
            return str(item.get("cover")).strip()
        images=item.get("images") or {}
        if isinstance(images,dict):
            for kind in ("jpg","webp"):
                image=images.get(kind) or {}
                if isinstance(image,dict):
                    value=image.get("large_image_url") or image.get("image_url")
                    if value:
                        return str(value).strip()
            kitsu=images.get("kitsu") or {}
            if isinstance(kitsu,dict):
                for key in ("large","original","medium"):
                    if kitsu.get(key):
                        return str(kitsu[key]).strip()
        return ""

    def _score_for_query(item):
        return max([_title_match_score(title,item)]+[_title_match_score(alias,item) for alias in aliases])

    has_confident_poster=any(
        _item_cover_url(item) and _score_for_query(item)>=80
        for item in all_results
    )
    anime_sources={"jikan","anilist","kitsu"}
    has_anime_match=any(
        str(item.get("source") or "").lower() in anime_sources and _score_for_query(item)>=80
        for item in all_results
    )
    anime_context=anime_context or (generic_media and has_anime_match)
    if anime_context:
        poster_queries=queries[:1 if fast_mode else 2]
        providers=[
            ("AniList","anilist_search","anilist:")
        ]
        if not has_confident_poster:
            providers.append(("Kitsu","kitsu_search","kitsu:"))
        for source_name,lookup_name,cache_prefix in providers:
            lookup=globals().get(lookup_name)
            if not callable(lookup):
                trace.append({"source":source_name,"status":"unavailable","count":0})
                continue
            for poster_query in poster_queries:
                cache_key=cache_prefix+poster_query
                try:
                    provider_items=cache_get(cache_key)
                except Exception:
                    provider_items=None
                if provider_items is None:
                    try:
                        if lookup_name in ("anilist_search","kitsu_search"):
                            provider_items=lookup(poster_query,translate=not fast_mode)
                        else:
                            provider_items=lookup(poster_query)
                        cache_put(cache_key,provider_items or [])
                    except Exception as error:
                        trace.append({"source":source_name,"query":poster_query,"status":"error","count":0,"detail":str(error)[:160]})
                        continue
                accepted=0
                for raw_item in provider_items or []:
                    candidate=dict(raw_item)
                    candidate.setdefault("source",source_name)
                    candidate.setdefault("category","Anime")
                    score=_score_for_query(candidate)
                    if score<80:
                        continue
                    candidate["_match_score"]=round(score,2)
                    all_results.append(candidate)
                    accepted+=1
                trace.append({
                    "source":source_name,
                    "query":poster_query,
                    "status":"metadata_match" if accepted else "no_match",
                    "count":accepted
                })

    # Em buscas rápidas de série, TVMaze continua sendo um fallback gratuito de pôster.
    # Para filmes, TMDB só pode ser consultado quando um token estiver configurado.
    wants_series=(cat in {"serie","series","desenho",""} or generic_media)
    has_series_poster=any(
        _item_cover_url(item) and str(item.get("source") or "").lower() in {"tvmaze","tmdb"}
        and _score_for_query(item)>=80 for item in all_results
    )
    if fast_mode and wants_series and not has_series_poster:
        for poster_query in queries[:1]:
            try:
                series_items=tvmaze_search(poster_query,translate=not fast_mode)
                for candidate in series_items or []:
                    score=_score_for_query(candidate)
                    if score>=80 and _item_cover_url(candidate):
                        candidate["_match_score"]=round(score,2)
                        all_results.append(candidate)
                trace.append({"source":"TVMaze","query":poster_query,"status":"cover_fallback" if series_items else "no_result","count":len(series_items or [])})
            except Exception as error:
                trace.append({"source":"TVMaze","query":poster_query,"status":"error","count":0,"detail":str(error)[:160]})
        if tmdb_configured() and (cat in {"filme","serie","series",""} or generic_media or anime_film):
            media_types=("movie",) if anime_film else (("movie","tv") if generic_media or not cat or cat=="desenho" else (("movie",) if cat=="filme" else ("tv",)))
            for poster_query in queries[:1]:
                for media_type in media_types:
                    try:
                        media_items=tmdb_search(poster_query,media_type)
                        accepted=0
                        for candidate in media_items or []:
                            score=_score_for_query(candidate)
                            if score>=80 and _item_cover_url(candidate):
                                candidate["_match_score"]=round(score,2)
                                all_results.append(candidate);accepted+=1
                        trace.append({"source":"TMDB","query":poster_query,"status":"cover_fallback" if accepted else "no_cover_match","count":accepted})
                    except Exception as error:
                        trace.append({"source":"TMDB","query":poster_query,"status":"error","count":0,"detail":str(error)[:160]})

    # Ranking global, independente da ordem da fonte.
    ranked=[]; seen_titles=set()
    for item in all_results:
        score=_title_match_score(title,item)
        for a in aliases: score=max(score,_title_match_score(a,item))
        source=item.get("source") or ""
        # Jikan/MAL é a fonte principal quando a correspondência é equivalente;
        # AniList e Kitsu seguem como confirmação e fontes auxiliares.
        bonus={"Jikan":10,"AniList":8,"Kitsu":6,"TMDB":9,"TVMaze":5}.get(source,0)
        score+=bonus
        if cat in {"anime","desenho"} or anime_film:
            if str(source).lower() in {"jikan","anilist","kitsu"}: score+=7
        elif cat in {"filme","movie"}:
            if str(source).lower()=="tmdb": score+=12
        elif cat in {"serie","series","tv","animacao / serie"}:
            if str(source).lower() in {"tvmaze","tmdb"}: score+=10
        elif generic_media and str(source).lower() in {"tmdb","tvmaze"}:
            score+=4
        try:
            target_year=int(year_hint) if year_hint not in (None,"") else None
            candidate_year=int(item.get("year")) if item.get("year") not in (None,"") else None
            if target_year and candidate_year:
                score += 4 if target_year==candidate_year else (-3 if abs(target_year-candidate_year)>=5 else 0)
        except Exception:
            pass
        item["_match_score"]=round(score,2)
        try:
            if item.get("score") not in (None, ""):
                item["score"]=round(float(item["score"]),1)
        except (TypeError,ValueError):
            item["score"]=None
        key=(normalizar_texto(item.get("title") or ""),normalizar_texto(item.get("title_english") or ""),item.get("source"))
        if key in seen_titles: continue
        seen_titles.add(key)
        if score>=SEARCH_MIN_CONFIDENCE: ranked.append(item)
    ranked.sort(key=lambda x:(x.get("_match_score",0),bool(x.get("cover")),bool(x.get("episodes")),x.get("score") or 0),reverse=True)
    ranked=_merge_search_results(ranked)
    ranked.sort(key=lambda x:(x.get("_match_score",0),bool(x.get("cover")),bool(x.get("episodes")),x.get("score") or 0),reverse=True)
    official=[x for x in ranked if str(x.get("source") or "").lower() not in {"reconhecimento local","repertório local"}]
    if official:
        official_keys={key for item in official for key in _result_alias_keys(item)}
        ranked=[item for item in ranked if item in official or not any(key in official_keys for key in _result_alias_keys(item))]
    # Completa os dados da melhor correspondência TMDB usando o detalhe oficial
    # da obra; evita fazer uma chamada extra para cada resultado alternativo.
    if ranked and str(ranked[0].get("source") or "").lower()=="tmdb":
        best_item=ranked[0]
        raw_id=str(best_item.get("id") or "")
        kind="tv" if str(best_item.get("type") or "").lower() in {"série","serie","tv"} else "movie"
        if raw_id.startswith("tmdb:") and tmdb_configured():
            detail=_tmdb_request(kind+"/"+raw_id.split(":",1)[1],{"language":"pt-BR"})
            if isinstance(detail,dict):
                best_item["title_english"]=best_item.get("title_english") or detail.get("original_name") or detail.get("original_title") or ""
                best_item["release_date"]=detail.get("first_air_date") or detail.get("release_date") or best_item.get("release_date") or ""
                best_item["status"]=detail.get("status") or best_item.get("status") or ""
                best_item["year"]=int(best_item["release_date"][:4]) if str(best_item.get("release_date") or "")[:4].isdigit() else best_item.get("year")
                best_item["synopsis"]=detail.get("overview") or best_item.get("synopsis") or ""
                best_item["synopsis_pt"]=detail.get("overview") or best_item.get("synopsis_pt") or ""
                best_item["genres"]=[g.get("name") for g in (detail.get("genres") or []) if g.get("name")] or best_item.get("genres") or []
                if kind=="tv":
                    best_item["episodes"]=detail.get("number_of_episodes") or best_item.get("episodes")
                    best_item["total_seasons"]=detail.get("number_of_seasons") or best_item.get("total_seasons")
                    runtimes=detail.get("episode_run_time") or []
                    best_item["duration"]=(str(runtimes[0])+" min por episódio") if runtimes else best_item.get("duration") or ""
                    if any(normalizar_texto(g)=="animation" for g in best_item["genres"]):
                        best_item["category"]="Animação / Série"
                else:
                    runtime=detail.get("runtime")
                    best_item["duration"]=(str(runtime)+" min") if runtime else best_item.get("duration") or ""
                    if any(normalizar_texto(g)=="animation" for g in best_item["genres"]):
                        best_item["category"]="Filme de animação"
    # Traduz apenas a sinopse do melhor resultado no caminho rápido para evitar
    # várias traduções sequenciais dos candidatos e preservar a velocidade.
    if fast_mode and ranked:
        best_item=ranked[0]
        source_text=str(best_item.get("synopsis") or "").strip()
        current_pt=str(best_item.get("synopsis_pt") or "").strip()
        if source_text and (not current_pt or current_pt==source_text):
            translated=translate_synopsis(source_text)
            if translated and translated!=source_text:
                best_item["synopsis_pt"]=translated
    return ranked[:12], (ranked[0] if ranked else None)


def search_catalog_candidates(queries, platform=""):
    """Busca vários títulos OCR em paralelo para capturas Netflix/Crunchyroll."""
    import concurrent.futures
    clean=[]
    seen=set()
    for raw in list(queries or [])[:12]:
        value=limpar_linha(str(raw or "")).strip()
        key=normalizar_texto(value)
        if len(key)<3 or key in seen:
            continue
        seen.add(key)
        clean.append(value[:120])
    if not clean:
        return {"results":[],"matched_queries":[],"unmatched_queries":[],"errors":[],"processed":0}

    source=str(platform or "").strip().lower()
    category_hint="Anime" if source=="crunchyroll" else ("Filme/Série" if source=="netflix" else "")
    def lookup(query):
        trace=[]
        try:
            rows,best=smart_search_title(query, [], category_hint, trace, fast_mode=True)
            ranked=[]
            for item in rows or []:
                candidate=dict(item)
                if str(candidate.get("source") or "").strip().lower() in {"reconhecimento local","repertório local"}:
                    continue
                score=max(float(candidate.get("_match_score") or 0),float(_title_match_score(query,candidate) or 0))
                if score<62:
                    continue
                candidate["_match_score"]=round(score,2)
                candidate["_ocr_query"]=query
                ranked.append(candidate)
            if best and str(best.get("source") or "").strip().lower() not in {"reconhecimento local","repertório local"}:
                best_item=dict(best)
                best_score=max(float(best_item.get("_match_score") or 0),float(_title_match_score(query,best_item) or 0))
                if best_score>=62 and not any(
                    normalizar_texto(x.get("title") or "")==normalizar_texto(best_item.get("title") or "")
                    and str(x.get("source") or "")==str(best_item.get("source") or "")
                    for x in ranked
                ):
                    best_item["_match_score"]=round(best_score,2)
                    best_item["_ocr_query"]=query
                    ranked.append(best_item)
            ranked.sort(key=lambda x:float(x.get("_match_score") or 0),reverse=True)
            return query,ranked[:4],trace,""
        except Exception as error:
            return query,[],trace,str(error)[:180]

    indexed={}
    errors=[]
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(4,len(clean))) as pool:
        futures={pool.submit(lookup,query):query for query in clean}
        for future in concurrent.futures.as_completed(futures):
            query=futures[future]
            try:
                result_query,rows,trace,error=future.result()
                indexed[result_query]=rows
                if error:
                    errors.append({"query":query,"error":error})
            except Exception as error:
                indexed[query]=[]
                errors.append({"query":query,"error":str(error)[:180]})

    groups=[]
    matched=[]
    for query in clean:
        rows=indexed.get(query,[])
        if rows and max(float(row.get("_match_score") or 0) for row in rows)>=66:
            matched.append(query)
            groups.append(rows)
    merged=_merge_search_results(*groups)
    merged.sort(key=lambda x:float(x.get("_match_score") or 0),reverse=True)
    return {
        "results":merged[:24],
        "matched_queries":matched,
        "unmatched_queries":[query for query in clean if query not in matched],
        "errors":errors[:8],
        "processed":len(clean),
        "tmdb_configured":bool(tmdb_configured())
    }


def jikan_request(endpoint,params=None,tentativas=1):
    try:
        r=requests.get(JIKAN_URL+endpoint,params=params,headers={"User-Agent":USER_AGENT,"Accept":"application/json"},timeout=JIKAN_TIMEOUT)
        if r.status_code>=400:
            print(f"Jikan {r.status_code}: consulta encerrada sem repetir")
            return None
        return r.json()
    except Exception as e:
        print("Jikan indisponível:",e); return None

def anilist_search(name, translate=True):
    q='''query ($search:String){ Page(perPage:8){ media(search:$search,type:ANIME){ id title{romaji english native} genres episodes status averageScore format season seasonYear duration description siteUrl coverImage{large} startDate{year month day} endDate{year month day} } } }'''
    try:
        r=requests.post(ANILIST_URL,json={"query":q,"variables":{"search":name}},headers={"Content-Type":"application/json","User-Agent":USER_AGENT},timeout=ANILIST_TIMEOUT)
        if not r.ok:return []
        out=[]
        for a in r.json().get("data",{}).get("Page",{}).get("media",[]):
            t=a.get("title") or {}; cover=(a.get("coverImage") or {}).get("large")
            out.append({"id":a.get("id"),"title":t.get("romaji") or t.get("english") or t.get("native"),"title_romaji":t.get("romaji") or "","title_english":t.get("english"),"title_japanese":t.get("native"),"release_date":"-".join(str(v).zfill(2) for v in [(a.get("startDate") or {}).get("year"),(a.get("startDate") or {}).get("month"),(a.get("startDate") or {}).get("day")] if v),"episodes":a.get("episodes"),"status":a.get("status"),"score":(a.get("averageScore")/10 if a.get("averageScore") else None),"year":a.get("seasonYear") or (a.get("startDate") or {}).get("year"),"type":a.get("format"),"season":a.get("season"),"duration":(str(a.get("duration"))+" min por episódio") if a.get("duration") else "","url":a.get("siteUrl"),"cover":cover,"images":{"jpg":{"large_image_url":cover,"image_url":cover}} if cover else {},"synopsis":re.sub(r"<[^>]+>","",a.get("description") or ""),"synopsis_pt":(translate_synopsis(re.sub(r"<[^>]+>","",a.get("description") or "")) if translate else re.sub(r"<[^>]+>","",a.get("description") or "")),"genres":a.get("genres") or [],"category":"Anime","source":"AniList"})
        return out
    except Exception as e: print("AniList indisponível:",e); return []

# Informações de próximas temporadas verificadas externamente.
# Wistoria Season 3 foi oficialmente anunciada em 28/06/2026,
# mas a data de estreia ainda não foi anunciada.
KNOWN_UPCOMING = {
    "wistoria": {
        "season": 3,
        "title": "Wistoria: Wand and Sword",
        "status": "Produção confirmada",
        "release_date": None,
        "release_text": "Data de estreia ainda não anunciada",
        "announcement_date": "28/06/2026",
        "source_url": "https://wistoria-anime.com/news/610/"
    }
}

def upcoming_info(query):
    nq=normalizar_texto(query)
    # Só exibe um aviso quando a consulta realmente identifica a obra.
    if len(nq)<4:
        return None
    for key, info in KNOWN_UPCOMING.items():
        title=normalizar_texto(info.get("title") or "")
        if nq==key or key in nq or nq==title or (len(nq)>=8 and nq in title):
            return info
    return None



SEARCH_STOPWORDS = {
    "a","o","as","os","um","uma","uns","umas","e",
    "de","da","do","das","dos","em","no","na","nos","nas",
    "por","para","com","que","se","the"
}


def _fold_text(text):
    text = str(text or "")
    text = unicodedata.normalize("NFKD", text)
    return "".join(c for c in text if not unicodedata.combining(c))


def _title_tokens(text):
    return [t for t in re.findall(r"[a-z0-9]+", _fold_text(normalizar_texto(text))) if t]


def _search_variants(query):
    q = limpar_linha(str(query or ""))
    # OCR costuma colar palavras que originalmente estavam separadas (DragonBall, JujutsuKaisen).
    camel = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", q)
    if camel != q:
        q = camel
    if not q:
        return []
    variants = []
    def add(v):
        v = limpar_linha(v)
        if not v:
            return
        key = normalizar_texto(v)
        if key and key not in {normalizar_texto(x) for x in variants}:
            variants.append(v)

    add(q)
    # Remove lixo no começo/fim e palavras funcionais isoladas que o OCR costuma capturar.
    toks = q.split()
    while toks and normalizar_texto(toks[0]) in SEARCH_STOPWORDS:
        toks.pop(0)
    while len(toks) > 1 and normalizar_texto(toks[-1]) in SEARCH_STOPWORDS:
        toks.pop()
    if toks:
        add(" ".join(toks))
    # Para OCR truncado de duas ou três palavras, tenta o núcleo esquerdo.
    if len(toks) >= 2:
        add(" ".join(toks[:2]))
        # OCR às vezes inverte a ordem de duas palavras grandes.
        if len(toks) == 2:
            add(" ".join(reversed(toks)))
    if len(toks) >= 3:
        add(" ".join(toks[:3]))
        # Logos e capas podem fazer o OCR trocar a ordem de palavras adjacentes.
        # Testamos trocas locais sem gerar permutações explosivas.
        for i in range(min(len(toks) - 1, 6)):
            swapped=list(toks)
            swapped[i], swapped[i+1] = swapped[i+1], swapped[i]
            add(" ".join(swapped))
        # Duas rotações comuns quando o OCR junta a linha em ordem estranha.
        add(" ".join(toks[1:] + toks[:1]))
        add(" ".join(toks[-1:] + toks[:-1]))
    return variants[:10]


def _title_match_score(query, item):
    qn = normalizar_texto(query)
    qf = _fold_text(qn)
    qt = _title_tokens(query)
    if not qt:
        return -100

    aliases = []
    for key in ("title", "title_english", "title_japanese", "name"):
        val = item.get(key)
        if val:
            aliases.append(str(val))
    if not aliases:
        return -100

    best = -100
    qcompact = re.sub(r"[^a-z0-9]", "", qf)
    for alias in aliases:
        an = normalizar_texto(alias)
        af = _fold_text(an)
        at = _title_tokens(alias)
        acompact = re.sub(r"[^a-z0-9]", "", af)
        if not at:
            continue
        score = 0.0

        if qn == an or qf == af:
            score = 100.0
        elif acompact == qcompact:
            score = 98.0
        elif len(at) <= len(qt) and at and all(t in qt for t in at):
            # O título pode estar correto mesmo quando o OCR acrescentou lixo:
            # "Sword Art Online ia AS My" -> "Sword Art Online".
            pos=[]; start=0
            for tok in at:
                try: i=qt.index(tok,start); pos.append(i); start=i+1
                except ValueError: pos=[]; break
            if pos and pos == list(range(pos[0], pos[0]+len(at))):
                score = 92.0
            else:
                score = 84.0
        elif qn in an or qf in af:
            score = 82.0
        elif len(qcompact) >= 4 and acompact.startswith(qcompact):
            score = 78.0
        else:
            common = set(qt) & set(at)
            overlap = len(common) / max(1, len(set(qt)))
            ordered = all(t in at for t in qt)
            score = 28.0 + overlap * 48.0 + (10 if ordered else 0)

        # Similaridade de edição ajuda bastante em OCR quebrado.
        from difflib import SequenceMatcher
        ratio = SequenceMatcher(None, qcompact, acompact).ratio()
        score = max(score, ratio * 78.0)
        if ratio >= 0.92:
            score = max(score, 88.0)
        elif ratio >= 0.84:
            score = max(score, 80.0)

        # Consulta de uma palavra precisa bater no início de algum token;
        # isso evita "Arte" virar "A Teacher" ou "A Confession" por acidente.
        if len(qt) == 1:
            token = qt[0]
            if qcompact == acompact:
                score = max(score, 98.0)
            elif token in at:
                score = max(score, 96.0)
            elif any(t.startswith(token) for t in at):
                score = max(score, 74.0)
            elif ratio >= 0.84:
                score = max(score, 82.0)
            elif token not in " ".join(at):
                score -= 25
        # Penaliza candidatos que acrescentam palavras estranhas quando a consulta
        # já parece um título curto e preciso.
        if len(qt) <= 2 and len(at) >= 4 and not (qn in an or qf in af):
            score -= 8
        best = max(best, score)
    return round(best, 2)


def _decorate_and_filter(results, query, category=None):
    clean = []
    seen = set()
    for item in results or []:
        if not item:
            continue
        score = _title_match_score(query, item)
        item["_match_score"] = score
        if category and not item.get("category"):
            item["category"] = category
        key = (item.get("id"), normalizar_texto(item.get("title") or item.get("name") or ""), item.get("source"))
        if key in seen:
            continue
        seen.add(key)
        # Não deixar busca fuzzy genérica trazer "qualquer coisa".
        if score >= 48 or score >= 70 and len(_title_tokens(query)) == 1:
            clean.append(item)
    clean.sort(key=lambda x: (x.get("_match_score",0), bool(x.get("episodes")), x.get("score") or 0), reverse=True)
    return clean


def tvmaze_search(query, translate=True):
    try:
        r = requests.get("https://api.tvmaze.com/search/shows", params={"q":query}, timeout=7, headers={"User-Agent":USER_AGENT})
        if not r.ok:
            return []
        out=[]
        for row in r.json()[:8]:
            show=row.get("show") or {}
            image=show.get("image") or {}
            out.append({
                "id": show.get("id"),
                "title": show.get("name"),
                "title_english": show.get("name"),
                "title_japanese": None,
                "episodes": None,
                "status": show.get("status") or "",
                "score": show.get("rating",{}).get("average"),
                "year": (show.get("premiered") or "")[:4] or None,
                "type": "SERIES",
                "url": show.get("url"),
                "cover": image.get("original") or image.get("medium") or "",
                "images": {"tvmaze": image},
                "season": None,
                "aired": {},
                "duration": f"{show.get('runtime')} min" if show.get('runtime') else "",
                "synopsis": re.sub(r"<[^>]+>","",show.get("summary") or ""),
                "synopsis_pt": (translate_synopsis(re.sub(r"<[^>]+>","",show.get("summary") or "")) if translate else re.sub(r"<[^>]+>","",show.get("summary") or "")),
                "genres": show.get("genres") or [],
                "category": "Série",
                "source": "TVMaze"
            })
        return out
    except Exception as e:
        print("TVMaze indisponível:", e)
        return []


def wikidata_search(query):
    try:
        r=requests.get("https://www.wikidata.org/w/api.php", params={
            "action":"wbsearchentities","search":query,"language":"en","uselang":"en","format":"json","limit":8
        }, timeout=7, headers={"User-Agent":USER_AGENT})
        if not r.ok:
            return []
        out=[]
        for item in r.json().get("search",[]):
            label=item.get("label") or ""
            desc=item.get("description") or ""
            # Só usa como fallback de descoberta, sem inventar episódios ou nota.
            out.append({
                "id": item.get("id"),
                "title": label,
                "title_english": label,
                "title_japanese": None,
                "episodes": None,
                "status": "",
                "score": None,
                "year": None,
                "type": "DISCOVERY",
                "url": f"https://www.wikidata.org/wiki/{item.get('id')}" if item.get("id") else "",
                "cover": "",
                "images": {},
                "season": None,
                "aired": {},
                "duration": "",
                "synopsis": desc,
                "synopsis_pt": translate_synopsis(desc),
                "genres": [],
                "category": "Descoberta",
                "source": "Wikidata"
            })
        return out
    except Exception as e:
        print("Wikidata indisponível:",e)
        return []



def _trace_entry(trace, source, query, outcome, count=0, detail=""):
    if trace is None:
        return
    trace.append({
        "source": str(source),
        "query": str(query),
        "outcome": str(outcome),
        "count": int(count or 0),
        "detail": str(detail or "")[:240]
    })


def search_anime(name, diagnostics=None):
    name=str(name).strip()
    if not name:
        return []
    trace=diagnostics if diagnostics is not None else []
    canonical=canonical_title_from_text(name) or name
    variants=_search_variants(canonical)

    # Aliases seguros para títulos conhecidos.
    if canonical == "Fire Force":
        variants += ["Fire Force","Enen no Shouboutai"]
    elif canonical == "Tsue to Tsurugi no Wistoria":
        variants += ["Tsue to Tsurugi no Wistoria","Wistoria: Wand and Sword","Wistoria"]
    variants=list(dict.fromkeys(variants))[:3]

    merged=[]; seen=set()
    def collect(items, source=None):
        added=0
        for item in items or []:
            item=dict(item)
            if source and not item.get("source"):
                item["source"]=source
            key=(item.get("id"),normalizar_texto(item.get("title") or item.get("name") or ""),item.get("source"))
            if key in seen:
                continue
            seen.add(key); merged.append(item); added+=1
        return added

    for q in variants:
        cached=cache_get(q)
        if cached is not None:
            added=collect(cached)
            _trace_entry(trace,"Cache/Jikan",q,"cache_hit",added)
        else:
            data=jikan_request("/anime",{"q":q,"limit":10})
            arr=[]
            if data:
                for a in data.get("data",[]):
                    imgs=a.get("images") or {}; jpg=imgs.get("jpg") or {}; webp=imgs.get("webp") or {}
                    cover=(jpg.get("large_image_url") or webp.get("large_image_url") or jpg.get("image_url") or webp.get("image_url"))
                    arr.append({"id":a.get("mal_id"),"title":a.get("title"),"title_romaji":a.get("title"),"title_english":a.get("title_english"),"title_japanese":a.get("title_japanese"),"episodes":a.get("episodes"),"status":a.get("status"),"score":a.get("score"),"year":a.get("year"),"type":a.get("type"),"url":a.get("url"),"cover":cover,"images":imgs,"season":a.get("season"),"aired":a.get("aired"),"duration":a.get("duration"),"synopsis":a.get("synopsis"),"synopsis_pt":translate_synopsis(a.get("synopsis") or ""),"genres":[g.get("name") for g in (a.get("genres") or [])],"category":"Anime","source":"Jikan"})
            cache_put(q,arr); added=collect(arr)
            _trace_entry(trace,"Jikan",q,"result" if added else "no_result",added)
        if _decorate_and_filter(merged,q,"Anime"):
            break

    ranked=[]; seen_rank=set()
    for item in merged:
        scores=[_title_match_score(q,item) for q in variants]
        best_score=max(scores) if scores else -100
        item["_match_score"]=best_score
        key=(item.get("id"),normalizar_texto(item.get("title") or item.get("name") or ""),item.get("source"))
        if key in seen_rank or best_score < 48:
            continue
        seen_rank.add(key); ranked.append(item)
    ranked.sort(key=lambda x:(x.get("_match_score",0),bool(x.get("episodes")),x.get("score") or 0),reverse=True)

    if not ranked:
        for q in variants[:2]:
            cached=cache_get("anilist:"+q)
            if cached is not None:
                arr=cached; _trace_entry(trace,"Cache/AniList",q,"cache_hit",len(arr))
            else:
                arr=anilist_search(q); cache_put("anilist:"+q,arr)
                _trace_entry(trace,"AniList",q,"result" if arr else "no_result",len(arr))
            for item in arr:
                item["category"]="Anime"; item["source"]="AniList"
            collect(arr)
            ranked=_decorate_and_filter(merged,canonical,"Anime")
            if ranked: break

    # Terceiro catálogo de anime sem chave. Aproveita títulos alternativos que
    # podem não existir no Jikan/AniList antes de tentar localizar uma série.
    if not ranked:
        for q in variants[:2]:
            arr=kitsu_search(q)
            _trace_entry(trace,"Kitsu",q,"result" if arr else "no_result",len(arr))
            for item in arr:
                item["category"]="Anime"; item["source"]="Kitsu"
            collect(arr)
            ranked=_decorate_and_filter(merged,canonical,"Anime")
            if ranked: break

    if not ranked:
        for q in variants[:2]:
            arr=tvmaze_search(q)
            _trace_entry(trace,"TVMaze",q,"result" if arr else "no_result",len(arr))
            ranked=_decorate_and_filter(arr,canonical,"Série")
            if ranked:
                collect(ranked)
                break

    if not ranked:
        for q in variants[:2]:
            arr=wikidata_search(q)
            _trace_entry(trace,"Wikidata",q,"result" if arr else "no_result",len(arr))
            ranked=_decorate_and_filter(arr,canonical,"Descoberta")
            if ranked:
                collect(ranked)
                break

    if ranked:
        best=ranked[0].get("_match_score",0)
        ranked=[x for x in ranked if x.get("_match_score",0)>=max(58,best-24)]
        return ranked[:10]

    if canonical in {"Fire Force","Tsue to Tsurugi no Wistoria"}:
        _trace_entry(trace,"Reconhecimento local",canonical,"known_local",1)
        known={
            "Fire Force":{"id":None,"title":"Fire Force","title_english":"Fire Force","episodes":None,"status":"UNKNOWN","score":None,"year":None,"type":"TV","season":None,"cover":"","genres":["Action","Fantasy","Supernatural"],"synopsis":"","synopsis_pt":"","category":"Anime","source":"Reconhecimento local"},
            "Tsue to Tsurugi no Wistoria":{"id":None,"title":"Tsue to Tsurugi no Wistoria","title_english":"Wistoria: Wand and Sword","episodes":None,"status":"UNKNOWN","score":None,"year":None,"type":"TV","season":None,"cover":"","genres":["Action","Adventure","Fantasy"],"synopsis":"","synopsis_pt":"","category":"Anime","source":"Reconhecimento local"}
        }
        return [known[canonical]]
    return []

# ============================================================
# INFORMAÇÕES COMPLETAS
# ============================================================

def anime_info(anime_id):
    """Retorna detalhes do cache antes de tentar uma nova chamada externa."""
    if not str(anime_id).isdigit():
        return {"error": "ID inválido."}

    cached = cache_get("id:" + str(anime_id))
    if cached:
        return cached

    data = jikan_request(f"/anime/{anime_id}")
    if not data:
        return {
            "error": "Detalhes temporariamente indisponíveis.",
            "temporary": True,
            "id": int(anime_id)
        }

    anime = data.get("data", {})
    resultado = {
        "id": anime.get("mal_id"),
        "title": anime.get("title"),
        "title_english": anime.get("title_english"),
        "title_japanese": anime.get("title_japanese"),
        "episodes": anime.get("episodes"),
        "status": anime.get("status"),
        "score": anime.get("score"),
        "type": anime.get("type"),
        "year": anime.get("year"),
        "season": anime.get("season"),
        "aired": anime.get("aired"),
        "duration": anime.get("duration"),
        "synopsis": anime.get("synopsis"),
        "synopsis_pt": translate_synopsis(anime.get("synopsis") or ""),
        "url": anime.get("url"),
        "images": anime.get("images"),
        "cover": ((anime.get("images") or {}).get("jpg") or {}).get("large_image_url") or (((anime.get("images") or {}).get("webp") or {}).get("large_image_url")) or (((anime.get("images") or {}).get("jpg") or {}).get("image_url")) or (((anime.get("images") or {}).get("webp") or {}).get("image_url")),
        "genres": [g.get("name") for g in anime.get("genres", [])],
        "studios": [s.get("name") for s in anime.get("studios", [])]
    }
    cache_put("id:" + str(anime_id), resultado)
    return resultado


# ============================================================
# HANDLER
# ============================================================


def image_capture_datetime(body):
    try:
        img=Image.open(BytesIO(body))
        exif=img.getexif()
        for tag in (36867, 306):
            val=exif.get(tag) if exif else None
            if val:
                text=str(val).strip()
                if re.match(r"^\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}$",text):
                    return text.replace(":","-",2)[:10]
    except Exception:
        pass
    return ""

class Handler(
    BaseHTTPRequestHandler
):

    server_version = "CimeDosMundos/4.27 VISION ULTIMATE"


    def log_message(
        self,
        format,
        *args
    ):

        print(
            f"[{datetime.now().strftime('%H:%M:%S')}] "
            + format % args
        )


    # ========================================================
    # JSON
    # ========================================================

    def send_json(
        self,
        data,
        status=200
    ):

        raw = json.dumps(
            data,
            ensure_ascii=False
        ).encode(
            "utf-8"
        )

        self.send_response(
            status
        )

        self.send_header(
            "Content-Type",
            "application/json; charset=utf-8"
        )

        self.send_header(
            "Cache-Control",
            "no-cache"
        )

        self.send_header(
            "Content-Length",
            str(len(raw))
        )

        self.end_headers()

        self.wfile.write(
            raw
        )


    # ========================================================
    # ARQUIVOS
    # ========================================================

    def send_file(
        self,
        path,
        content_type
    ):
        """Serve arquivos estáticos com cache em memória, ETag e gzip.
        O conteúdo é recarregado somente quando mtime/tamanho mudam.
        Isso reduz I/O e tráfego em PCs e celulares na rede local.
        """
        try:
            import gzip
            import threading
            fp = os.path.abspath(path)
            st = os.stat(fp)
            key = (fp, int(st.st_mtime_ns), int(st.st_size))
            cache = globals().setdefault('_STATIC_SEND_CACHE', {})
            lock = globals().setdefault('_STATIC_SEND_CACHE_LOCK', threading.RLock())
            with lock:
                entry = cache.get(key)
                if entry is None:
                    with open(fp, 'rb') as f:
                        raw = f.read()
                    etag = f'"{st.st_mtime_ns:x}-{st.st_size:x}"'
                    gz = gzip.compress(raw, compresslevel=6, mtime=0) if len(raw) >= 1024 else b''
                    entry = {'raw': raw, 'gzip': gz, 'etag': etag, 'mtime': st.st_mtime}
                    # Mantém somente os últimos 12 recursos para não crescer sem limite.
                    cache[key] = entry
                    while len(cache) > 12:
                        cache.pop(next(iter(cache)))

            inm = self.headers.get('If-None-Match', '')
            if inm and inm == entry['etag']:
                self.send_response(304)
                self.send_header('ETag', entry['etag'])
                self.send_header('Cache-Control', 'public, max-age=31536000, immutable' if content_type in ('image/png','image/svg+xml') else 'no-cache, private')
                self.send_header('Last-Modified', formatdate(entry['mtime'], usegmt=True))
                self.send_header('Vary', 'Accept-Encoding')
                self.end_headers()
                return

            accept = (self.headers.get('Accept-Encoding') or '').lower()
            compressible = str(content_type).startswith(('text/','application/json','application/javascript','application/manifest+json','image/svg+xml'))
            use_gzip = bool(entry['gzip']) and compressible and 'gzip' in accept and 'Range' not in self.headers
            body = entry['gzip'] if use_gzip else entry['raw']

            self.send_response(200)
            self.send_header('Content-Type', content_type)
            self.send_header('Content-Length', str(len(body)))
            self.send_header('ETag', entry['etag'])
            self.send_header('Last-Modified', formatdate(entry['mtime'], usegmt=True))
            self.send_header('Cache-Control', 'public, max-age=31536000, immutable' if content_type in ('image/png','image/svg+xml') else 'no-cache, private')
            self.send_header('Vary', 'Accept-Encoding')
            if use_gzip:
                self.send_header('Content-Encoding', 'gzip')
            self.end_headers()
            self.wfile.write(body)

        except FileNotFoundError:
            self.send_json({'error':'Arquivo não encontrado.'},404)
        except Exception as e:
            self.send_json({'error':str(e)},500)


    # ========================================================
    # GET
    # ========================================================

    def do_GET(self):

        parsed = urlparse(
            self.path
        )

        path = unquote(
            parsed.path
        )

        # ----------------------------------------------------
        # PÁGINA
        # ----------------------------------------------------

        if path == "/":

            return self.send_file(
                os.path.join(
                    BASE,
                    "index.html"
                ),
                "text/html; charset=utf-8"
            )

        # ----------------------------------------------------
        # STATUS
        # ----------------------------------------------------

        if path == "/api/vision/status":
            openai_ready=vision_configured()
            gemini_ready=gemini_vision_configured()
            providers=[]
            if openai_ready: providers.append("OpenAI Vision")
            if gemini_ready: providers.append("Gemini Vision")
            return self.send_json({
                "configured":bool(providers),
                "openai_configured":openai_ready,
                "gemini_configured":gemini_ready,
                "vision_model":OPENAI_VISION_MODEL if openai_ready else (GEMINI_VISION_MODEL if gemini_ready else ""),
                "research_model":OPENAI_RESEARCH_MODEL if openai_ready else "",
                "provider":" + ".join(providers) if providers else "OCR Tesseract.js no navegador",
                "server_ocr_available":bool(TESSERACT_AVAILABLE),
                "browser_ocr_fallback":True,
                "cache":True
            })

        if path == "/api/status":

            return self.send_json({

                "online":
                    True,

                "name":
                    "Cime dos Mundos",

                "version":
                    "5.0 BETA SMART VISION",

                "ocr":
                    True,

                "jikan":
                    True,

                "database":
                    os.path.exists(DB),

                "time":
                    datetime.now().isoformat(
                        timespec="seconds"
                    )
            })

        # ----------------------------------------------------
        # BIBLIOTECA
        # ----------------------------------------------------

        if path == "/api/titles":

            return self.send_json(
                all_titles()
            )

        if path == "/api/stats":
            return self.send_json(library_stats())

        if path == "/api/watch-rate":
            return self.send_json(automatic_watch_rate())

        if path == "/api/recent":
            conn = db()
            rows = conn.execute("SELECT * FROM titles WHERE last_watched_at != '' ORDER BY last_watched_at DESC LIMIT 8").fetchall()
            conn.close()
            return self.send_json([dict(r) for r in rows])

        if path.startswith("/api/history/"):
            ident=path.split("/")[-1]
            if not ident.isdigit():
                return self.send_json({"error":"ID inválido."},400)
            return self.send_json(title_history(int(ident)))

        if path == "/api/backup":
            try:
                memory=io.BytesIO()
                cover_manifest=[]
                asset_paths={}
                budget={"remote_bytes":0,"local_bytes":0,"count":0}
                allowed_cover_hosts={
                    "image.tmdb.org","cdn.myanimelist.net","s4.anilist.co",
                    "media.kitsu.io","static.tvmaze.com","artworks.thetvdb.com",
                    "images.justwatch.com","m.media-amazon.com",
                    "images-na.ssl-images-amazon.com","static.wikia.nocookie.net",
                    "img1.ak.crunchyroll.com"
                }

                def optimize_backup_image(raw_image):
                    try:
                        image=ImageOps.exif_transpose(Image.open(BytesIO(raw_image))).convert("RGB")
                        image.thumbnail((450,675),Image.Resampling.LANCZOS)
                        out=BytesIO()
                        image.save(out,"JPEG",quality=68,optimize=True,progressive=True)
                        return out.getvalue()
                    except Exception:
                        return b""

                def reserve_cover(raw_image,title_id,label,identity,kind):
                    if identity in asset_paths:
                        return asset_paths[identity]
                    optimized=optimize_backup_image(raw_image)
                    if not optimized:
                        return ""
                    max_remote=2_800_000
                    max_local=500_000
                    key="remote_bytes" if kind=="remote" else "local_bytes"
                    limit=max_remote if kind=="remote" else max_local
                    if budget["count"]>=400 or budget[key]+len(optimized)>limit:
                        return ""
                    digest=hashlib.sha256(str(identity).encode("utf-8")).hexdigest()[:10]
                    safe_label=re.sub(r"[^a-z0-9_-]","_",str(label).lower())
                    archive_path=f"covers/{int(title_id)}_{safe_label}_{digest}.jpg"
                    asset_paths[identity]=archive_path
                    budget[key]+=len(optimized)
                    budget["count"]+=1
                    return (archive_path,optimized)

                def bundle_remote_cover(url,title_id,label):
                    url=str(url or "").strip()
                    if not url:
                        return ""
                    identity="url:"+url
                    if identity in asset_paths:
                        return asset_paths[identity]
                    try:
                        parsed=urlparse(url)
                        host=(parsed.hostname or "").lower()
                        if parsed.scheme!="https" or not any(host==h or host.endswith("."+h) for h in allowed_cover_hosts):
                            return ""
                        if budget["remote_bytes"]>=2_800_000:
                            return ""
                        response=requests.get(url,headers={"User-Agent":USER_AGENT,"Accept":"image/*"},timeout=(3,10),stream=True,allow_redirects=True)
                        final=urlparse(response.url)
                        final_host=(final.hostname or "").lower()
                        if not response.ok or final.scheme!="https" or not any(final_host==h or final_host.endswith("."+h) for h in allowed_cover_hosts):
                            response.close()
                            return ""
                        content_type=str(response.headers.get("Content-Type","")).split(";",1)[0].strip().lower()
                        if not content_type.startswith("image/"):
                            response.close()
                            return ""
                        chunks=[]; size=0
                        for chunk in response.iter_content(64*1024):
                            if not chunk:
                                continue
                            size+=len(chunk)
                            if size>5*1024*1024:
                                response.close()
                                return ""
                            chunks.append(chunk)
                        response.close()
                        raw_image=b"".join(chunks)
                        if not raw_image:
                            return ""
                        return reserve_cover(raw_image,title_id,label,identity,"remote")
                    except Exception as exc:
                        print("Backup capa remota ignorada:",str(exc)[:160])
                        return ""

                def bundle_local_cover(path,title_id,label):
                    path=str(path or "").strip()
                    if not path.startswith("/media/"):
                        return ""
                    identity="local:"+path
                    if identity in asset_paths:
                        return asset_paths[identity]
                    try:
                        source=_media_path(path)
                        if not source or not source.exists() or not source.is_file():
                            return ""
                        if source.stat().st_size>15*1024*1024:
                            return ""
                        return reserve_cover(source.read_bytes(),title_id,label,identity,"local")
                    except Exception as exc:
                        print("Backup capa local ignorada:",str(exc)[:160])
                        return ""

                def write_cover(z,value):
                    if isinstance(value,tuple):
                        z.writestr(value[0],value[1],compress_type=zipfile.ZIP_STORED)
                        return value[0]
                    return value if isinstance(value,str) else ""

                with zipfile.ZipFile(memory,"w",zipfile.ZIP_DEFLATED,compresslevel=8) as z:
                    conn=db()
                    titles=all_titles()
                    export={
                        "version":"5.0 BETA SMART VISION",
                        "created_at":datetime.now().isoformat(timespec="seconds"),
                        "titles":titles,
                        "watch_history":[dict(r) for r in conn.execute("SELECT * FROM watch_history ORDER BY watched_at DESC").fetchall()],
                        "imported_history":[dict(r) for r in conn.execute("SELECT * FROM imported_history ORDER BY created_at DESC").fetchall()]
                    }
                    conn.close()

                    for item in titles:
                        title_id=item.get("id") or 0
                        mapping={"main":"","seasons":{},"local_photos":[]}
                        main=item.get("cover") or ""
                        main_asset=bundle_local_cover(main,title_id,"main") if str(main).startswith("/media/") else bundle_remote_cover(main,title_id,"main")
                        mapping["main"]=write_cover(z,main_asset)

                        try:
                            seasons=json.loads(item.get("seasons_json") or "[]")
                        except Exception:
                            seasons=[]
                        for season in (seasons if isinstance(seasons,list) else []):
                            if not isinstance(season,dict):
                                continue
                            n=int(season.get("season") or 1)
                            cover_url=season.get("cover") or ""
                            season_asset=bundle_local_cover(cover_url,title_id,f"season_{n}") if str(cover_url).startswith("/media/") else bundle_remote_cover(cover_url,title_id,f"season_{n}")
                            saved=write_cover(z,season_asset)
                            if saved:
                                mapping["seasons"][str(n)]=saved

                        for photo in _safe_local_photo_paths(item.get("local_cover_photos")):
                            n=photo.get("season")
                            local_asset=bundle_local_cover(photo.get("path"),title_id,f"local_s{n or 0}")
                            saved=write_cover(z,local_asset)
                            if saved:
                                mapping["local_photos"].append({"season":n,"file":saved})

                        item["cover_files"]=mapping
                        if mapping["main"] or mapping["seasons"] or mapping["local_photos"]:
                            cover_manifest.append({"title_id":title_id,"title":item.get("name") or "","files":mapping})

                    z.writestr("library.json",json.dumps(export,ensure_ascii=False,separators=(",",":")))
                    z.writestr("cover_manifest.json",json.dumps(cover_manifest,ensure_ascii=False,indent=2))
                    readme=("Cime dos Mundos 5.0 - backup da biblioteca com capas\n"
                            "Inclui library.json (títulos, progresso, notas, histórico de episódios e histórico importado), "
                            "cover_manifest.json e imagens otimizadas em covers/.\n"
                            "As capas originais continuam identificadas pelos endereços/caminhos no library.json; "
                            "cover_files aponta para as imagens incluídas neste ZIP.\n"
                            "Para manter o download compatível com a hospedagem, as capas incluídas são redimensionadas "
                            "e compactadas. Capas que não couberam no limite ou não puderam ser acessadas permanecem "
                            "referenciadas pelo endereço original.\n"
                            f"Imagens incluídas: {budget['count']} · remotas: {budget['remote_bytes']} bytes · locais: {budget['local_bytes']} bytes.\n")
                    z.writestr("LEIA-ME-BACKUP.txt",readme)

                raw=memory.getvalue()
                if len(raw)>4_300_000:
                    return self.send_json({"error":"O backup ficou grande demais para um único download. Reduza a quantidade de imagens locais e tente novamente."},413)
                self.send_response(200)
                self.send_header("Content-Type","application/zip")
                self.send_header("Content-Disposition",'attachment; filename="CimeDosMundos_Backup_5.0_com_capas.zip"')
                self.send_header("Content-Length",str(len(raw)))
                self.send_header("Cache-Control","no-store")
                self.end_headers()
                self.wfile.write(raw)
                return
            except Exception as e:
                return self.send_json({"error":"Não foi possível gerar o backup com capas: "+str(e)},500)

        if path == "/api/export":
            conn=db()
            payload={"version":"5.0 BETA SMART VISION","exported_at":datetime.now().isoformat(timespec="seconds"),"titles":all_titles()}
            payload["watch_history"]=[dict(r) for r in conn.execute("SELECT * FROM watch_history ORDER BY watched_at DESC").fetchall()]
            conn.close()
            return self.send_json(payload)

        # ----------------------------------------------------
        # BUSCA DE ANIME
        # ----------------------------------------------------

        if path == "/api/anime/catalog-batch":
            try:
                qs=parse_qs(parsed.query)
                platform=str((qs.get("platform") or [""])[0] or "").strip().lower()
                if platform not in ("netflix","crunchyroll"):
                    return self.send_json({"error":"Plataforma de catálogo inválida."},400)
                queries=qs.get("q") or []
                if not queries:
                    return self.send_json({"error":"Nenhum título foi enviado para consulta."},400)
                result=search_catalog_candidates(queries,platform)
                result["platform"]=platform
                result["success"]=True
                return self.send_json(result)
            except Exception as error:
                return self.send_json({"success":False,"error":"A busca agrupada no catálogo falhou.","detail":str(error)[:180]},500)

        if path == "/api/anime/search":
            query=parse_qs(parsed.query).get("q",[""])[0].strip()
            if not query:return self.send_json({"error":"Informe o título."},400)
            compact=re.sub(r"[^a-z0-9]","",normalizar_texto(query))
            if len(compact)<3:
                return self.send_json({"query":query,"detected_title":"","candidates":[],"attempts":[],"results":[],"upcoming":None,"ai_research":None,"diagnostics":{"attempted_sources":[],"steps":[{"source":"Busca","query":query,"status":"query_too_short","count":0,"detail":"Digite pelo menos 3 letras para pesquisar."}],"matched_source":None,"matched_score":None,"outcome":"query_too_short"}})
            diagnostics=[]
            candidatos=clean_anime_candidates(query) or [query]
            principal=canonical_title_from_text(query) or candidatos[0]
            deep=parse_qs(parsed.query).get("deep",["0"])[0]=="1"
            # A biblioteca e os nomes originais importados da Netflix/Tomato também
            # servem como aliases privados para reconhecer títulos não pesquisados antes.
            personal=search_user_recognition_catalog(query,8)
            results,best=smart_search_title(principal,candidatos[1:6],"",diagnostics,fast_mode=not deep)
            if best and best.get("source")=="Reconhecimento local":
                results=[]; best=None
            # Quando Jikan não encontra (ou a coincidência é fraca), amplia para AniList,
            # Kitsu, TVMaze e Wikidata. Isso inclui séries que não existem no catálogo anime.
            if (not results or not best or float(best.get("_match_score",0) or 0)<82) and not deep:
                try:
                    expanded=search_anime(principal,diagnostics)
                    if expanded:
                        results=_merge_search_results(results,expanded)
                        for item in results:
                            item["_match_score"]=max(float(item.get("_match_score",0) or 0),float(_title_match_score(principal,item)))
                        results.sort(key=lambda item:item.get("_match_score",0),reverse=True)
                        best=results[0] if results else None
                except Exception as expanded_error:
                    diagnostics.append({"source":"Busca ampliada","query":principal,"status":"error","count":0,"detail":str(expanded_error)[:180]})
            if personal:
                results=_merge_search_results(personal,results)
                results.sort(key=lambda item:float(item.get("_match_score",0) or 0),reverse=True)
                if not best or (results and float(results[0].get("_match_score",0) or 0)>float(best.get("_match_score",0) or 0)):
                    best=results[0]
                diagnostics.append({"source":"Biblioteca + Histórico Netflix/Tomato","query":query,"status":"personal_match","count":len(personal)})
            ai=None
            if deep and (not results or not best or best.get("_match_score",0)<82) and vision_configured():
                ai=openai_web_research(principal,candidatos[1:6],"")
                if ai.get("found"):
                    ai_item={"id":"ai:"+normalizar_texto(ai.get("canonical_title") or principal),"title":ai.get("canonical_title") or principal,"title_english":ai.get("title_english") or "","title_japanese":ai.get("title_japanese") or "","episodes":ai.get("episodes"),"status":ai.get("status") or "","score":ai.get("score"),"year":ai.get("year"),"type":ai.get("category") or "","synopsis":ai.get("synopsis_pt") or "","synopsis_pt":ai.get("synopsis_pt") or "","genres":ai.get("genres") or [],"cover":ai.get("cover_url") or "","season":ai.get("season") or "","sources":ai.get("sources") or [],"source":"OpenAI Web Search","_match_score":float(ai.get("confidence") or 0)*100+10}
                    results=sorted(_merge_search_results([ai_item],results),key=lambda x:x.get("_match_score",0),reverse=True)[:12]
            return self.send_json({"query":query,"detected_title":principal,"candidates":candidatos[:8],"attempts":[principal],"results":results[:8],"upcoming":upcoming_info(principal),"ai_research":ai,"diagnostics":{"attempted_sources":sorted(set(x.get("source") for x in diagnostics if x.get("source"))),"steps":diagnostics,"matched_source":(results[0].get("source") if results else None),"matched_score":(results[0].get("_match_score") if results else None),"outcome":"found" if results else "not_found"}})

        # ----------------------------------------------------
        # INFORMAÇÕES
        # ----------------------------------------------------

        if path.startswith(
            "/api/anime/"
        ):

            partes = path.split(
                "/"
            )

            if (
                len(partes) >= 4
                and partes[3].isdigit()
            ):

                resultado = anime_info(
                    partes[3]
                )

                if "error" in resultado:

                    return self.send_json(
                        resultado,
                        500
                    )

                return self.send_json(
                    resultado
                )

        # ----------------------------------------------------
        # MÍDIA
        # ----------------------------------------------------

        if path.startswith(
            "/media/"
        ):

            nome = os.path.basename(
                path
            )

            caminho = os.path.join(
                MEDIA,
                nome
            )

            # Garantir que o arquivo está dentro da pasta MEDIA
            caminho_real = os.path.realpath(
                caminho
            )

            media_real = os.path.realpath(
                MEDIA
            )

            if os.path.commonpath([caminho_real, media_real]) != media_real:

                return self.send_json(
                    {
                        "error":
                            "Acesso inválido."
                    },
                    403
                )

            if os.path.exists(
                caminho_real
            ):

                ext = os.path.splitext(
                    caminho_real
                )[1].lower()

                tipos = {

                    ".jpg":
                        "image/jpeg",

                    ".jpeg":
                        "image/jpeg",

                    ".png":
                        "image/png",

                    ".webp":
                        "image/webp"
                }

                return self.send_file(
                    caminho_real,
                    tipos.get(
                        ext,
                        "application/octet-stream"
                    )
                )

            return self.send_json(
                {
                    "error":
                        "Arquivo não encontrado."
                },
                404
            )

        return self.send_json(
            {
                "error":
                    "Rota não encontrada.",
                    "route": self.path.split("?", 1)[0],
                    "method": getattr(self, "command", "")
            },
            404
        )


    # ========================================================
    # LER BODY
    # ========================================================

    def read_body(self):

        try:

            length = int(
                self.headers.get(
                    "Content-Length",
                    "0"
                )
            )

        except Exception:

            length = 0

        if length > MAX_UPLOAD_SIZE:

            raise ValueError(
                "Arquivo muito grande."
            )

        return self.rfile.read(
            length
        )


    # ========================================================
    # POST
    # ========================================================

    def do_POST(self):

        parsed = urlparse(
            self.path
        )

        path = unquote(
            parsed.path
        )

        # Busca de catálogo por POST: evita URLs enormes e o limite de 500
        # caracteres de query string em capturas com muitos títulos.
        if path == "/api/anime/catalog-batch":
            try:
                body = self.read_body()
                payload = json.loads(body.decode("utf-8") or "{}")
                platform = str(payload.get("platform") or "").strip().lower()
                if platform not in ("netflix", "crunchyroll"):
                    return self.send_json({"error":"Plataforma de catálogo inválida."},400)
                queries = payload.get("queries") or payload.get("q") or []
                if isinstance(queries,str):
                    queries = [queries]
                if not isinstance(queries,list):
                    return self.send_json({"error":"Lista de títulos inválida."},400)
                queries = [str(value or "").strip()[:120] for value in queries[:12] if str(value or "").strip()]
                if not queries:
                    return self.send_json({"error":"Nenhum título foi enviado para consulta."},400)
                result = search_catalog_candidates(queries,platform)
                result["platform"] = platform
                result["success"] = True
                return self.send_json(result)
            except Exception as error:
                return self.send_json({"success":False,"error":"A busca agrupada no catálogo falhou.","detail":str(error)[:180]},500)

        # ----------------------------------------------------
        # ADICIONAR
        # ----------------------------------------------------

        if path == "/api/titles":

            try:

                body = self.read_body()

                data = json.loads(
                    body.decode(
                        "utf-8"
                    )
                )

                item = add_title(
                    data
                )

                return self.send_json(
                    item,
                    201
                )

            except ValueError as e:

                return self.send_json(
                    {
                        "error":
                            str(e)
                    },
                    400
                )

            except Exception as e:

                return self.send_json(
                    {
                        "error":
                            str(e)
                    },
                    500
                )

        if path == "/api/import/history":
            try:
                data=json.loads(self.read_body().decode('utf-8') or '{}')
                return self.send_json(import_external_history(data.get('source'), data.get('entries') or []),201)
            except ValueError as e: return self.send_json({'error':str(e)},400)
            except Exception as e: return self.send_json({'error':str(e)},500)

        if path == "/api/titles/cover-photo":
            try:
                data=json.loads(self.read_body().decode('utf-8') or '{}'); tid=int(data.get('title_id')); out=attach_local_cover_photos(tid,data.get('photos') or [])
                return self.send_json(out or {'error':'Título não encontrado.'},200 if out else 404)
            except Exception as e: return self.send_json({'error':str(e)},400)

        if path == "/api/import/history/list":
            qs=parse_qs(urlparse(self.path).query)
            limit=max(1,min(100,int((qs.get('limit') or ['25'])[0] or 25)))
            offset=max(0,int((qs.get('offset') or ['0'])[0] or 0))
            return self.send_json(imported_history_rows(limit,offset))

        if path == "/api/import":
            try:
                body=self.read_body(); data=json.loads(body.decode("utf-8"))
                imported=0
                for item in data.get("titles",[]):
                    try:
                        existing=find_existing_title(item.get("name",""), item.get("source_id",""))
                        if existing: continue
                        add_title(item); imported += 1
                    except Exception:
                        continue
                return self.send_json({"success":True,"imported":imported})
            except Exception as e:
                return self.send_json({"error":str(e)},400)

        # ----------------------------------------------------
        # IA + PESQUISA WEB
        # ----------------------------------------------------
        if path == "/api/ai/research":
            try:
                body=self.read_body(); data=json.loads(body.decode("utf-8")); q=str(data.get("q") or "").strip();
                if not q:return self.send_json({"error":"Informe o título."},400)
                result=openai_web_research(q,data.get("aliases") or [],data.get("category") or "")
                return self.send_json(result,200 if result.get("configured") else 503)
            except Exception as e:
                return self.send_json({"found":False,"error":str(e)},500)

        # ----------------------------------------------------
        # IA VISUAL
        # ----------------------------------------------------
        if path == "/api/vision/analyze":
            try:
                body=self.read_body()
                if not body: return self.send_json({"error":"Imagem vazia."},400)
                if image_vision_configured():
                    result=image_vision_analyze(body,self.headers.get("X-OCR-Hint",""))
                else:
                    result={"configured":False,"recognized":False,"error":"IA visual não configurada; será usado o OCR de reserva no navegador."}
                return self.send_json(result,200 if result.get("configured") else 503)
            except Exception as e:
                return self.send_json({"configured":vision_configured(),"recognized":False,"error":str(e)},500)

        # ----------------------------------------------------
        # UPLOAD + OCR
        # ----------------------------------------------------

        if path == "/api/cover-upload":
            try:
                body=self.read_body()
                if not body:
                    return self.send_json({"error":"Selecione uma imagem para a capa."},400)
                if len(body)>10*1024*1024:
                    return self.send_json({"error":"A imagem ultrapassa 10 MB."},413)
                try:
                    image=ImageOps.exif_transpose(Image.open(BytesIO(body)))
                    if image.format not in ("JPEG","PNG","WEBP"):
                        return self.send_json({"error":"Use uma imagem JPG, PNG ou WEBP."},400)
                    image=image.convert("RGB")
                    image.thumbnail((1200,1800),Image.Resampling.LANCZOS)
                    output=BytesIO()
                    image.save(output,"JPEG",quality=86,optimize=True,progressive=True)
                    optimized=output.getvalue()
                except Exception:
                    return self.send_json({"error":"O arquivo enviado não é uma imagem válida."},400)
                Path(MEDIA).mkdir(parents=True,exist_ok=True)
                filename=uuid.uuid4().hex+".jpg"
                Path(MEDIA,filename).write_bytes(optimized)
                return self.send_json({"success":True,"path":"/media/"+filename,"bytes":len(optimized)},201)
            except Exception as e:
                return self.send_json({"error":"Não foi possível salvar a capa: "+str(e)},500)

        if path == "/api/upload":

            try:

                body = self.read_body()

                if not body:

                    return self.send_json(
                        {
                            "error":
                                "Imagem vazia."
                        },
                        400
                    )

                filename = self.headers.get(
                    "X-Filename",
                    "imagem.jpg"
                )

                ext = os.path.splitext(
                    filename
                )[1].lower()

                extensoes = {
                    ".jpg",
                    ".jpeg",
                    ".png",
                    ".webp"
                }

                if ext not in extensoes:

                    ext = ".jpg"

                # Pillow valida os pixels, mede a imagem e corrige a orientação EXIF.
                image_info = inspect_uploaded_image(body)

                # ------------------------------------------------
                # Nome aleatório
                # ------------------------------------------------

                nome = (
                    uuid.uuid4().hex
                    +
                    ext
                )

                caminho = os.path.join(
                    MEDIA,
                    nome
                )

                with open(
                    caminho,
                    "wb"
                ) as f:

                    f.write(
                        body
                    )

                # ------------------------------------------------
                # DESCOBERTA MULTICAMADA — FAST PATH
                # Visão e OCR-âncora começam em paralelo. OCR profundo só entra quando
                # a visão inicial não alcança confiança suficiente.
                # ------------------------------------------------
                t_pipeline=time.perf_counter()
                deep_visual=False
                # OCR-âncora roda mesmo quando a IA visual diz que reconheceu.
                # Isso permite corrigir uma hipótese visual incompatível com texto legível
                # na própria tela (ex.: "Arte da Espada Online" = Sword Art Online).
                anchor_text=read_image_anchor_text(body)
                anchor_known_initial=canonical_title_from_text(anchor_text) or ""
                if anchor_known_initial:
                    # Texto inequívoco reconhecido por alias oficial: evita uma chamada
                    # visual lenta que poderia substituir o título por uma obra aleatória.
                    vision={"configured":image_vision_configured(),"recognized":True,
                            "title":anchor_known_initial,"title_raw":anchor_known_initial,
                            "aliases":[],"category":"Anime","season":None,"season_title":"",
                            "arc":"","episode":None,"season_evidence":"",
                            "confidence":0.98,"evidence":"Título oficial identificado pelo OCR-âncora e pelo dicionário de aliases.",
                            "alternatives":[],"provider":"OCR anchor","vision_mode":"ocr_anchor"}
                elif image_vision_configured():
                    # O OCR é uma pista auxiliar importante em capturas de streaming.
                    vision=image_vision_analyze(body,anchor_text[:1800],False)
                else:
                    vision={"configured":False,"recognized":False,"title_raw":"","aliases":[],"category":"","season":None,"season_title":"","arc":"","confidence":0,"reason":"Nenhum provedor de IA visual configurado; será usado OCR + catálogo."}

                # Sem chave de IA, ou quando a visão não reconhece, procura a cena
                # no catálogo visual antes de executar OCR pesado no celular.
                trace_result={"recognized":False,"provider":"trace.moe","reason":"A primeira visão já reconheceu o título."}
                if not vision.get("recognized"):
                    if is_trace_moe_screenshot_candidate(body):
                        trace_result=trace_moe_identify(body)
                    else:
                        trace_result={"recognized":False,"provider":"trace.moe","skipped":True,"reason":"Imagem com proporção de capa/pôster; priorizando OCR e catálogo."}
                    if trace_result.get("recognized"):
                        vision=trace_result
                # Não repete OCR: o passe-âncora já foi executado antes da visão.
                # A etapa profunda usa o mesmo fallback multi-provedor do caminho rápido.
                vconf=float(vision.get("confidence",0) or 0) if isinstance(vision,dict) else 0.0
                fast_visual=bool(vision.get("recognized")) and vconf>=0.86
                # Sem um título confirmado pelo OCR, toda imagem passa por uma
                # segunda leitura visual (recortes). Confiança alta de uma única
                # resposta da IA não é prova suficiente para escolher uma obra.
                fast_vision_candidate=dict(vision) if isinstance(vision,dict) else {}
                fast_vision_title=str(fast_vision_candidate.get("title_raw") or fast_vision_candidate.get("title") or "").strip()
                visual_consensus=False
                need_deep = image_vision_configured() and not anchor_known_initial
                if need_deep:
                    deep_hint=" ".join(str(x) for x in [fast_vision_title, *(fast_vision_candidate.get("aliases") or []), anchor_text] if str(x).strip())
                    deep_vision=image_vision_analyze(body, deep_hint[:1800], True)
                    deep_title=str(deep_vision.get("title_raw") or deep_vision.get("title") or "").strip()
                    try:
                        fast_confidence=float(fast_vision_candidate.get("confidence") or 0)
                        deep_confidence=float(deep_vision.get("confidence") or 0)
                    except Exception:
                        fast_confidence=deep_confidence=0.0
                    visual_consensus=bool(
                        fast_vision_candidate.get("recognized") and deep_vision.get("recognized")
                        and fast_vision_title and deep_title
                        and _title_match_score(fast_vision_title,{"title":deep_title})>=84
                        and fast_confidence>=0.82 and deep_confidence>=0.82
                    )
                    # Se as duas leituras discordarem, conserva a melhor hipótese
                    # apenas para pesquisa/verificação; ela não será confirmada sozinha.
                    if deep_vision.get("recognized") and (
                        not fast_vision_candidate.get("recognized") or deep_confidence>fast_confidence
                    ):
                        vision=dict(deep_vision)
                        deep_visual=True
                    else:
                        vision=dict(fast_vision_candidate)
                    vision["visual_consensus"]=visual_consensus
                    vision["fast_visual_title"]=fast_vision_title
                    vision["deep_visual_title"]=deep_title
                    vision["deep_visual_confidence"]=deep_confidence
                    vconf=float(vision.get("confidence",0) or 0)

                fast_visual=bool(vision.get("recognized")) and float(vision.get("confidence",0) or 0)>=0.86
                anchor_known = canonical_title_from_text(anchor_text) or ""
                if fast_visual:
                    ocr_candidates=[x for x in [vision.get("title_raw") or vision.get("title") or "", *(vision.get("aliases") or []), anchor_known, anchor_text] if str(x).strip()]
                elif anchor_known:
                    # Caminho local turbo: se o OCR de âncora já encontrou um título
                    # conhecido, não gastamos ~5s numa bateria OCR profunda.
                    ocr_candidates=[anchor_known, anchor_text]
                else:
                    ocr_candidates=read_image_candidates(body)

                texto="\n".join(str(x) for x in ocr_candidates[:8])
                ocr_blob=" ".join(str(x) for x in ocr_candidates[:12])+" "+str(anchor_text or "")
                known_from_ocr=canonical_title_from_text(ocr_blob) or ""
                season_hint=infer_season_from_title_text(ocr_blob + ' ' + str(filename))
                if known_from_ocr and known_from_ocr not in ocr_candidates:
                    ocr_candidates.insert(0,known_from_ocr)
                # Confiança visual alta também deve usar o caminho curto: uma
                # segunda rodada de IA/pesquisa não melhora uma identificação já
                # consistente e costuma ser a principal fonte de latência.

                candidatos = []
                vtitle = str(vision.get("title_raw") or vision.get("title") or "").strip()
                if vtitle:
                    candidatos.append(vtitle)
                candidatos.extend(str(a).strip() for a in (vision.get("aliases") or []) if str(a).strip())
                for alt in (vision.get("alternatives") or []):
                    if isinstance(alt,dict) and alt.get("title"):
                        candidatos.append(str(alt.get("title")).strip())
                if known_from_ocr:
                    candidatos.append(known_from_ocr)
                candidatos.extend(ocr_candidates)

                clean_candidates = []
                seen_c = set()
                # Uma correspondência exata/forte do repertório no OCR da própria tela
                # tem prioridade sobre uma hipótese visual isolada. A IA não pode
                # substituir texto inequívoco por uma obra sem relação.
                if anchor_known_initial:
                    # Um título oficial encontrado no texto visível é a âncora.
                    # Não misturar alternativas especulativas da IA ou ruído da tela.
                    candidatos=[anchor_known_initial]
                for c in candidatos:
                    c = limpar_linha(c)
                    if not c:
                        continue
                    canonical_c = canonical_title_from_text(c)
                    value = canonical_c or c
                    key = normalizar_texto(value)
                    if not key or key in seen_c:
                        continue
                    if _is_ui_phrase(value) or _looks_like_sentence(value):
                        continue
                    seen_c.add(key)
                    clean_candidates.append(value)
                    if len(clean_candidates) >= 10:
                        break

                if vtitle and vision.get("confidence", 0) >= 0.85 and not anchor_known_initial:
                    clean_candidates = [vtitle] + [
                        x for x in clean_candidates
                        if normalizar_texto(x) != normalizar_texto(vtitle)
                    ]
                if anchor_known_initial:
                    clean_candidates=[anchor_known_initial]

                candidatos = clean_candidates
                canonical = clean_candidates[0] if clean_candidates else ""
                # Só o texto efetivamente legível na imagem pode criar uma âncora
                # forte. A confiança declarada por um único modelo visual não basta.
                strong_identity=bool(anchor_known_initial or known_from_ocr)

                search_trace = []
                results = []
                best = None
                research = None
                combined_verify = None  # Evita variável não inicializada quando não há título detectado.
                offline_identity = False

                if canonical:
                    aliases_for_search = [] if strong_identity else [
                        x for x in clean_candidates[1:8]
                        if normalizar_texto(x) != normalizar_texto(canonical)
                    ]
                    _cat_hint = vision.get("category", "") if isinstance(vision, dict) else ""
                    if fast_visual and not _cat_hint:
                        _cat_hint = "Anime"
                    offline_identity = (not vision_configured() and bool(known_from_ocr) and normalizar_texto(canonical) == normalizar_texto(known_from_ocr))
                    if offline_identity:
                        results = [{"title":canonical,"type":"Anime","category":"Anime","source":"Repertório local","_match_score":96.0}]
                        best = results[0]
                        search_trace.append({"source":"Repertório local","query":canonical,"status":"instant_local_match","count":1})
                    else:
                        # Pesquisa normal + pesquisa dirigida pela temporada detectada.
                        # Isso evita que "Fire Force" caia sempre na T1 quando a imagem
                        # traz claramente S2/T3.
                        search_aliases = list(aliases_for_search)
                        hinted_season = season_hint.get('season') if isinstance(season_hint, dict) else None
                        if hinted_season:
                            search_aliases += [
                                f"{canonical} Season {hinted_season}",
                                f"{canonical} {hinted_season}th Season" if hinted_season>3 else f"{canonical} {hinted_season}{'nd' if hinted_season==2 else 'rd' if hinted_season==3 else 'st'} Season"
                            ]
                        results, best = smart_search_title(
                            canonical,
                            search_aliases,
                            _cat_hint,
                            search_trace,
                            # Um título oficial reconhecido pelo OCR não precisa de
                            # pesquisa profunda nem de múltiplas hipóteses.
                            fast_mode=True if strong_identity else (False if hinted_season else bool(fast_visual and vision.get("confidence",0) >= 0.86))
                        )
                        if hinted_season and results:
                            season_hits=[]
                            for _r in results:
                                rs=_r.get('season')
                                title_norm=normalizar_texto(_r.get('title') or '')
                                q_norm=normalizar_texto(canonical)
                                if rs and str(rs).isdigit() and int(rs)==int(hinted_season):
                                    _r['_match_score']=float(_r.get('_match_score',0))+18
                                    season_hits.append(_r)
                                elif f"season {hinted_season}" in title_norm or f"{hinted_season} season" in title_norm:
                                    _r['_match_score']=float(_r.get('_match_score',0))+14
                                    season_hits.append(_r)
                            if season_hits:
                                results=sorted(results,key=lambda x:x.get('_match_score',0),reverse=True)
                                best=results[0]
                                search_trace.append({'stage':'season_targeted_search','query':f'{canonical} Season {hinted_season}','status':'matched','count':len(season_hits)})

                    # Se a primeira hipótese não fechar, consultamos até duas hipóteses
                    # secundárias em paralelo. Isso reduz falsos positivos sem tornar
                    # toda imagem lenta: só acontece quando há ambiguidade real.
                    best_score = float(best.get("_match_score", 0)) if best else 0
                    visual_title = str(vision.get("title_raw") or vision.get("title") or "").strip()
                    known_hit = known_from_ocr or ""
                    mismatch = bool(visual_title and best and _title_match_score(visual_title,best) < 82)
                    ocr_anchor_verified=bool(anchor_known_initial or known_from_ocr)
                    need_secondary = (not strong_identity) and (not best or best_score < 84 or mismatch) and len(clean_candidates) > 1
                    if need_secondary:
                        import concurrent.futures
                        secondary = [x for x in clean_candidates[1:4] if normalizar_texto(x) != normalizar_texto(canonical)]
                        def _search_one(q):
                            local_trace=[]
                            rr,bb=smart_search_title(q, [], _cat_hint, local_trace, fast_mode=True)
                            return rr,bb,local_trace,q
                        try:
                            with concurrent.futures.ThreadPoolExecutor(max_workers=min(2,len(secondary))) as _sx:
                                outs=list(_sx.map(_search_one, secondary[:2]))
                            for rr,bb,tr,q in outs:
                                search_trace.append({"stage":"secondary_candidate","query":q,"status":"result" if rr else "no_result"})
                                search_trace.extend(tr)
                                if rr:
                                    results=_merge_search_results(results,rr)
                            results=sorted(results,key=lambda x:x.get("_match_score",0),reverse=True)[:12]
                            best=results[0] if results else best
                            best_score=float(best.get("_match_score",0)) if best else 0
                        except Exception:
                            pass

                    # A biblioteca da própria conta e os nomes originais importados
                    # (por exemplo, Netflix/Tomato) também são fontes de reconhecimento.
                    personal_matches=[]
                    for _personal_query in clean_candidates[:6]:
                        try:
                            personal_matches.extend(search_user_recognition_catalog(_personal_query,6))
                        except Exception as _personal_error:
                            print("Reconhecimento pelo histórico pessoal ignorado:",_personal_error)
                    if personal_matches:
                        results=_merge_search_results(personal_matches,results)
                        results=sorted(results,key=lambda x:float(x.get("_match_score",0) or 0),reverse=True)[:12]
                        if results and (not best or float(results[0].get("_match_score",0) or 0)>float(best.get("_match_score",0) or 0)):
                            best=results[0]
                        search_trace.append({"source":"Biblioteca + Histórico pessoal","query":canonical,"status":"personal_match","count":len(personal_matches)})

                    combined_verify = None
                    # Verificação multimodal só entra se ainda existir conflito.
                    # Preferimos confirmar do que adivinhar.
                    # Quando não há título inequívoco no OCR, a hipótese visual
                    # sempre precisa de uma verificação multimodal com pesquisa web.
                    if (not strong_identity) and vision_configured() and not offline_identity:
                        combined_verify = openai_vision_web_identify(body, texto[:1800])
                        if combined_verify.get("found"):
                            v_verified=combined_verify.get("canonical_title") or combined_verify.get("title") or canonical
                            canonical=v_verified
                            if combined_verify.get("season") is not None:
                                vision["season"]=combined_verify.get("season")
                            if combined_verify.get("season_title"):
                                vision["season_title"]=combined_verify.get("season_title")
                            if combined_verify.get("arc"):
                                vision["arc"]=combined_verify.get("arc")
                            ai_item={
                                "id":"ai-vision:"+normalizar_texto(v_verified),"title":v_verified,
                                "title_english":combined_verify.get("title_english") or "",
                                "title_japanese":combined_verify.get("title_japanese") or "",
                                "episodes":combined_verify.get("episodes"),"status":combined_verify.get("status") or "", "season_number":combined_verify.get("season"),
                                "score":combined_verify.get("score"),"year":combined_verify.get("year"),
                                "type":combined_verify.get("category") or "Anime","synopsis":combined_verify.get("synopsis_pt") or "",
                                "synopsis_pt":combined_verify.get("synopsis_pt") or "","genres":combined_verify.get("genres") or [],
                                "cover":combined_verify.get("cover_url") or "","season":combined_verify.get("season_title") or combined_verify.get("season") or "",
                                "url":(combined_verify.get("sources") or [{}])[0].get("url","") if combined_verify.get("sources") else "",
                                "sources":combined_verify.get("sources") or [],"source":"OpenAI Vision + Web",
                                "_match_score":float(combined_verify.get("confidence") or 0)*100+20
                            }
                            results=_merge_search_results([ai_item],results)
                            results=sorted(results,key=lambda x:x.get("_match_score",0),reverse=True)[:12]
                    else:
                        combined_verify = None
                    if (not strong_identity) and (not results or best_score < 82) and vision_configured() and not offline_identity:
                        research = openai_web_research(
                            canonical,
                            aliases_for_search[:5],
                            vision.get("category", "") if isinstance(vision, dict) else ""
                        )
                        if research.get("found"):
                            ai_item = {
                                "id": "ai:" + normalizar_texto(research.get("canonical_title") or canonical),
                                "title": research.get("canonical_title") or canonical,
                                "title_english": research.get("title_english") or "",
                                "title_japanese": research.get("title_japanese") or "",
                                "episodes": research.get("episodes"),
                                "status": research.get("status") or "",
                                "score": research.get("score"),
                                "year": research.get("year"),
                                "type": research.get("category") or "",
                                "synopsis": research.get("synopsis_pt") or "",
                                "synopsis_pt": research.get("synopsis_pt") or "",
                                "genres": research.get("genres") or [],
                                "cover": research.get("cover_url") or "",
                                "season": research.get("season") or "", "season_number": research.get("season_number"),
                                "url": (research.get("sources") or [{}])[0].get("url", "") if research.get("sources") else "",
                                "sources": research.get("sources") or [],
                                "source": "OpenAI Web Search",
                                "_match_score": float(research.get("confidence") or 0) * 100 + 12
                            }
                            results = _merge_search_results([ai_item], results)
                            results = sorted(results, key=lambda x: x.get("_match_score", 0), reverse=True)[:12]

                if canonical and offline_identity:
                    # O OCR local já encontrou o título; ainda pesquisamos o catálogo para obter
                    # a capa oficial e os metadados. A correspondência local continua como fallback.
                    try:
                        catalog_results, catalog_best = smart_search_title(
                            canonical, aliases_for_search, _cat_hint, search_trace, fast_mode=False
                        )
                        if catalog_best:
                            try: catalog_score = float(catalog_best.get("_match_score") or 0)
                            except Exception: catalog_score = 0.0
                            if catalog_score >= 80:
                                results = _merge_search_results(catalog_results, results)
                                best = catalog_best
                                search_trace.append({"source":"Catálogo oficial","query":canonical,"status":"ocr_match_with_cover","count":len(catalog_results)})
                    except Exception as catalog_error:
                        search_trace.append({"source":"Catálogo oficial","query":canonical,"status":"error","detail":str(catalog_error)[:180]})

                final_title = (best or {}).get("title") or canonical
                vconf=float(vision.get("confidence",0) or 0) if isinstance(vision,dict) else 0
                combined_title=str((combined_verify or {}).get("canonical_title") or (combined_verify or {}).get("title") or "").strip()
                # Ordem de confiança: confirmação multimodal > correspondência de OCR/
                # fontes > visão isolada. Visão isolada só vence sem confirmação quando
                # a confiança é extremamente alta; assim o sistema prefere pedir confirmação
                # a retornar um anime errado.
                if combined_verify and combined_verify.get("found") and _valid_ai_title(combined_title):
                    final_title = combined_title
                elif strong_identity:
                    anchor_title=known_from_ocr or anchor_known_initial or canonical
                    if best and _title_match_score(anchor_title,best)>=84:
                        final_title=best.get("title") or anchor_title
                    else:
                        final_title=anchor_title
                elif vision.get("provider")=="trace.moe" and vconf>=0.92 and vtitle:
                    # trace.moe é aceito apenas após o filtro de formato MUSIC e
                    # o limiar visual reforçado aplicado na própria função.
                    final_title=vtitle
                elif visual_consensus and vision.get("recognized") and vtitle and vconf>=0.82:
                    final_title=vtitle
                else:
                    # Não transforma uma hipótese isolada ou um resultado de
                    # catálogo parecido em identificação confirmada.
                    final_title=""
                vision_steps = [
                    {"stage":"trace_moe","status":"recognized" if trace_result.get("recognized") else ("error" if trace_result.get("error") else ("no_match" if trace_result.get("provider")=="trace.moe" else "skipped")),
                     "detail":trace_result.get("evidence") or trace_result.get("error") or trace_result.get("reason") or ""},
                    {"stage":"vision_fast","status":"recognized" if fast_visual else ("candidate" if vision.get("title_raw") else "not_recognized"),
                     "mode":vision.get("vision_mode","fast"),"detail":vision.get("evidence") or ""},
                    {"stage":"vision_deep","status":"used" if deep_visual else "skipped",
                     "detail":"Executada apenas quando o caminho rápido não alcançou confiança suficiente."},
                    {"stage":"ocr_multicamada","status":"used" if ocr_candidates else "no_result",
                     "detail":"; ".join(ocr_candidates[:8])[:900]},
                    {"stage":"vision",
                     "status":"recognized" if vision.get("recognized") else
                               ("candidate" if vision.get("title_raw") else
                                ("error" if vision.get("error") else "not_recognized")),
                     "detail":vision.get("error") or vision.get("evidence") or "",
                     "alternatives":vision.get("alternatives") or []}
                ]
                vision_steps.extend(search_trace)
                if 'combined_verify' in locals() and combined_verify is not None:
                    vision_steps.append({"stage":"vision_web_verify","status":"found" if combined_verify.get("found") else ("error" if combined_verify.get("error") else "no_result"),"detail":combined_verify.get("evidence") or combined_verify.get("error") or ""})
                if research is not None:
                    vision_steps.append({
                        "stage":"openai_web_search",
                        "status":"found" if research.get("found") else ("error" if research.get("error") else "no_result"),
                        "detail":research.get("error") or (research.get("sources") or [])[:5]
                    })
                canonical = final_title or (known_from_ocr or anchor_known_initial or "")
                if not canonical:
                    # Sem evidência suficiente, não devolve um resultado de catálogo
                    # que possa ser confundido com a obra da imagem.
                    results=[]
                    best=None
                # Quando o OCR encontrou um alias inequívoco, só exibimos registros
                # que correspondam ao título canônico exato. Isso impede que resultados
                # de hipóteses secundárias contaminem a lista com obras sem relação.
                if strong_identity and results:
                    exact_anchor=anchor_known_initial or known_from_ocr or canonical
                    exact_results=[]
                    for item in results:
                        if max(
                            _title_match_score(exact_anchor,item)
                        ) >= 95:
                            exact_results.append(item)
                    results=exact_results[:5]
                    results.sort(key=lambda x:float(x.get("_match_score") or 0),reverse=True)
                    best=results[0] if results else None
                    # A franquia identificada pelo OCR não herda temporadas de
                    # registros de catálogo ou de outra obra da mesma franquia.
                    if anchor_known_initial or known_from_ocr:
                        for _item in results:
                            _item.pop("season_number",None)
                            _item.pop("season_title",None)
                            _item.pop("season",None)
                # Confiança operacional: combina fonte visual, OCR e correspondência externa.
                # Prefer the matched external record as the official poster source.
                # The uploaded recognition image is never returned as a cover candidate.
                if best:
                    if best.get('cover') and isinstance(best.get('cover'), str):
                        vision['official_cover'] = best.get('cover')
                    # O campo "season" do Jikan indica a estação do ano (spring/fall), não S1/S2.
                    # O número da temporada vem de evidência explícita de OCR ou visão.
                final_match = float((best or {}).get("_match_score",0) or 0)
                vconf=float(vision.get("confidence",0) or 0) if isinstance(vision,dict) else 0.0
                if offline_identity:
                    identity_confidence = 0.93
                elif combined_verify and combined_verify.get("found"):
                    identity_confidence = min(0.99, max(0.0, float(combined_verify.get("confidence",vconf) or vconf)))
                elif known_from_ocr and final_match >= 84:
                    identity_confidence = min(0.98, max(vconf, final_match/100))
                elif final_match >= 84:
                    identity_confidence = min(0.96, max(vconf, final_match/100))
                elif vision.get("provider")=="trace.moe" and vconf>=0.92:
                    identity_confidence = min(0.98,vconf)
                elif vconf >= 0.94:
                    identity_confidence = min(0.94, vconf)
                else:
                    identity_confidence = min(0.70, max(vconf, final_match/100))
                identity_verified = bool(offline_identity or (vision.get("provider")=="trace.moe" and vconf>=0.92) or (identity_confidence >= 0.86 and (best or combined_verify and combined_verify.get("found"))))
                # Temporada só é aceita quando existe marcador explícito no OCR
                # ou uma evidência textual explícita devolvida pela visão.
                # Metadados de catálogo/pesquisa descrevem a obra, não a temporada
                # que está aberta na captura, portanto nunca podem preenchê-la.
                vision_season_hint=infer_season_from_title_text(
                    str(vision.get("season_evidence") or "")
                ) if isinstance(vision,dict) else {"verified_hint":False}
                verified_season_hint=(
                    season_hint if isinstance(season_hint,dict) and season_hint.get("verified_hint")
                    else vision_season_hint
                )
                season_number=verified_season_hint.get("season") if verified_season_hint.get("verified_hint") and not (anchor_known_initial or known_from_ocr) else None
                season_title=verified_season_hint.get("season_title","") if verified_season_hint.get("verified_hint") and not (anchor_known_initial or known_from_ocr) else ""
                arc_title=verified_season_hint.get("arc","") if verified_season_hint.get("verified_hint") and not (anchor_known_initial or known_from_ocr) else ""

                elapsed_ms=int((time.perf_counter()-t_pipeline)*1000)
                captured_at = image_capture_datetime(body)
                return self.send_json({
                    "success": True,"path":"/media/"+nome,"captured_at":captured_at,"image_info":image_info,"text":texto,"candidates":candidatos[:10],"canonical_title":canonical,"title":canonical,"recognized":bool(canonical),"identity_confidence":round(identity_confidence,3),"identity_verified":identity_verified,"season":season_number,"season_number":season_number,"season_title":season_title,"arc":arc_title,"cover":str((best or {}).get("cover") or vision.get("official_cover") or (research or {}).get("cover_url") or ""),"vision":vision,"research":research,
                    "results":results[:10],"timing":{"elapsed_ms":elapsed_ms,"seconds":round(elapsed_ms/1000,2),"fast_visual_path":fast_visual,"deep_visual_path":deep_visual,"target":"rápido primeiro; profundo só quando necessário"},"diagnostics":{"image":image_info,"steps":vision_steps,"outcome":"found" if results else ("recognized" if canonical else "not_found"),"mode":"fast_parallel_vision_then_multisource" if vision_configured() else "ocr_then_multisource","sources_tried":sorted(set(x.get("source") for x in vision_steps if x.get("source")))}
                })

            except ValueError as e:

                return self.send_json(
                    {
                        "error":
                            str(e)
                    },
                    400
                )

            except Exception as e:

                print(
                    "Erro upload:",
                    e
                )

                return self.send_json(
                    {
                        "error":
                            str(e)
                    },
                    500
                )

        return self.send_json(
            {
                "error":
                    "Rota não encontrada.",
                    "route": self.path.split("?", 1)[0],
                    "method": getattr(self, "command", "")
            },
            404
        )


    # ========================================================
    # PUT
    # ========================================================

    def do_PUT(self):

        parsed = urlparse(
            self.path
        )

        path = unquote(
            parsed.path
        )

        if path.startswith(
            "/api/titles/"
        ):

            partes = path.split(
                "/"
            )

            if (
                len(partes) != 4
                or not partes[3].isdigit()
            ):

                return self.send_json(
                    {
                        "error":
                            "ID inválido."
                    },
                    400
                )

            title_id = int(
                partes[3]
            )

            try:

                body = self.read_body()

                data = json.loads(
                    body.decode(
                        "utf-8"
                    )
                )

                item = update_title(
                    title_id,
                    data
                )

                if not item:

                    return self.send_json(
                        {
                            "error":
                                "Título não encontrado."
                        },
                        404
                    )

                return self.send_json(
                    item
                )

            except Exception as e:

                return self.send_json(
                    {
                        "error":
                            str(e)
                    },
                    400
                )

        return self.send_json(
            {
                "error":
                    "Rota não encontrada.",
                    "route": self.path.split("?", 1)[0],
                    "method": getattr(self, "command", "")
            },
            404
        )


    # ========================================================
    # DELETE
    # ========================================================

    def do_DELETE(self):

        parsed = urlparse(
            self.path
        )

        path = unquote(
            parsed.path
        )

        if path.startswith(
            "/api/titles/"
        ):

            partes = path.split(
                "/"
            )

            if (
                len(partes) != 4
                or not partes[3].isdigit()
            ):

                return self.send_json(
                    {
                        "error":
                            "ID inválido."
                    },
                    400
                )

            title_id = int(
                partes[3]
            )

            sucesso = delete_title(
                title_id
            )

            if not sucesso:

                return self.send_json(
                    {
                        "error":
                            "Título não encontrado."
                    },
                    404
                )

            return self.send_json({

                "success":
                    True,

                "message":
                    "Título removido."
            })

        return self.send_json(
            {
                "error":
                    "Rota não encontrada.",
                    "route": self.path.split("?", 1)[0],
                    "method": getattr(self, "command", "")
            },
            404
        )


# ============================================================
# INICIAR SERVIDOR
# ============================================================

def iniciar():

    init_db()

    print()
    print(
        "=============================================="
    )
    print(
        "        🌌 CIME DOS MUNDOS 5.0 BETA SMART VISION"
    )
    print(
        "=============================================="
    )
    print(
        "📚 Biblioteca: ATIVADA"
    )
    print(
        "🗄️ SQLite: ATIVADO"
    )
    print(
        "👁️ OCR: ATIVADO"
    )
    print(
        "🇧🇷 Português: ATIVADO"
    )
    print(
        "🇺🇸 Inglês: ATIVADO"
    )
    print(
        "🔎 Pesquisa inteligente: ATIVADA"
    )
    print(
        "🌐 Jikan / MyAnimeList: ATIVADO"
    )
    print(
        "📤 Upload de imagens: ATIVADO"
    )
    print(
        "📱 Acesso pela rede local: ATIVADO"
    )
    print("📺 Progresso de episódios: ATIVADO")
    print("❤️ Favoritos: ATIVADO")
    print("📊 Estatísticas: ATIVADAS")
    print(
        "=============================================="
    )
    print(
        f"🌐 http://localhost:{PORT}"
    )
    print(
        f"🔌 Porta: {PORT}"
    )
    print(
        "=============================================="
    )
    print()

    servidor = ThreadingHTTPServer(
        (
            "0.0.0.0",
            PORT
        ),
        Handler
    )

    try:

        servidor.serve_forever()

    except KeyboardInterrupt:

        print()
        print(
            "Servidor encerrado."
        )

    finally:

        servidor.server_close()


# ============================================================
# MAIN
# ============================================================

if __name__ == "__main__":

    iniciar()
