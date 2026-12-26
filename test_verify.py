import json, re, unittest, itertools
from datetime import datetime, timedelta, timezone
import verify as v

class Fake:
    """Малък фалшив Discord, за да тестваме без мрежа."""
    def __init__(self, members_in_guild):
        self.ids = itertools.count(1000)
        self.roles = {n: str(next(self.ids)) for n in [
            v.MEMBER, v.NATIONAL, v.MOD, v.BRANCH_BOARD, "Клон Пловдив", "Клон София", "Клон Варна",
            "Отдел Маркетинг и PR", "Отдел Дигитална стратегия"]}
        self.chan = {n: str(next(self.ids)) for n in [v.VERIFY_CH, v.APPROVE_CH, v.LOG_CH]}
        self.msgs = {c: [] for c in self.chan.values()}
        self.member_roles = {u: set(r) for u, r in members_in_guild.items()}
        self.reactions = {}   # (msg_id, emoji) -> [users]
        self.calls = []
        self.bot, self.owner = "1", "9"
        self.guild_members = []
        self.dm_fail = set()
    def post(self, ch, author, content, bot=False):
        m = {"id": str(next(self.ids)), "content": content, "author": {"id": author, "bot": bot},
             "timestamp": "2026-12-26T10:00:00.000000+00:00"}
        self.msgs.setdefault(ch, []).insert(0, m); return m
    def __call__(self, method, path, body=None):
        self.calls.append((method, path))
        if path == "/users/@me": return {"id": self.bot}
        if path.startswith("/guilds/") and "/members?limit=1000" in path: return list(self.guild_members)
        if path == "/users/@me/channels" and method == "POST":
            if body["recipient_id"] in self.dm_fail: raise v.DiscordError("403 DM closed")
            return {"id": "5000" + body["recipient_id"]}
        if re.fullmatch(r"/guilds/\d+", path): return {"owner_id": self.owner}
        if path.endswith("/roles") and method == "GET": return [{"id": i, "name": n} for n, i in self.roles.items()]
        if path.endswith("/channels") and method == "GET": return [{"id": i, "name": n} for n, i in self.chan.items()]
        m = re.fullmatch(r"/channels/(\d+)/messages(\?.*)?", path)
        if m and method == "GET": return list(self.msgs[m.group(1)])
        if m and method == "POST":
            return self.post(m.group(1), self.bot, body["content"], bot=True)
        m = re.fullmatch(r"/channels/(\d+)/messages/(\d+)", path)
        if m and method == "DELETE":
            self.msgs[m.group(1)] = [x for x in self.msgs[m.group(1)] if x["id"] != m.group(2)]; return None
        if m and method == "PATCH":
            for x in self.msgs[m.group(1)]:
                if x["id"] == m.group(2): x["content"] = body["content"]
            return None
        m = re.fullmatch(r"/channels/(\d+)/pins/(\d+)", path)
        if m and method == "PUT":
            for x in self.msgs[m.group(1)]:
                if x["id"] == m.group(2): x["pinned"] = True
            return None
        m = re.fullmatch(r"/channels/(\d+)/messages/(\d+)/reactions/([^/]+)/@me", path)
        if m: return None
        m = re.fullmatch(r"/channels/(\d+)/messages/(\d+)/reactions/([^/?]+)\?limit=50", path)
        if m: return [{"id": u} for u in self.reactions.get((m.group(2), m.group(3)), [])]
        m = re.fullmatch(r"/guilds/\d+/members/(\d+)", path)
        if m:
            if m.group(1) not in self.member_roles: raise v.DiscordError("404")
            return {"roles": list(self.member_roles[m.group(1)])}
        m = re.fullmatch(r"/guilds/\d+/members/(\d+)/roles/(\d+)", path)
        if m:
            if m.group(1) not in self.member_roles: raise v.DiscordError("404")
            self.member_roles[m.group(1)].add(m.group(2)); return None
        raise AssertionError("непознато " + method + " " + path)
    def names(self, uid):
        inv = {i: n for n, i in self.roles.items()}
        return sorted(inv[r] for r in self.member_roles[uid] if r in inv)

MEMBERS = [
    {"name": "Petar Testov", "chapters": ["plovdiv"], "chapter_board": ["plovdiv"], "national_board": [], "departments": []},
    {"name": "Ivo Probnikov", "chapters": ["blagoevgrad"], "chapter_board": ["blagoevgrad"], "national_board": ["Director"], "departments": ["digital_strategy"]},
    {"name": "Maria Petrova", "chapters": ["sofia"], "chapter_board": [], "national_board": [], "departments": ["marketing_pr"]},
    {"name": "Rada Primerova", "chapters": ["sofia", "varna"], "chapter_board": [], "national_board": [], "departments": []},
]

class T(unittest.TestCase):
    def setUp(self):
        self.d = Fake({"20": set(), "21": set(), "22": set(), "30": set(), "9": set()})
        self.d.member_roles["9"]=set()
        self.v = None
    def run_v(self):
        self.v = v.Verifier(self.d, "1", MEMBERS); self.v.run()
    def say(self, uid, text): return self.d.post(self.d.chan[v.VERIFY_CH], uid, text)

    def test_old_replies_cleaned_but_welcome_kept(self):
        ch = self.d.chan[v.VERIFY_CH]
        self.run_v()
        old = self.d.post(ch, "1", "<@20> ✅ Добре дошъл", bot=True)   # от 2026-12-26 10:00, т.е. отдавна
        self.run_v()
        ids = [m["id"] for m in self.d.msgs[ch]]
        self.assertNotIn(old["id"], ids)
        self.assertTrue(any(m["content"] == v.WELCOME for m in self.d.msgs[ch]))

    def member(self, uid, hours_ago, roles=(), bot=False):
        joined = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
        self.d.guild_members.append({"user": {"id": uid, "bot": bot, "username": "user" + uid, "global_name": "Име " + uid}, "roles": list(roles),
                                     "joined_at": joined.isoformat()})

    def dms(self, uid):
        return self.d.msgs.get("5000" + uid, [])

    def test_reminders_schedule(self):
        mem = self.d.roles[v.MEMBER]
        self.member("100", 2)                      # още без роля, 2 ч -> 1-во напомняне
        self.member("101", 0.2)                    # твърде скоро
        self.member("102", 5, roles=[mem])         # вече е Участник
        self.member("103", 5, bot=True)            # бот
        self.member("9", 500)                      # собственик
        self.run_v()
        self.assertEqual(len(self.dms("100")), 1)
        self.assertIn("#верификация", self.dms("100")[0]["content"])
        for uid in ("101", "102", "103", "9"):
            self.assertEqual(self.dms(uid), [], uid)
        log = [m["content"] for m in self.d.msgs[self.d.chan[v.LOG_CH]]]
        self.assertTrue(any(c.startswith("remind|100|1|<@100> Име 100 (@user100)") for c in log))
        # ново пускане след пренос на часовника: още не е време за 2-рото
        self.v.next_remind = 0; self.v.run()
        self.assertEqual(len(self.dms("100")), 1)

    def test_second_reminder_and_stop(self):
        self.member("100", 80)                     # 3+ дни
        ch = self.d.chan[v.LOG_CH]
        old = self.d.post(ch, "1", "remind|100|1", bot=True)
        old["timestamp"] = (datetime.now(timezone.utc) - timedelta(hours=30)).isoformat()
        self.run_v()
        self.assertEqual(len(self.dms("100")), 1)
        self.assertTrue(any(m["content"].startswith("remind|100|2|") for m in self.d.msgs[ch]))
        # 12 ч не са минали -> няма трето веднага
        self.v.next_remind = 0; self.v.run()
        self.assertEqual(len(self.dms("100")), 1)
        # след 3 пратени няма повече
        self.v.reminded["100"] = (3, datetime.now(timezone.utc) - timedelta(days=30))
        self.v.next_remind = 0; self.v.run()
        self.assertEqual(len(self.dms("100")), 1)

    def test_reminder_batch_limit_and_closed_dms(self):
        for i in range(8): self.member(str(200 + i), 3)
        self.d.dm_fail.add("200")                  # затворени лични съобщения
        self.run_v()
        sent = sum(len(self.dms(str(200 + i))) for i in range(8))
        log = [m["content"] for m in self.d.msgs[self.d.chan[v.LOG_CH]]]
        self.assertEqual(sent, v.REMIND_BATCH - 1)                  # 5 опита, 1 неуспешен
        self.assertTrue(any(c.startswith("remind|200|1|") and "ЛС затворени" in c for c in log))                          # не се опитва пак
        self.assertEqual(len([c for c in log if c.startswith("remind|")]), v.REMIND_BATCH)

    def test_welcome_restored_once(self):
        ch = self.d.chan[v.VERIFY_CH]
        self.run_v()
        w = [m for m in self.d.msgs[ch] if m["content"] == v.WELCOME]
        self.assertEqual(len(w), 1); self.assertTrue(w[0].get("pinned"))
        self.run_v()  # второ пускане не прави дубликат
        self.assertEqual(len([m for m in self.d.msgs[ch] if m["content"] == v.WELCOME]), 1)
        self.d.msgs[ch] = [m for m in self.d.msgs[ch] if m["content"] != v.WELCOME]  # изтрито от човек
        self.run_v()
        w = [m for m in self.d.msgs[ch] if m["content"] == v.WELCOME]
        self.assertEqual(len(w), 1); self.assertTrue(w[0].get("pinned"))

    def test_plain_member_gets_roles_and_message_deleted(self):
        self.say("20", "maria  PETROVA")
        self.run_v()
        self.assertEqual(self.d.names("20"), sorted([v.MEMBER, "Клон София", "Отдел Маркетинг и PR"]))
        humans = [m for m in self.d.msgs[self.d.chan[v.VERIFY_CH]] if not m["author"]["bot"]]
        self.assertEqual(humans, [])
        self.assertTrue(any(m["content"].startswith("claim|maria petrova|20") for m in self.d.msgs[self.d.chan[v.LOG_CH]]))

    def test_surname_first_and_two_chapters(self):
        self.say("21", "Primerova Rada"); self.run_v()
        self.assertEqual(self.d.names("21"), sorted([v.MEMBER, "Клон София", "Клон Варна"]))

    def test_board_needs_approval(self):
        self.say("22", "Petar Testov"); self.run_v()
        self.assertNotIn(v.BRANCH_BOARD, self.d.names("22"))
        self.assertIn("Клон Пловдив", self.d.names("22"))
        req = [m for m in self.d.msgs[self.d.chan[v.APPROVE_CH]] if "⏳" in m["content"]]
        self.assertEqual(len(req), 1)
        # повторно съобщение не прави втора заявка
        self.say("22", "Petar Testov"); self.run_v()
        self.assertEqual(len([m for m in self.d.msgs[self.d.chan[v.APPROVE_CH]] if "req|" in m["content"]]), 1)
        # случаен човек реагира ✅ -> нищо
        mid = req[0]["id"]
        self.d.reactions[(mid, v.OK)] = ["30"]
        self.run_v(); self.assertNotIn(v.BRANCH_BOARD, self.d.names("22"))
        # собственикът реагира ✅
        self.d.reactions[(mid, v.OK)] = ["30", "9"]
        self.run_v()
        self.assertIn(v.BRANCH_BOARD, self.d.names("22"))
        self.assertNotIn("⏳", [m for m in self.d.msgs[self.d.chan[v.APPROVE_CH]] if "req|" in m["content"]][0]["content"])

    def test_denied(self):
        self.say("22", "Petar Testov"); self.run_v()
        mid = [m for m in self.d.msgs[self.d.chan[v.APPROVE_CH]] if "⏳" in m["content"]][0]["id"]
        self.d.reactions[(mid, v.NO)] = ["9"]
        self.run_v(); self.assertNotIn(v.BRANCH_BOARD, self.d.names("22"))
        self.assertFalse([m for m in self.d.msgs[self.d.chan[v.APPROVE_CH]] if "⏳" in m["content"]])

    def test_nb_via_director_role(self):
        self.say("21", "Ivo Probnikov"); self.run_v()
        names = self.d.names("21")
        self.assertIn("Отдел Дигитална стратегия", names)
        self.assertNotIn(v.NATIONAL, names)

    def test_conflict_second_person_gets_nothing(self):
        self.say("20", "Maria Petrova"); self.run_v()
        self.say("21", "Maria Petrova"); self.run_v()
        self.assertEqual(self.d.names("21"), [])
        self.assertTrue(any("Конфликт" in m["content"] for m in self.d.msgs[self.d.chan[v.LOG_CH]]))

    def test_same_person_twice_is_idempotent(self):
        self.say("20", "Maria Petrova"); self.run_v()
        self.say("20", "Maria Petrova"); self.run_v()
        claims = [m for m in self.d.msgs[self.d.chan[v.LOG_CH]] if m["content"].startswith("claim|")]
        self.assertEqual(len(claims), 1)

    def test_unknown_cyrillic_and_near(self):
        self.say("20", "Иван Петров"); self.run_v()
        self.assertEqual(self.d.names("20"), [])
        self.say("21", "Maria Petrovaa"); self.run_v()
        self.assertEqual(self.d.names("21"), [])
        log = " ".join(m["content"] for m in self.d.msgs[self.d.chan[v.LOG_CH]])
        self.assertIn("близо:maria petrova", log)

    def test_unknown_latin_name_gets_member_role_only(self):
        self.say("20", "Totally Unknown"); self.run_v()
        self.assertEqual(self.d.names("20"), [v.MEMBER])
        log = " ".join(m["content"] for m in self.d.msgs[self.d.chan[v.LOG_CH]])
        self.assertIn("Непознато име", log)
        self.assertNotIn("claim|", log)

    def test_welcome_is_updated_in_place(self):
        ch = self.d.chan[v.VERIFY_CH]
        old = self.d.post(ch, "1", v.WELCOME_MARK + "\nстар текст", bot=True); old["pinned"] = True
        self.run_v()
        w = [m for m in self.d.msgs[ch] if m["content"].startswith(v.WELCOME_MARK)]
        self.assertEqual(len(w), 1); self.assertEqual(w[0]["content"], v.WELCOME)

    def test_no_mentions_injection_in_log(self):
        self.say("20", "@everyone <@&123> Zzz Qqq"); self.run_v()
        log = [m["content"] for m in self.d.msgs[self.d.chan[v.LOG_CH]]][0]
        self.assertNotIn("@everyone", log); self.assertNotIn("<@&", log)

    def test_empty_content_warns_intent(self):
        self.say("20", ""); self.run_v()
        self.assertTrue(any("Message Content" in m["content"] for m in self.d.msgs[self.d.chan[v.LOG_CH]]))

    def test_left_server_member(self):
        self.say("77", "Maria Petrova")
        self.run_v()
        self.assertTrue(any("Грешка" in m["content"] for m in self.d.msgs[self.d.chan[v.LOG_CH]]))
        self.assertEqual([m for m in self.d.msgs[self.d.chan[v.VERIFY_CH]] if not m["author"]["bot"]], [])

if __name__ == "__main__":
    unittest.main()
