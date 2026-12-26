import itertools, re, unittest
import verify as v

class Fake:
    def __init__(self):
        self.n = itertools.count(500)
        self.roles = [{"id": str(next(self.n)), "name": n} for n in [v.MEMBER, v.NATIONAL, v.MOD, v.BRANCH_BOARD, "Клон София", "Отдел Маркетинг и PR"]]
        self.chans = [{"id": str(next(self.n)), "name": n, "type": 4} for n in ["📌 Начало", "🧩 Отдели", "🔒 Управление", "🏙️ Клон София"]]
        self.log = []
    def __call__(self, method, path, body=None):
        if path.endswith("/roles") and method == "GET": return self.roles
        if path.endswith("/roles") and method == "POST":
            r = {"id": str(next(self.n)), "name": body["name"]}; self.roles.append(r); return r
        if path.endswith("/channels") and method == "GET": return self.chans
        if path.endswith("/channels") and method == "POST":
            c = {"id": str(next(self.n)), "name": body["name"], "type": body["type"], "parent_id": body.get("parent_id"),
                 "ow": body["permission_overwrites"]}
            self.chans.append(c); return c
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
        every = next(o for o in ver["ow"] if o["id"] == "1")
        self.assertEqual(int(every["allow"]) & v.SEND, v.SEND)
        # одобренията са скрити за всички
        ap = next(c for c in d.chans if c["name"] == "одобрения")
        self.assertEqual(int(next(o for o in ap["ow"] if o["id"] == "1")["deny"]) & v.VIEW, v.VIEW)
if __name__ == "__main__": unittest.main()
