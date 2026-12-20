import urllib.parse
from datetime import datetime, timezone
from typing import List, Optional

import httpx
from fastapi import FastAPI, HTTPException, Query
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

app = FastAPI(
    title="SravnenieCen API",
    description="Бэкенд для агрегатора поиска цен и парсинга предложений маркетплейсов",
    version="1.0.0",
)

# Настройка CORS: разрешаем запросы с GitHub Pages, локального сервера и TWA/APK
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://bossgemeni.github.io",
        "http://localhost",
        "http://localhost:8000",
        "http://127.0.0.1:8000",
        "*",
    ],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


class MarketplaceLink(BaseModel):
    id: str
    name: str
    url: str
    sort_applied: bool = True


class ProductOffer(BaseModel):
    marketplace: str
    title: str
    price: float
    old_price: Optional[float] = None
    discount_percent: Optional[int] = None
    rating: Optional[float] = None
    reviews_count: Optional[int] = None
    url: str
    image_url: Optional[str] = None


class SearchResponse(BaseModel):
    query: str
    timestamp: str
    direct_links: List[MarketplaceLink]
    offers: List[ProductOffer]
    source_status: dict


def build_marketplace_links(query: str) -> List[MarketplaceLink]:
    q = urllib.parse.quote(query.strip())
    return [
        MarketplaceLink(
            id="wb",
            name="Wildberries",
            url=f"https://www.wildberries.ru/catalog/0/search.aspx?search={q}&sort=priceup",
        ),
        MarketplaceLink(
            id="ozon",
            name="Ozon",
            url=f"https://www.ozon.ru/search/?text={q}&sorting=price",
        ),
        MarketplaceLink(
            id="ym",
            name="Яндекс Маркет",
            url=f"https://market.yandex.ru/search?text={q}&how=aprice",
        ),
        MarketplaceLink(
            id="mm",
            name="Мегамаркет",
            url=f"https://megamarket.ru/catalog/?q={q}&sort=1",
        ),
        MarketplaceLink(
            id="ali",
            name="AliExpress",
            url=f"https://aliexpress.ru/wholesale?SearchText={q}&SortType=price_asc",
        ),
        MarketplaceLink(
            id="avito",
            name="Авито",
            url=f"https://www.avito.ru/rossiya?q={q}&s=1",
        ),
        MarketplaceLink(
            id="kuper",
            name="Купер",
            url=f"https://kuper.ru/multisearch?q={q}&sort=price_asc",
        ),
    ]


async def fetch_wb_offers(query: str, limit: int = 6) -> tuple[List[ProductOffer], str]:
    """
    Получает реальные карточки товаров с публичного поискового API Wildberries
    с сортировкой по возрастанию цены (sort=priceup).
    """
    encoded_q = urllib.parse.quote(query.strip())
    url = (
        "https://search.wb.ru/exactmatch/ru/common/v5/search"
        f"?ab_testing=false&appType=1&curr=rub&dest=-1257786&query={encoded_q}"
        "&resultset=catalog&sort=priceup&spp=30&suppressSpellcheck=false"
    )
    headers = {
        "User-Agent": (
            "Mozilla/5.0 (Linux; Android 14; Pixel 8) "
            "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/128.0.0.0 Mobile Safari/537.36"
        ),
        "Accept": "*/*",
        "Origin": "https://www.wildberries.ru",
        "Referer": f"https://www.wildberries.ru/catalog/0/search.aspx?search={encoded_q}",
    }

    offers: List[ProductOffer] = []
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            resp = await client.get(url, headers=headers)
            if resp.status_code != 200:
                return [], f"http_{resp.status_code}"

            data = resp.json()
            products = data.get("data", {}).get("products", [])
            for item in products[:limit]:
                sizes = item.get("sizes", [])
                price_kopecks = None
                basic_kopecks = None
                for sz in sizes:
                    price_info = sz.get("price")
                    if price_info and price_info.get("total"):
                        price_kopecks = price_info.get("total")
                        basic_kopecks = price_info.get("basic")
                        break

                if not price_kopecks:
                    continue

                price_rub = round(price_kopecks / 100, 2)
                old_price_rub = round(basic_kopecks / 100, 2) if basic_kopecks else None
                discount = None
                if old_price_rub and old_price_rub > price_rub:
                    discount = round((1 - price_rub / old_price_rub) * 100)

                nm_id = item.get("id")
                offers.append(
                    ProductOffer(
                        marketplace="Wildberries",
                        title=item.get("name", "Товар без названия"),
                        price=price_rub,
                        old_price=old_price_rub,
                        discount_percent=discount,
                        rating=item.get("reviewRating"),
                        reviews_count=item.get("feedbacks"),
                        url=f"https://www.wildberries.ru/catalog/{nm_id}/detail.aspx",
                    )
                )
        return offers, "ok"
    except Exception as exc:
        return [], f"fallback:{type(exc).__name__}"


@app.get("/")
async def root():
    return {
        "service": "SravnenieCen Backend API",
        "status": "online",
        "docs": "/docs",
    }


@app.get("/health")
async def health_check():
    """Эндпоинт для проверки доступности сервера из PWA (Wake-up / Healthcheck)."""
    return {"status": "ok", "timestamp": datetime.now(timezone.utc).isoformat()}


@app.get("/api/search", response_model=SearchResponse)
async def search_products(
    q: str = Query(..., min_length=1, max_length=120, description="Поисковый запрос товара"),
    limit: int = Query(6, ge=1, le=20, description="Максимум карточек с ценами"),
):
    clean_query = q.strip()
    if not clean_query:
        raise HTTPException(status_code=400, detail="Пустой поисковый запрос")

    direct_links = build_marketplace_links(clean_query)
    wb_offers, wb_status = await fetch_wb_offers(clean_query, limit=limit)

    return SearchResponse(
        query=clean_query,
        timestamp=datetime.now(timezone.utc).isoformat(),
        direct_links=direct_links,
        offers=wb_offers,
        source_status={"wildberries": wb_status},
    )
