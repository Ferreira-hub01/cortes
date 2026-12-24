"""Radar de referências PT-BR, somente metadados de fontes públicas oficiais.

YouTube Data API v3: search.list e videos.list. Google Trends e TikTok
Creative Center são links para análise manual, não fontes consultadas pelo
módulo. Descobrir um vídeo (mesmo Creative Commons) não autoriza seu download
ou reuso. Este módulo não baixa mídia, não importa vídeos e não faz scraping.
"""
from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from html import unescape
from typing import Any, Callable
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen

YOUTUBE_API_BASE = "https://www.googleapis.com/youtube/v3"
YOUTUBE_DOCS = "https://developers.google.com/youtube/data/reference/rest/v3/search/list?hl=pt-br"
CREATIVE_CENTER = "https://ads.tiktok.com/business/creativecenter/inspiration/popular/hashtag/pc/en"
CREATIVE_CENTER_HELP = "https://ads.tiktok.com/resources/help/article/how-to-use-trends?lang=pt"
TRENDS_EXPLORE = "https://trends.google.com.br/trends/explore"

# Hipóteses editoriais, não rótulos inferidos sobre gênero ou prova de demanda.
NICHE_PROFILES: dict[str, dict[str, Any]] = {
    "masculino": {
        "label": "Masculino",
        "description": "Estilo masculino, autocuidado, acessórios e utilidades práticas.",
        "evergreen_terms": (
            "dicas estilo masculino acessórios",
            "cuidados barba cabelo masculino",
            "gadgets úteis rotina masculina",
            "perfumes masculinos resenha",
            "organização guarda roupa masculino",
        ),
        "seasonal_terms": {
            "verao": ("looks masculinos verão", "acessórios praia masculino"),
            "carnaval": ("looks masculinos carnaval",),
            "maes": ("ideias presente dia das mães",),
            "namorados": ("presentes dia dos namorados masculino",),
            "inverno": ("looks masculinos inverno", "cuidados pele masculina inverno"),
            "pais": ("presentes dia dos pais úteis", "kit barba dia dos pais"),
            "black_friday": ("achados moda masculina black friday",),
            "natal": ("presentes masculinos natal", "look réveillon masculino"),
            "volta_aulas": ("mochila masculina organização volta às aulas",),
        },
    },
    "feminino": {
        "label": "Feminino",
        "description": "Beleza, estilo, acessórios e autocuidado cotidiano.",
        "evergreen_terms": (
            "truques beleza acessórios femininos",
            "organização maquiagem produtos úteis",
            "looks femininos dicas acessórios",
            "cuidados cabelo rotina produtos",
            "organização bolsa feminina",
        ),
        "seasonal_terms": {
            "verao": ("look verão feminino acessórios", "organização acessórios praia"),
            "carnaval": ("acessórios carnaval feminino",),
            "maes": ("ideias presente dia das mães beleza",),
            "namorados": ("presentes dia dos namorados feminino",),
            "inverno": ("looks femininos inverno acessórios",),
            "pais": ("ideias presente dia dos pais",),
            "black_friday": ("achados beleza black friday",),
            "natal": ("acessórios femininos natal réveillon",),
            "volta_aulas": ("organização bolsa estojo volta às aulas",),
        },
    },
    "achadinhos": {
        "label": "Achadinhos",
        "description": "Produtos demonstráveis, organização, casa e compras úteis.",
        "evergreen_terms": (
            "achadinhos úteis casa organização",
            "achadinhos cozinha produtos úteis demonstração",
            "gadgets úteis baratos resenha",
            "achadinhos organização apartamento",
            "produtos úteis antes e depois organização",
        ),
        "seasonal_terms": {
            "verao": ("achadinhos verão praia utilidades", "organizadores viagem verão"),
            "carnaval": ("achadinhos carnaval acessórios úteis",),
            "maes": ("achadinhos presente dia das mães",),
            "namorados": ("achadinhos presentes dia dos namorados",),
            "inverno": ("achadinhos organização roupas inverno",),
            "pais": ("achadinhos presente dia dos pais",),
            "black_friday": ("achadinhos black friday casa organização",),
            "natal": ("achadinhos presentes natal organização casa",),
            "volta_aulas": ("achadinhos volta às aulas estojo mochila etiquetadora",),
        },
    },
}

ALIASES = {"masculinos": "masculino", "femininos": "feminino", "achadinho": "achadinhos"}

# Antecipação comercial aproximada; datas móveis não são calculadas.
# Ordem intencional em cada mês: evento comercial mais próximo primeiro.
MONTH_SEASONS: dict[int, tuple[str, ...]] = {
    1: ("volta_aulas", "verao", "carnaval"),
    2: ("carnaval", "volta_aulas", "verao"),
    3: ("maes",),
    4: ("maes", "namorados"),
    5: ("namorados", "inverno", "maes"),
    6: ("inverno", "namorados", "pais"),
    7: ("pais", "inverno"),
    8: ("pais",),
    9: ("black_friday",),
    10: ("black_friday", "natal"),
    11: ("black_friday", "natal", "verao"),
    12: ("natal", "volta_aulas", "verao"),
}

SEASON_LABELS = {
    "verao": "Verão e férias",
    "carnaval": "Carnaval",
    "maes": "Dia das Mães",
    "namorados": "Dia dos Namorados",
    "inverno": "Inverno",
    "pais": "Dia dos Pais",
    "black_friday": "Black Friday",
    "natal": "Natal e Réveillon",
    "volta_aulas": "Volta às aulas",
}

_VIDEO_ID = re.compile(r"^[A-Za-z0-9_-]{11}$")
_TIMEOUT_SECONDS = 12
_MAX_TERMS = 6
_MAX_RESULTS_PER_TERM = 25


def _normalize_niche(niche: str) -> str:
    normalized = str(niche).strip().lower()
    normalized = ALIASES.get(normalized, normalized)
    if normalized not in NICHE_PROFILES:
        raise ValueError("Nicho inválido. Use masculino, feminino ou achadinhos.")
    return normalized


def _bounded_int(value: int, *, minimum: int, maximum: int, field: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or not minimum <= value <= maximum:
        raise ValueError(f"{field} deve ser um inteiro de {minimum} a {maximum}.")
    return value


def _as_day(today: date | None) -> date:
    if today is None:
        return date.today()
    if isinstance(today, datetime):
        return today.date()
    if not isinstance(today, date):
        raise ValueError("today deve ser uma instância datetime.date.")
    return today


def get_niche_profiles() -> list[dict[str, str]]:
    """Perfis canônicos para seleção e identificação da interface."""
    return [
        {"id": key, "niche": key, "label": profile["label"], "description": profile["description"]}
        for key, profile in NICHE_PROFILES.items()
    ]


def build_search_plan(niche: str, *, today: date | None = None, max_terms: int = 4) -> dict[str, Any]:
    """Gera consultas diversificadas e links de análise manual; não mede tendências."""
    key = _normalize_niche(niche)
    max_terms = _bounded_int(max_terms, minimum=1, maximum=_MAX_TERMS, field="max_terms")
    day = _as_day(today)
    profile = NICHE_PROFILES[key]
    seasons = MONTH_SEASONS[day.month]
    evergreen = list(profile["evergreen_terms"])
    seasonal = [
        (term_list[0], season)
        for season in seasons
        if (term_list := profile["seasonal_terms"].get(season))
    ]

    # Mantém ao menos um evergreen; alterna sazonal e evergreen até o limite.
    ordered: list[dict[str, str]] = []
    for i in range(max(len(evergreen), len(seasonal))):
        if i < len(evergreen):
            ordered.append({"term": evergreen[i], "kind": "evergreen"})
        if i < len(seasonal):
            term, season = seasonal[i]
            ordered.append({"term": term, "kind": "seasonal", "season": season})
    ordered = ordered[:max_terms]
    terms = [row["term"] for row in ordered]

    params = {"date": "today 3-m", "geo": "BR", "hl": "pt-BR", "q": ",".join(terms[:5])}
    return {
        "niche": key,
        "label": profile["label"],
        "date": day.isoformat(),
        "terms": terms,
        "term_details": ordered,
        "seasonal_context": [SEASON_LABELS[season] for season in seasons],
        "trend_links": [
            {
                "source": "google_trends",
                "label": "Google Trends — Brasil",
                "url": f"{TRENDS_EXPLORE}?{urlencode(params)}",
                "status": "manual_review_required",
                "note": "Comparar interesse por pesquisa; não comprova vendas.",
            },
            {
                "source": "tiktok_creative_center",
                "label": "TikTok Creative Center — tendências",
                "url": CREATIVE_CENTER,
                "help_url": CREATIVE_CENTER_HELP,
                "status": "manual_review_required",
                "note": "Selecionar Brasil, setor e período; não comprova vendas.",
            },
        ],
        "note": "Consultas são hipóteses editoriais; sazonalidade aproximada, não ranking de vendas.",
    }


class _RadarAPIError(Exception):
    """Mensagem pública segura: sem URL, chave, resposta crua ou stack trace."""

    def __init__(self, safe_message: str, *, terminal: bool = False):
        super().__init__(safe_message)
        self.terminal = terminal


def _response_error(payload: Any, status_code: int | None = None) -> _RadarAPIError:
    error = payload.get("error", {}) if isinstance(payload, dict) else {}
    if not isinstance(error, dict):
        error = {}
    status_code = status_code or error.get("code")
    raw_errors = error.get("errors")
    error_items = raw_errors if isinstance(raw_errors, list) else []
    reasons = {
        item.get("reason")
        for item in error_items
        if isinstance(item, dict) and isinstance(item.get("reason"), str)
    }
    if reasons.intersection({"quotaExceeded", "dailyLimitExceeded", "rateLimitExceeded", "userRateLimitExceeded"}) or status_code == 429:
        return _RadarAPIError("Limite ou cota da API do YouTube atingido.", terminal=True)
    if status_code in (401, 403):
        return _RadarAPIError("API do YouTube recusou acesso; confira ativação, permissões e restrições da chave.", terminal=True)
    if status_code == 400:
        return _RadarAPIError("API do YouTube rejeitou a consulta; confira a configuração da chave.", terminal=True)
    return _RadarAPIError("API do YouTube não respondeu com sucesso.")


# Callback injetável para testes: (resource, params_without_key, api_key) -> dict.
def _http_get(resource: str, params: dict[str, Any], api_key: str) -> dict[str, Any]:
    url = f"{YOUTUBE_API_BASE}/{resource}?{urlencode(params)}"
    # Nunca coloque a chave na URL, nos resultados ou nas mensagens de erro.
    request = Request(url, headers={"X-Goog-Api-Key": api_key, "Accept": "application/json"})
    try:
        with urlopen(request, timeout=_TIMEOUT_SECONDS) as response:
            payload = json.load(response)
    except HTTPError as exc:
        # Interpretar somente códigos e motivos conhecidos, nunca expor corpo cru.
        try:
            body = json.loads(exc.read(65536))
        except (ValueError, OSError):
            body = {}
        raise _response_error(body, exc.code) from None
    except (URLError, TimeoutError, OSError, ValueError):
        raise _RadarAPIError("Falha de conexão ou resposta inválida da API do YouTube.") from None
    if not isinstance(payload, dict):
        raise _RadarAPIError("Resposta inválida da API do YouTube.")
    if "error" in payload:
        raise _response_error(payload)
    return payload


def _call(
    http_get: Callable[[str, dict[str, Any], str], dict[str, Any]],
    resource: str,
    params: dict[str, Any],
    api_key: str,
) -> dict[str, Any]:
    try:
        payload = http_get(resource, params, api_key)
    except _RadarAPIError:
        raise
    except Exception:
        # Também protege callbacks integrados que possam lançar mensagens com a chave.
        raise _RadarAPIError("Não foi possível consultar a API do YouTube.") from None
    if not isinstance(payload, dict):
        raise _RadarAPIError("Resposta inválida da API do YouTube.")
    if "error" in payload:
        raise _response_error(payload)
    if not isinstance(payload.get("items"), list):
        raise _RadarAPIError("API do YouTube retornou itens em formato inesperado.")
    return payload


def _mapping(value: Any) -> dict[str, Any]:
    return value if isinstance(value, dict) else {}


def _text(value: Any) -> str:
    return unescape(value) if isinstance(value, str) else ""


def _thumbnail(snippet: dict[str, Any]) -> str | None:
    thumbnails = _mapping(snippet.get("thumbnails"))
    for size in ("high", "medium", "default"):
        url = _mapping(thumbnails.get(size)).get("url")
        if isinstance(url, str) and url.startswith("https://"):
            return url
    return None


def _count(value: Any) -> int | None:
    try:
        if isinstance(value, bool):
            return None
        number = int(value)
        return number if number >= 0 else None
    except (ValueError, TypeError, OverflowError):
        return None


def _candidate(item: Any, niche: str, term: str) -> dict[str, Any] | None:
    item = _mapping(item)
    video_id = _mapping(item.get("id")).get("videoId")
    if not isinstance(video_id, str) or not _VIDEO_ID.fullmatch(video_id):
        return None
    snippet = _mapping(item.get("snippet"))
    return {
        "id": video_id,
        "niche": niche,
        "url": f"https://www.youtube.com/watch?v={video_id}",
        "title": _text(snippet.get("title")),
        "channel_id": _text(snippet.get("channelId")),
        "channel_title": _text(snippet.get("channelTitle")),
        "published_at": _text(snippet.get("publishedAt")),
        "description": _text(snippet.get("description")),
        "thumbnail_url": _thumbnail(snippet),
        "matched_terms": [term],
        "source": "youtube_data_api_v3",
        "view_count": None,
        "like_count": None,
        "comment_count": None,
        "duration_iso": None,
        "reported_license": None,
        "metadata_enriched": False,
        "reuse_rights": "unverified",
        "can_download": False,
        "research_only": True,
    }


def _enrich(
    candidates: dict[str, dict[str, Any]],
    http_get: Callable[[str, dict[str, Any], str], dict[str, Any]],
    api_key: str,
) -> list[str]:
    warnings: list[str] = []
    ids = list(candidates)
    for start in range(0, len(ids), 50):
        batch = ids[start:start + 50]
        params = {
            "part": "statistics,contentDetails,status",
            "id": ",".join(batch),
        }
        try:
            payload = _call(http_get, "videos", params, api_key)
        except _RadarAPIError as exc:
            warnings.append(f"Metadados adicionais não disponíveis. {exc}")
            if exc.terminal:
                break
            continue
        seen: set[str] = set()
        for item in payload["items"]:
            video_id = _mapping(item).get("id")
            if not isinstance(video_id, str) or video_id not in candidates or video_id not in batch:
                continue
            seen.add(video_id)
            stats = _mapping(item.get("statistics"))
            details = _mapping(item.get("contentDetails"))
            status = _mapping(item.get("status"))
            candidates[video_id].update(
                {
                    "view_count": _count(stats.get("viewCount")),
                    "like_count": _count(stats.get("likeCount")),
                    "comment_count": _count(stats.get("commentCount")),
                    "duration_iso": _text(details.get("duration")) or None,
                    "reported_license": _text(status.get("license")) or None,
                    "metadata_enriched": True,
                }
            )
            # Mesmo licença relatada não equivale a autorização de download/reuso.
        if len(seen) != len(batch):
            warnings.append("Alguns vídeos não retornaram metadados adicionais.")
    return warnings


def search_youtube_candidates(
    niche: str,
    api_key: str | None,
    *,
    max_results_per_term: int = 5,
    max_terms: int = 4,
    today: date | None = None,
    http_get: Callable[[str, dict[str, Any], str], dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Pesquisa metadados e retorna candidatos deduplicados, sem mídia.

    Requer chave própria do usuário, API YouTube Data v3 habilitada.
    Pesquisa vídeos publicados nos últimos 90 dias (uma página por termo).
    Ordem é relevância fornecida pelo YouTube, não ranking de vendas.
    O callback opcional permite testes sem rede.
    """
    max_results_per_term = _bounded_int(
        max_results_per_term, minimum=1, maximum=_MAX_RESULTS_PER_TERM, field="max_results_per_term"
    )
    day = _as_day(today)
    plan = build_search_plan(niche, today=day, max_terms=max_terms)
    key = api_key.strip() if isinstance(api_key, str) else ""
    result: dict[str, Any] = {
        "niche": plan["niche"],
        "plan": plan,
        "source": "youtube_data_api_v3",
        "status": "missing_api_key" if not key else "ok",
        "candidates": [],
        "warnings": [],
        "search_requests": 0,
        "successful_search_requests": 0,
        "research_only": True,
        "note": "Resultados são referências públicas, não prova de vendas nem autorização de reuso.",
        "documentation_url": YOUTUBE_DOCS,
    }
    if not key:
        result["warnings"].append("Informe uma chave própria da API oficial YouTube Data v3 para buscar vídeos.")
        return result
    fetch = http_get or _http_get
    published_after = datetime.combine(day - timedelta(days=90), datetime.min.time(), tzinfo=timezone.utc)
    candidates: dict[str, dict[str, Any]] = {}
    warnings: list[str] = result["warnings"]
    terminal_error = False
    for term in plan["terms"]:
        params = {
            "part": "snippet",
            "type": "video",
            "q": term,
            "maxResults": max_results_per_term,
            "order": "relevance",
            "regionCode": "BR",
            "relevanceLanguage": "pt",
            "safeSearch": "moderate",
            "publishedAfter": published_after.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        result["search_requests"] += 1
        try:
            payload = _call(fetch, "search", params, key)
        except _RadarAPIError as exc:
            warnings.append(f"Consulta «{term}»: {exc}")
            if exc.terminal:
                terminal_error = True
                break
            continue
        result["successful_search_requests"] += 1
        for item in payload["items"]:
            candidate = _candidate(item, plan["niche"], term)
            if candidate is None:
                continue
            video_id = candidate["id"]
            if video_id not in candidates:
                candidates[video_id] = candidate
            elif term not in candidates[video_id]["matched_terms"]:
                candidates[video_id]["matched_terms"].append(term)
    if candidates and not terminal_error:
        warnings.extend(_enrich(candidates, fetch, key))
    if result["successful_search_requests"] == 0:
        result["status"] = "unavailable"
    elif warnings:
        result["status"] = "partial"
    if not candidates and result["status"] == "ok":
        warnings.append("Nenhum candidato encontrado. Isso não comprova ausência de demanda.")
    result["candidates"] = list(candidates.values())
    return result
