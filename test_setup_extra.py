import itertools, re, unittest
import verify as v

class Fake:
    def __init__(self):
        self.n = itertools.count(500)
        self.roles = [{"id": str(next(self.n)), "name": n} for n in [v.MEMBER, v.NATIONAL, v.MOD, v.BRANCH_BOARD, "Клон София", "Отдел Маркетинг и PR"]]
        self.chans = [{"id": str(next(self.n)), "name": n, "type": 4} for n in ["📌 Начало", "🧩 Отдели", "🔒 Управление", "🏙️ Клон София", "📅 Събития", "📰 Новини", "🤖 AI ментор"]]
        news = next(c for c in self.chans if "Новини" in c["name"])
        self.chans.append({"id": "9001", "name": "политика", "type": 0, "parent_id": news["id"],
                           "permission_overwrites": [{"id": "1", "type": 0, "allow": str(v.VIEW | v.SEND), "deny": "0"}]})
        self.log = []
        self.msgs = []
    def __call__(self, method, path, body=None):
        if path.endswith("/roles") and method == "GET": return self.roles
        if path.endswith("/roles") and method == "POST":
            r = {"id": str(next(self.n)), "name": body["name"]}; self.roles.append(r); return r
        if path.endswith("/channels") and method == "GET": return self.chans
        if path.endswith("/channels") and method == "POST":
            c = {"id": str(next(self.n)), "name": body["name"], "type": body["type"], "parent_id": body.get("parent_id"),
                 "ow": body["permission_overwrites"]}
            self.chans.append(c); return c
        if method == "PATCH" and path.startswith("/channels/"):
            c = next(c for c in self.chans if c["id"] == path.split("/")[2])
            c.update(body); return c
        if method == "PUT" and "/permissions/" in path:
            cid, target = path.split("/")[2], path.split("/")[4]
            c = next(c for c in self.chans if c["id"] == cid)
            ows = [o for o in c.setdefault("permission_overwrites", []) if o["id"] != target]
            ows.append({"id": target, "type": body["type"], "allow": body["allow"], "deny": body["deny"]})
            c["permission_overwrites"] = ows
            return None
        if path == "/users/@me": return {"id": "bot1"}
        if path.startswith("/channels/") and "/messages?" in path and method == "GET":
            return [m for m in self.msgs if m["cid"] == path.split("/")[2]]
        if path.endswith("/messages") and method == "POST":
            m = {"id": str(next(self.n)), "cid": path.split("/")[2], "author": {"id": "bot1"}, "content": body["content"]}
            self.msgs.append(m); return m
        if method == "PUT" and "/pins/" in path:
            next(m for m in self.msgs if m["id"] == path.split("/")[4])["pinned"] = True; return None
        raise AssertionError(path)

class T(unittest.TestCase):
    def test_setup_creates_once(self):
        d = Fake(); v.setup(d, "1"); first = len(d.chans)
        v.setup(d, "1"); self.assertEqual(first, len(d.chans))
        names = {c["name"] for c in d.chans}
        for n in ["верификация", "одобрения", "верификация-лог", "вътрешни-събития", "съветници",
                  "🏙️ Клон Стара Загора", "чат-стара-загора", "Зала Стара Загора"]:
            self.assertIn(n, names)
        self.assertIn("Клон Стара Загора", {r["name"] for r in d.roles})
        ver = next(c for c in d.chans if c["name"] == "верификация")
        self.assertIsNone(ver["parent_id"]); self.assertEqual(ver["position"], 0)
        self.assertEqual(len(d.msgs), 1); self.assertTrue(d.msgs[0]["pinned"])
        self.assertIn("латиница", d.msgs[0]["content"])
        every = next(o for o in ver["ow"] if o["id"] == "1")
        self.assertEqual(int(every["allow"]) & v.SEND, v.SEND)
        self.assertEqual(int(every["allow"]) & v.READ_HISTORY, v.READ_HISTORY)
        self.assertEqual(int(every["deny"]) & v.READ_HISTORY, 0)
        # одобренията са скрити за всички
        ap = next(c for c in d.chans if c["name"] == "одобрения")
        self.assertEqual(int(next(o for o in ap["ow"] if o["id"] == "1")["deny"]) & v.VIEW, v.VIEW)

    def test_hides_categories_from_newcomers(self):
        d = Fake(); v.setup(d, "1")
        def ow(c, target):
            return next((o for o in c.get("permission_overwrites", []) if o["id"] == target), None)
        for name in ["📅 Събития", "📰 Новини", "🤖 AI ментор", "политика"]:
            c = next(c for c in d.chans if c["name"] == name)
            e = ow(c, "1")
            self.assertEqual(int(e["deny"]) & v.VIEW, v.VIEW, name)
            self.assertEqual(int(e["allow"]) & v.VIEW, 0, name)
        pol = next(c for c in d.chans if c["name"] == "политика")
        self.assertEqual(int(ow(pol, "1")["allow"]) & v.SEND, v.SEND)          # другите битове се запазват
        member = next(r["id"] for r in d.roles if r["name"] == v.MEMBER)
        self.assertEqual(int(ow(pol, member)["allow"]) & v.VIEW, v.VIEW)
        ver = next(c for c in d.chans if c["name"] == "верификация")
        self.assertEqual(int(ow(ver, "1")["allow"]) & v.VIEW, v.VIEW)           # верификацията остава видима
        self.assertIsNone(ver["parent_id"])

if __name__ == "__main__": unittest.main()
