import gzip
import json
import re
import urllib.request
from datetime import datetime, timezone, timedelta

FIREBASE_URL = "https://bobr-opener-default-rtdb.europe-west1.firebasedatabase.app"
PRICES_URL = "https://market.csgo.com/api/v2/prices/class_instance/RUB.json"
CURRENCIES_URL = "https://csgo.com"

WEAR_MAP_RU = {
    "Прямо с завода": 0,
    "Немного поношенное": 1,
    "После полевых испытаний": 2,
    "Поношенное": 3,
    "Закалённое в боях": 4,
    "Закаленное в боях": 4,
}

WEAR_MAP_EN = {
    "Factory New": 0,
    "Minimal Wear": 1,
    "Field-Tested": 2,
    "Well-Worn": 3,
    "Battle-Scarred": 4,
}


def fetch_json(url: str):
    req = urllib.request.Request(
        url,
        headers={
            "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) BL2-PriceUpdater/1.0",
            "Accept": "application/json",
            "Accept-Encoding": "gzip",
        },
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8"))


def put_firebase(node: str, payload):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{FIREBASE_URL}/{node}.json",
        data=data,
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=60) as resp:
        return resp.status


def normalize_ru(text: str) -> str:
    t = text.strip().lower()
    t = t.replace("ё", "е").replace("«", '"').replace("»", '"')
    t = re.sub(r"\s+", " ", t)
    return t


def get_usd_rub_rate() -> float:
    try:
        arr = fetch_json(CURRENCIES_URL)
        for row in arr:
            if row.get("from") == "USD" and row.get("to") == "RUB":
                val = float(row.get("rate", 0))
                if val > 20:
                    return val
    except Exception:
        pass
    return 85.0


def main():
    usd_rub = get_usd_rub_rate()
    print(f"Курс USD -> RUB: {usd_rub:.2f}")

    # 1. Загружаем локальный OpenerCatalog.json и строим словарь по русскому названию
    with open("OpenerCatalog.json", "r", encoding="utf-8") as f:
        catalog = json.load(f)

    items_by_id = {}
    for it in catalog.get("items", []):
        if it and it.get("id"):
            items_by_id[it["id"]] = it
    for group_key in ("cases", "collections", "terminals"):
        for container in catalog.get(group_key, []):
            for it in container.get("items", []):
                if it and it.get("id"):
                    items_by_id[it["id"]] = it

    ru_lookup = {}
    for item_id, it in items_by_id.items():
        slot_ru = it.get("slotName", "")
        skin_ru = it.get("name", "")
        kind = it.get("kind", 0)
        prefix = "★ " if kind in (1, 2) else ""

        if skin_ru == "Без названия" and kind == 1:
            ru_lookup[normalize_ru(f"★ {slot_ru}")] = item_id
        else:
            ru_lookup[normalize_ru(f"{prefix}{slot_ru} | {skin_ru}")] = item_id

    print(f"Предметов в каталоге BL2: {len(items_by_id)}")

    # 2. Загружаем прайс class_instance/RUB.json
    print("Загрузка прайс-листа Market.CSGO (class_instance/RUB)...")
    data = fetch_json(PRICES_URL)
    raw_items = data.get("items", {})
    if isinstance(raw_items, list):
        iterable = raw_items
    else:
        iterable = raw_items.values()

    book_map = {}
    matched = 0

    for row in iterable:
        if not isinstance(row, dict):
            continue
        ru_name = row.get("ru_name", "")
        hash_name = row.get("market_hash_name", "")
        if not ru_name:
            continue
        if "Сувенирный" in ru_name or "Souvenir" in hash_name:
            continue

        try:
            cur_price = float(row.get("price") or 0)
            avg_price = float(row.get("avg_price") or 0)
        except (ValueError, TypeError):
            continue

        # Используем сглаженную цену, чтобы единичные выбросы не ломали рынок
        if avg_price > 0 and cur_price > 0:
            price_rub = min(cur_price, avg_price * 1.35)
        else:
            price_rub = cur_price or avg_price

        if price_rub <= 0:
            continue

        is_stat = ("StatTrak™" in ru_name) or ("StatTrak™" in hash_name)
        clean_ru = ru_name.replace("StatTrak™ ", "").strip()

        wear_idx = 5  # Без износа / Vanilla
        m = re.search(r"\(([^()]+)\)\s*$", clean_ru)
        if m:
            w_str = m.group(1).strip()
            if w_str in WEAR_MAP_RU:
                wear_idx = WEAR_MAP_RU[w_str]
                clean_ru = clean_ru[: m.start()].strip()
            elif w_str in WEAR_MAP_EN:
                wear_idx = WEAR_MAP_EN[w_str]
                clean_ru = clean_ru[: m.start()].strip()

        item_id = ru_lookup.get(normalize_ru(clean_ru))
        if not item_id:
            continue

        if item_id not in book_map:
            book_map[item_id] = {
                "id": item_id,
                "prices": [{"rub": 0, "usd": 0, "source": 0} for _ in range(6)],
                "statPrices": [{"rub": 0, "usd": 0, "source": 0} for _ in range(6)],
            }

        target = book_map[item_id]["statPrices"] if is_stat else book_map[item_id]["prices"]
        prev_rub = target[wear_idx]["rub"]
        if prev_rub <= 0 or price_rub < prev_rub:
            target[wear_idx] = {
                "rub": round(price_rub, 2),
                "usd": round(price_rub / usd_rub, 2),
                "source": 4,
            }
            matched += 1

    msk_now = datetime.now(timezone(timedelta(hours=3)))
    stamp = msk_now.strftime("%Y-%m-%d %H:%M MSK")

    price_book = {
        "source": "Market.CSGO RUB (auto)",
        "snapshot": stamp,
        "entries": list(book_map.values()),
    }

    print(f"Готово! Сопоставлено цен: {matched}, обновлено скинов: {len(book_map)}")
    st1 = put_firebase("live_prices", price_book)
    st2 = put_firebase("live_prices_meta", {"updated_at": stamp, "count": len(book_map)})
    print(f"Записано в Firebase: HTTP {st1} / {st2} ({stamp})")


if __name__ == "__main__":
    main()
