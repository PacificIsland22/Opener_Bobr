import json
import re
import urllib.request
from datetime import datetime, timezone, timedelta

FIREBASE_URL = "https://firebasedatabase.app"
MARKET_PRICES_URL = "https://csgo.com"
USD_RUB_RATE = 95.0

WEAR_MAP_EN = {
    "Factory New": 0,
    "Minimal Wear": 1,
    "Field-Tested": 2,
    "Well-Worn": 3,
    "Battle-Scarred": 4,
}

WEAR_MAP_RU = {
    "Прямо с завода": 0,
    "Немного поношенное": 1,
    "После полевых испытаний": 2,
    "Поношенное": 3,
    "Закалённое в боях": 4,
}

WEAPON_RU_TO_EN = {
    "Штык-нож": "Bayonet",
    "Штык-нож M9": "M9 Bayonet",
    "Керамбит": "Karambit",
    "Нож-бабочка": "Butterfly Knife",
    "Складной нож": "Flip Knife",
    "Нож с лезвием-крюком": "Gut Knife",
    "Охотничий нож": "Huntsman Knife",
    "Фальшион": "Falchion Knife",
    "Нож Боуи": "Bowie Knife",
    "Тычковые ножи": "Shadow Daggers",
    "Медвежий нож": "Ursus Knife",
    "Наваха": "Navaja Knife",
    "Стилет": "Stiletto Knife",
    "Коготь": "Talon Knife",
    "Классический нож": "Classic Knife",
    "Паракорд-нож": "Paracord Knife",
    "Нож выживания": "Survival Knife",
    "Нож «Бродяга»": "Nomad Knife",
    "Скелетный нож": "Skeleton Knife",
    "Кукри": "Kukri Knife",
    "Перчатки «Бладхаунд»": "Bloodhound Gloves",
    "Водительские перчатки": "Driver Gloves",
    "Обмотки рук": "Hand Wraps",
    "Мотоциклетные перчатки": "Moto Gloves",
    "Перчатки спецназа": "Specialist Gloves",
    "Спортивные перчатки": "Sport Gloves",
    "Перчатки «Гидра»": "Hydra Gloves",
    "Перчатки «Сломанный клык»": "Broken Fang Gloves",
    "Автомат «Галиль»": "Galil AR",
    "ПП-19 «Бизон»": "PP-Bizon",
    "Негев": "Negev",
    "Обрез": "Sawed-Off",
    "Револьвер R8": "R8 Revolver",
}


def fetch_json(url: str):
    req = urllib.request.Request(url, headers={"User-Agent": "BL2-PriceUpdater/1.0"})
    with urllib.request.urlopen(req, timeout=45) as resp:
        return json.loads(resp.read().decode("utf-8"))


def put_firebase(node: str, payload):
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        f"{FIREBASE_URL}/{node}.json",
        data=data,
        headers={"Content-Type": "application/json"},
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        return resp.status


def normalize_key(text: str) -> str:
    return re.sub(r"\s+", " ", text.strip().lower())


def main():
    print("Загрузка OpenerCatalog.json...")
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

    print(f"Предметов в каталоге: {len(items_by_id)}")

    lookup = {}
    for item_id, it in items_by_id.items():
        slot_ru = it.get("slotName", "")
        skin_ru = it.get("name", "")
        kind = it.get("kind", 0)
        slot_en = WEAPON_RU_TO_EN.get(slot_ru, slot_ru)
        prefix = "★ " if kind in (1, 2) else ""

        if skin_ru == "Без названия" and kind == 1:
            key = normalize_key(f"★ {slot_en}")
            lookup[key] = item_id
        else:
            key = normalize_key(f"{prefix}{slot_en} | {skin_ru}")
            lookup[key] = item_id

    print("Загрузка актуальных цен CS2 в рублях...")
    market_data = fetch_json(MARKET_PRICES_URL)
    raw_items = market_data.get("items", [])
    print(f"Получено позиций с рынка: {len(raw_items)}")

    book_map = {}
    matched_count = 0

    for row in raw_items:
        hash_name = row.get("market_hash_name", "")
        try:
            price_rub = float(row.get("price", 0))
        except (ValueError, TypeError):
            continue
        if price_rub <= 0 or not hash_name:
            continue

        is_stat = "StatTrak™" in hash_name
        clean = hash_name.replace("StatTrak™ ", "").strip()

        wear_idx = 5
        m = re.search(r"\(([^()]+)\)\s*$", clean)
        if m:
            wear_str = m.group(1)
            if wear_str in WEAR_MAP_EN:
                wear_idx = WEAR_MAP_EN[wear_str]
                clean = clean[: m.start()].strip()
            elif wear_str in WEAR_MAP_RU:
                wear_idx = WEAR_MAP_RU[wear_str]
                clean = clean[: m.start()].strip()

        item_id = lookup.get(normalize_key(clean))
        if not item_id:
            continue

        if item_id not in book_map:
            book_map[item_id] = {
                "id": item_id,
                "prices": [{"rub": 0, "usd": 0, "source": 0} for _ in range(6)],
                "statPrices": [{"rub": 0, "usd": 0, "source": 0} for _ in range(6)],
            }

        target_arr = book_map[item_id]["statPrices"] if is_stat else book_map[item_id]["prices"]
        target_arr[wear_idx] = {
            "rub": round(price_rub, 2),
            "usd": round(price_rub / USD_RUB_RATE, 2),
            "source": 4,
        }
        matched_count += 1

    msk_now = datetime.now(timezone(timedelta(hours=3)))
    stamp = msk_now.strftime("%Y-%m-%d %H:%M MSK")

    price_book = {
        "source": "Market.CSGO RUB (auto)",
        "snapshot": stamp,
        "entries": list(book_map.values()),
    }

    print(f"Сопоставлено цен: {matched_count}, уникальных скинов обновлено: {len(book_map)}")
    st1 = put_firebase("live_prices", price_book)
    st2 = put_firebase("live_prices_meta", {"updated_at": stamp, "count": len(book_map)})
    print(f"Загружено в Firebase: HTTP {st1} / {st2} ({stamp})")


if __name__ == "__main__":
    main()
