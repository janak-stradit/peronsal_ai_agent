"""Swiggy, in practice: a stand-in with the tool names and answers of Swiggy's own service (mcp.swiggy.com/builders/docs).

Everything in it is made up, and nothing leaves this server. Swiggy allows real use only after looking at an app. The real one then
takes the place of Practice: the same call(tool, args), with the person's key in the Authorization header.
"""
from __future__ import annotations

import re
import time

from .services import ServiceError

MAX_CART = 1000                      # Swiggy's own limit for one order, in rupees


class Unclear(Exception):
    """No clear answer. An order may have gone through, so it must never simply be sent again."""


def _dish(id_, place, name, price, veg=True, rating="4.3", stock=1):
    return {"menu_item_id": id_, "restaurant_id": place, "name": name, "price": price, "isVeg": veg, "rating": rating, "inStock": stock}


PLACES = {"r1": "Practice Dosa House", "r2": "Practice Biryani Kitchen", "r3": "Practice Pizza Corner"}
MENU = [_dish("d1", "r1", "Paneer Dosa", 160), _dish("d2", "r1", "Masala Dosa", 120, rating="4.5"), _dish("d3", "r1", "Idli Sambar", 80), _dish("d4", "r1", "Filter Coffee", 50),
        _dish("b1", "r2", "Veg Biryani", 210), _dish("b2", "r2", "Chicken Biryani", 280, False, "4.6"), _dish("b3", "r2", "Paneer Tikka", 240), _dish("b4", "r2", "Gulab Jamun", 70), _dish("b5", "r2", "Mutton Biryani", 380, False, stock=0),
        _dish("p1", "r3", "Margherita Pizza", 250), _dish("p2", "r3", "Paneer Pizza", 320), _dish("p3", "r3", "Chicken Pizza", 360, False), _dish("p4", "r3", "Garlic Bread", 130)]
ADDRESSES = [{"id": "a1", "addressLine": "12 Practice Street, Pune", "addressCategory": "Home"}, {"id": "a2", "addressLine": "Practice Tech Park, Pune", "addressCategory": "Work"}]
_carts: dict[str, dict] = {}         # person: their cart, and what they ordered. In memory only, like all of this
_orders: dict[str, list[dict]] = {}


class Practice:
    def __init__(self, person: str):
        self.person = str(person)

    def call(self, tool: str, args: dict) -> dict:
        return getattr(self, "_" + tool)(**args)

    def _get_addresses(self) -> dict:
        return {"addresses": ADDRESSES, "resolution": {"defaultAddressId": "a1"}}

    def _search_menu(self, query: str, addressId: str, vegFilter: int = 0) -> dict:
        want = [w.rstrip("s") for w in re.findall(r"[a-z]+", query.lower()) if w not in ("food", "some", "and", "with", "veg")]
        rows = [(sum(2 * (w in d["name"].lower()) or w in PLACES[d["restaurant_id"]].lower() for w in want), d) for d in MENU if d["isVeg"] or not vegFilter]
        rows = [(n, d) for n, d in rows if n or not want]
        best = max((n for n, _ in rows), default=0)
        return {"items": [{**d, "restaurant_name": PLACES[d["restaurant_id"]]} for n, d in rows if n == best], "query": query}

    def _update_food_cart(self, restaurantId: str, cartItems: list, addressId: str, restaurantName: str = "") -> dict:
        menu = {d["menu_item_id"]: d for d in MENU if d["restaurant_id"] == restaurantId and d["inStock"]}
        if any(i["menu_item_id"] not in menu for i in cartItems):
            raise ServiceError(409, "One of these is sold out now.")
        _carts[self.person] = {"place": restaurantId, "items": [(menu[i["menu_item_id"]], i["quantity"]) for i in cartItems]}
        return {}

    def _get_food_cart(self, addressId: str) -> dict:
        cart = _carts.get(self.person) or {"place": "", "items": []}
        rows = [{"menu_item_id": d["menu_item_id"], "name": d["name"], "quantity": n, "final_price": d["price"] * n} for d, n in cart["items"]]
        food = sum(r["final_price"] for r in rows)
        tax = round(food * 0.05)
        return {"data": {"restaurant": {"id": cart["place"], "name": PLACES.get(cart["place"], ""), "deliverySubtitle": "30-35 MINS"}, "items": rows,
                         "pricing": {"item_total": food, "delivery_charge": 30 if rows else 0, "taxes_and_charges": tax, "to_pay": food + tax + (30 if rows else 0)}},
                "addressId": addressId, "availablePaymentMethods": ["Cash"]}

    def _place_food_order(self, addressId: str, paymentMethod: str = "Cash") -> dict:
        cart = self._get_food_cart(addressId)["data"]
        if not cart["items"]:
            raise ServiceError(409, "The cart is empty.")
        mine = _orders.setdefault(self.person, [])
        mine.append({"orderId": f"PRACTICE-{int(time.time())}-{len(mine) + 1}", "restaurantName": cart["restaurant"]["name"], "since": time.monotonic()})
        _carts.pop(self.person, None)
        return {"orderId": mine[-1]["orderId"], "status": "CONFIRMED", "normalizedStatus": "success", "estimatedDelivery": "30 minutes"}

    def _get_food_orders(self, addressId: str, activeOnly: bool = False) -> dict:
        return {"orders": [{"orderId": o["orderId"], "restaurantName": o["restaurantName"]} for o in _orders.get(self.person, []) if not activeOnly or time.monotonic() - o["since"] < 1800]}

    def _track_food_order(self, orderId: str) -> dict:
        for o in _orders.get(self.person, []):
            if o["orderId"] == orderId:
                gone = int((time.monotonic() - o["since"]) / 60)
                step = "The restaurant is making it" if gone < 10 else "It's on its way" if gone < 30 else "Delivered"
                return {"orders": [{"orderId": orderId, "title": step, "etaText": f"{30 - gone} minutes" if gone < 30 else "", "orderStatus": step}]}
        return {"orders": []}
