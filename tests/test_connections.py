"""Connected apps, and ordering food by talking. Practice only: Swiggy is never contacted. Run: python -m unittest tests.test_connections -v"""
from __future__ import annotations

import json
import re
import unittest
from urllib.parse import parse_qs, urlparse

from personal_ai.db import execute, query, query_one
from personal_ai.desk import mail
from personal_ai.sections import ops
from personal_ai.web import connections, foodtalk, shops, swiggy
from personal_ai.web.services import ServiceError
from tests.test_talk import Script, TalkBase, use

P = "/desk/connections"
ADDRESS = "12 Practice Street"


class Base(TalkBase):
    def setUp(self):
        super().setUp()
        key = mail.new_key()
        for obj in {id(x): x for x in (self.app.state.settings, self.deps.settings)}.values():
            self.addCleanup(object.__setattr__, obj, "mail_key", obj.mail_key)
            object.__setattr__(obj, "mail_key", key)
        for kept in (foodtalk._seen, swiggy._carts, swiggy._orders):
            kept.clear()

    def go(self, url, client=None):
        return (client or self.client).get(url, follow_redirects=False)

    def connect(self, client=None, allow="yes"):
        to = self.post(P + "/swiggy", {}, client=client).headers["location"]
        q = {k: v[0] for k, v in parse_qs(urlparse(to).query).items()}
        self.assertIn("not Swiggy", self.go(to, client).text)
        back = self.post(P + "/practice", {"state": q["state"], "challenge": q["code_challenge"], "allow": allow}, client=client).headers["location"]
        return self.go(back, client), back

    def orders(self):
        return [r["status"] for r in query(self.conn, "SELECT status FROM core.orders WHERE user_id = %s ORDER BY status", (self.user["id"],))]

    def ai(self, *replies):
        script, old = Script(*[r if isinstance(r, str) else [use(r[0], **r[1])] for r in replies]), self.deps.llm_factory
        self.deps.llm_factory = lambda: script
        self.addCleanup(setattr, self.deps, "llm_factory", old)
        return script

    def dosa(self, count=2, **more):
        """Find a dosa and get to the question."""
        script = self.ai(("find_food", {"dish": "paneer dosa", "veg_only": False}), "Paneer Dosa, number 1?", ("order_food", {"dishes": [{"number": 1, "count": count}], "address": "", **more}), "Hm.")
        found = self.say("I want a paneer dosa")
        return found, self.say("yes, that one please, two of them"), script


class Connecting(Base):
    def test_connect_and_disconnect(self):
        self.assertIn("Connect Swiggy for practice", self.client.get(P).text)
        r, _ = self.connect()
        self.assertEqual(r.headers["location"], P + "?msg=app_connected")
        row = query_one(self.conn, "SELECT * FROM core.connections WHERE user_id = %s", (self.user["id"],))
        self.assertNotIn("practice-", row["secret"])            # encrypted
        self.assertTrue(row["practice"])
        page = self.client.get(P).text
        self.assertIn("Disconnect Swiggy", page)
        self.assertNotIn(row["secret"], page)
        self.post(P + "/swiggy/limit", {"most": "300"})
        self.assertEqual(self.post(P + "/swiggy/limit", {"most": "99999"}).status_code, 400)
        self.assertEqual(query_one(self.conn, "SELECT most FROM core.connections WHERE user_id = %s", (self.user["id"],))["most"], 300)
        self.post(P + "/swiggy/delete", {})
        self.assertIsNone(query_one(self.conn, "SELECT 1 AS x FROM core.connections WHERE user_id = %s", (self.user["id"],)))

    def test_only_their_own_button_connects(self):
        r, _ = self.connect(allow="no")
        self.assertIn("didn&#39;t allow it", r.text)
        _, back = self.connect()
        self.post(P + "/swiggy/delete", {})
        self.assertEqual(self.go(back).status_code, 400)          # the same link again
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.post(P + "/swiggy", {}, client=other)
        self.assertEqual(self.go(back, other).status_code, 400)   # somebody else's code
        state = re.sub("state=[^&]+", "state=x", back)
        self.post(P + "/swiggy", {})
        self.assertEqual([self.go(u).status_code for u in (state, P + "/back", P + "/back?state=x&code=y")], [400] * 3)
        self.assertEqual(query(self.conn, "SELECT 1 FROM core.connections"), [])
        self.assertEqual(self.client.post(P + "/swiggy", data={}, follow_redirects=False).status_code, 400)      # without the page's own token
        self.assertIn(self.go(P, self.new_client()).status_code, (303, 307, 401))


class Ordering(Base):
    def setUp(self):
        super().setUp()
        self.connect()

    def test_find_choose_yes_and_only_once(self):
        found, asked, script = self.dosa()
        self.assertEqual([(d["number"], d["name"]) for d in found["screen"]["items"]], [(1, "Paneer Dosa")])
        self.assertIn("2 Paneer Dosa, from Practice Dosa House. 366 rupees with delivery and tax, paid on delivery. It takes about 30 to 35 minutes. To: 12 Practice Street, Pune. Shall I order it?", asked["say"])
        self.assertTrue(asked["private"])
        self.assertEqual((asked["card"]["yes"], self.orders(), swiggy._orders), ("Yes, order it", ["waiting"], {}))
        done = self.say("yes", asked)
        self.assertIn("Nothing was really ordered", done["say"])
        self.assertEqual(done["done"]["detail"], "2 Paneer Dosa, from Practice Dosa House")
        self.assertIn("already went through", self.say("yes", asked)["say"])
        self.assertEqual((self.orders(), len(swiggy._orders[str(self.user["id"])])), (["placed"], 1))
        self.assertNotIn(ADDRESS, json.dumps(script.talks, default=str))
        more = self.ai(("food_status", {}), "It's being made.")
        self.say("where is my food")
        self.assertIn("The restaurant is making it", json.dumps(more.talks[1], default=str))
        self.assertIn("2 Paneer Dosa", self.client.get(P).text)

    def test_no_and_other_words_order_nothing(self):
        _, asked, _ = self.dosa()
        self.assertEqual(self.say("no", asked)["say"], "Okay, I didn't order anything.")
        self.assertIn("too old or has changed", self.say("yes", asked)["say"])
        _, asked, _ = self.dosa()
        changed = json.loads(json.dumps(asked))
        changed["pending"]["key"] = "0" * 64
        self.say("yes", changed)
        execute(self.conn, "UPDATE core.orders SET created_at = now() - interval '20 minutes' WHERE status = 'waiting'")
        self.say("yes", asked)
        self.assertEqual((self.orders(), swiggy._orders), (["dropped", "waiting"], {}))

    def test_the_limit_and_one_restaurant(self):
        execute(self.conn, "UPDATE core.connections SET most = 200")
        _, r, script = self.dosa()
        self.assertNotIn("pending", r)
        self.assertIn("their limit for one order is 200 rupees", json.dumps(script.talks[-1], default=str))
        execute(self.conn, "UPDATE core.connections SET most = 1000")
        script = self.ai(("find_food", {"dish": "pizza", "veg_only": True}), "Which?", ("order_food", {"dishes": [{"number": 1, "count": 1}, {"number": 2, "count": 1}], "address": "work"}), "One place only.",
                         ("order_food", {"dishes": [{"number": 99, "count": 1}], "address": ""}), "Sorry.", ("order_food", {"dishes": [{"number": 2, "count": 1}], "address": "work"}))
        self.assertEqual([d["number"] for d in self.say("a veg pizza")["screen"]["items"]], [2, 3])      # the dosa keeps its number
        self.assertNotIn("pending", self.say("the dosa and the pizza"))
        self.assertNotIn("pending", self.say("number 99"))
        self.assertIn("To: Practice Tech Park", self.say("the pizza to work")["say"])
        self.assertEqual(self.orders(), ["waiting"])

    def test_at_most_three_are_read_out(self):
        script = self.ai(("find_food", {"dish": "", "veg_only": False}), "What?", ("find_food", {"dish": "food", "veg_only": False}), "These.")
        self.say("I'm hungry")
        self.assertEqual(len(self.say("any food")["screen"]["items"]), 5)
        told = json.dumps(script.talks[-1]["messages"][-1], default=str)
        self.assertEqual((told.count("- number"), "2 more on the screen" in told), (3, True))

    def test_the_delivery_time(self):
        self.assertEqual([foodtalk._wait(x) for x in ("30-35 MINS", "25 mins", "", None, "soon")], ["about 30 to 35 minutes", "about 25 minutes", "", "", ""])

    def test_orders_are_encrypted_and_can_be_deleted(self):
        _, asked, _ = self.dosa()
        self.say("yes", asked)
        row = query_one(self.conn, "SELECT * FROM core.orders WHERE user_id = %s", (self.user["id"],))
        self.assertFalse({"place", "items", "total", "address_id", "payment", "outside_id"} & set(row))
        self.assertNotIn("Dosa", str(row))
        opened = connections.unseal(self.deps.settings, self.user["id"], row["details"])
        self.assertEqual((opened["place"], opened["items"][0]["count"]), ("Practice Dosa House", 2))
        self.assertIsNone(connections.unseal(self.deps.settings, "somebody else", row["details"]))
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.post(P + "/orders/delete", {}, client=other)
        self.assertEqual(self.orders(), ["placed"])
        _, asked, _ = self.dosa()
        self.assertIn("Delete my orders", self.client.get(P).text)
        self.assertEqual(self.post(P + "/orders/delete", {}).headers["location"], P + "?msg=orders_deleted")
        self.assertEqual((self.orders(), swiggy._orders), ([], {}))
        self.assertNotIn("Your orders", self.client.get(P).text)
        self.assertIn("too old or has changed", self.say("yes", asked)["say"])
        self.assertEqual(swiggy._orders, {})
        execute(self.conn, "INSERT INTO core.orders (user_id, app, practice, status, details, seen_key) VALUES (%s, 'swiggy', true, 'placed', 'broken', 'x')", (self.user["id"],))
        self.assertIn("An older order", self.client.get(P).text)

    def test_buttons_that_open_an_app(self):
        found, _, _ = self.dosa()
        self.assertEqual(found["screen"]["real"]["link"], "https://www.swiggy.com/search?query=paneer+dosa")
        self.post(P + "/swiggy/delete", {})                    # they need no connection
        script = self.ai(("open_app", {"app": "Swiggy", "item": "dal & rice?x=1"}), "Press the button.")
        r = self.say("get me real dal and rice")
        self.assertEqual((r["screen"]["kind"], r["screen"]["app"], r["screen"]["link"]), ("open", "Swiggy", "https://www.swiggy.com/search?query=dal+%26+rice%3Fx%3D1"))
        names = [x["name"] for x in script.talks[0]["tools"]]
        self.assertIn("open_app", names)
        self.assertNotIn("order_food", names)
        self.assertIn("Apps I can open", self.client.get(P).text)

    def test_which_shop_and_country(self):
        def go(app, item="milk", country="", zone="Asia/Kolkata"):
            shown = []
            told = shops.open_app(shown.append, {"timezone": zone}, app, item, country)
            return shown[0]["screen"]["link"], told
        self.assertEqual(go("Amazon")[0], "https://www.amazon.in/s?k=milk")
        self.assertEqual(go("Amazon", zone="Europe/London")[0], "https://www.amazon.co.uk/s?k=milk")
        self.assertEqual(go("Amazon", country="Canada")[0], "https://www.amazon.ca/s?k=milk")
        self.assertRaisesRegex(Exception, "Which country", go, "Amazon", zone="Asia/Tokyo")
        link, told = go("Zomato", "pizza")
        self.assertEqual(link, "https://www.zomato.com/")
        self.assertIn("have to search", told)
        self.assertIn("button Open Zomato is", told)
        self.assertIn("works in United States, Canada", go("Instacart")[1])
        self.assertNotIn("elsewhere", go("Instacart", zone="America/Toronto")[1])
        for app, item in (("evil.example", "milk"), ("Swiggy", "  ")):
            self.assertRaises(Exception, go, app, item)
        for app in shops.SHOPS:
            self.assertRegex(go(app, "a/../b#c\n")[0], r"^https://(www\.)?[a-z]+\.(com|in)/[a-zA-Z0-9/?=.%+]*$")

    def test_a_tap_needs_no_ai(self):
        self.dosa()
        script = self.ai()
        self.assertIn("1 Paneer Dosa", self.say("Order number 1")["say"])
        self.assertEqual(script.talks, [])

    def test_when_the_answer_is_unclear(self):
        calls, fails = [], {}

        class Shaky(swiggy.Practice):
            def call(self, tool, args):
                calls.append(tool)
                how = fails.get(tool)
                if how == "after":
                    super().call(tool, args)
                if how:
                    raise how if isinstance(how, Exception) else TimeoutError()
                return super().call(tool, args)
        self.deps.extra["swiggy"] = Shaky
        self.addCleanup(self.deps.extra.pop, "swiggy", None)
        for how, said, status in (("after", "practice order is placed", "placed"), ("before", "can't tell whether", "unsure"), (ServiceError(409, "The restaurant closed."), "closed. So it isn't ordered", "failed")):
            fails.clear()
            _, asked, _ = self.dosa()
            calls.clear()
            fails["place_food_order"] = how
            self.assertIn(said, self.say("yes, order it", asked)["say"])
            got = query_one(self.conn, "SELECT status FROM core.orders WHERE id = %s", (asked["pending"]["id"],))["status"]
            self.assertEqual((calls.count("place_food_order"), got), (1, status))

    def test_a_new_price_the_stop_and_a_disconnect(self):
        _, asked, _ = self.dosa()
        dish = swiggy.MENU[0]
        self.addCleanup(dish.update, price=dish["price"])
        ops.stop(self.conn)
        self.assertIn("stopped", self.say("yes", asked)["say"])
        ops.resume(self.conn)
        dish["price"] = 200
        self.assertIn("The price changed to 450 rupees", self.say("yes", asked)["say"])
        _, asked, _ = self.dosa()
        self.post(P + "/swiggy/delete", {})
        self.say("yes", asked)
        self.assertEqual((sorted(self.orders()), swiggy._orders), (["dropped", "failed"], {}))

    def test_others_cannot_say_yes(self):
        _, asked, _ = self.dosa()
        other = self.new_client()
        self.login_html(self.make_user()["email"], client=other)
        self.connect(client=other)
        self.assertIn("too old or has changed", self.say("yes", asked, client=other)["say"])
        self.assertEqual(swiggy._orders, {})


if __name__ == "__main__":
    unittest.main()
