"""Buttons that open another app with the item searched. They order and pay there: nothing is ordered from here, and no account is connected."""
from __future__ import annotations

from urllib.parse import quote_plus

from .services import ServiceError

AMAZON = {"India": "amazon.in", "United States": "amazon.com", "United Kingdom": "amazon.co.uk", "Canada": "amazon.ca"}
# what it is for, where it works, its address, and its search (empty: opens its front page only, as its search couldn't be checked)
SHOPS = {
    "Swiggy": ("restaurant food", "India", "https://www.swiggy.com/", "search?query="),
    "Swiggy Instamart": ("groceries", "India", "https://www.swiggy.com/instamart/", "search?query="),
    "Zomato": ("restaurant food", "India", "https://www.zomato.com/", ""),
    "Blinkit": ("groceries", "India", "https://blinkit.com/", ""),
    "Zepto": ("groceries", "India", "https://www.zepto.com/", ""),
    "Flipkart": ("shopping", "India", "https://www.flipkart.com/", "search?q="),
    "Amazon": ("shopping", ", ".join(AMAZON), "", "s?k="),
    "Instacart": ("groceries", "United States, Canada", "https://www.instacart.com/", "store/s?k="),
    "DoorDash": ("restaurant food", "United States, Canada", "https://www.doordash.com/", ""),
    "Uber Eats": ("restaurant food", "United States, United Kingdom, Canada", "https://www.ubereats.com/", ""),
}
ZONES = {"India": {"Asia/Kolkata", "Asia/Calcutta"}, "United Kingdom": {"Europe/London", "Europe/Belfast", "GB"},
         "Canada": {"America/" + x for x in ("Toronto", "Montreal", "Vancouver", "Edmonton", "Winnipeg", "Halifax", "Regina", "St_Johns", "Moncton", "Whitehorse")},
         "United States": {"America/" + x for x in ("New_York", "Chicago", "Denver", "Los_Angeles", "Phoenix", "Detroit", "Anchorage", "Boise")} | {"Pacific/Honolulu"}}
TOLD = ("You can't order or buy anything real yourself. When they want to, call open_app: a button on their screen opens the app, and they choose, order and pay there. "
        "Never say that it is ordered. If they name no app, use one from their country that fits.")


def country_of(user: dict) -> str:
    return next((c for c, zones in ZONES.items() if (user.get("timezone") or "") in zones), "")


def tool(make) -> dict:
    return make("open_app", "Put a button on their screen that opens a real app for food, groceries or shopping. " + " ".join(f"{n}: {what}, {where}." for n, (what, where, _, _) in SHOPS.items()),
                {"app": {"type": "string", "enum": list(SHOPS)}, "item": {"type": "string", "description": "One thing to search for, in English, such as paneer dosa. If they want several, use the first and tell them to search for the rest there"},
                 "country": {"type": "string", "enum": list(AMAZON), "description": "Only when they named a country or a place in it"}}, ["app", "item"])


def button(app: str, item: str, country: str = "") -> dict:
    """What their screen needs to show it."""
    what, _, home, search = SHOPS[app]
    if app == "Amazon":
        home = f"https://www.{AMAZON[country]}/"
    return {"app": app, "link": home + search + quote_plus(item) if search else home, "searched": bool(search)}


def open_app(show, user: dict, app: str, item: str, country: str) -> str:
    item = " ".join(item.split())[:80]
    if app not in SHOPS:
        raise ServiceError(400, "I have no button for that app. These work: " + ", ".join(SHOPS) + ".")
    if not item:
        raise ServiceError(400, "What would they like? Ask them.")
    country = country if country in AMAZON else country_of(user)
    if app == "Amazon" and not country:
        raise ServiceError(400, "Which country's Amazon: " + ", ".join(AMAZON) + "? Ask them.")
    b = button(app, item, country)
    show({"screen": {"kind": "open", "title": item[:1].upper() + item[1:], **b}})
    where = SHOPS[app][1]
    abroad = f" {app} works in {where}, so say so in case they are elsewhere." if country not in where.split(", ") else ""
    return (f"The button {'Open in' if b['searched'] else 'Open'} {app} is on their screen, for {item}. Nothing is ordered. Tell them to press it, and to check the address, choose and pay there."
            + ("" if b["searched"] else f" It opens the front page of {app}, so they have to search for it there. Say that.") + abroad)
