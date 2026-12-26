#!/usr/bin/env python3
"""USYC: автоматично даване на роли в Discord по име.

Режими:
  python3 verify.py setup    - създава липсващите роли и канали (безопасно е да се пусне пак)
  python3 verify.py verify   - обработва имената от #верификация (пуска се на всеки 5 минути)

Тайни (само като променливи на средата, никога във файл):
  DISCORD_BOT_TOKEN, MEMBERS_JSON (списъкът с имена и роли). Сървърът се определя сам (ботът е в един сървър).
Скриптът е без състояние: всичко се пази в частните канали на Discord.
"""
import difflib
import json
import os
import re
import sys
import time
import unicodedata
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

API = "https://discord.com/api/v10"

VIEW, SEND, READ_HISTORY, MANAGE_MESSAGES = 1 << 10, 1 << 11, 1 << 16, 1 << 13
TEXT, VOICE, CATEGORY = 0, 2, 4

MEMBER, BRANCH_BOARD, NATIONAL, MOD = "Участник", "Борд на клон", "Национален борд", "Модератор"
CHAPTER_ROLE = {
    "sofia": "Клон София", "plovdiv": "Клон Пловдив", "varna": "Клон Варна", "burgas": "Клон Бургас",
    "veliko_tarnovo": "Клон Велико Търново", "blagoevgrad": "Клон Благоевград",
    "stara_zagora": "Клон Стара Загора",
}
DEPT_ROLE = {
    "marketing_pr": "Отдел Маркетинг и PR", "partnerships": "Отдел Партньорства",
    "initiatives": "Отдел Инициативи", "internal_events": "Отдел Вътрешни събития",
    "advisory": "Отдел Съветници", "digital_strategy": "Отдел Дигитална стратегия",
    "org_development": "Отдел Орг. развитие",
}
CHAPTER_NAME = {"sofia": "София", "plovdiv": "Пловдив", "varna": "Варна", "burgas": "Бургас",
                "veliko_tarnovo": "Велико Търново", "blagoevgrad": "Благоевград",
                "stara_zagora": "Стара Загора"}
NEW_ROLES = ["Клон Стара Загора", "Отдел Вътрешни събития", "Отдел Съветници"]
REMIND_AFTER = [timedelta(hours=1), timedelta(days=2), timedelta(days=7)]   # кога е 1-вото, 2-рото и 3-тото напомняне
REMIND_GAP = timedelta(hours=12)       # най-малко толкова между две напомняния до един човек
REMIND_EVERY = 600                     # проверка за напомняния на всеки 10 минути
REMIND_BATCH = 5                       # най-много толкова лични съобщения на проверка
OK, NO = "%E2%9C%85", "%E2%9D%8C"          # ✅ ❌ във URL вид
VERIFY_CH, APPROVE_CH, LOG_CH = "верификация", "одобрения", "верификация-лог"


class DiscordError(Exception):
    pass


class Client:
    def __init__(self, token):
        self.token = token

    def __call__(self, method, path, body=None):
        data = None if body is None else json.dumps(body).encode("utf-8")
        for _ in range(8):
            req = urllib.request.Request(API + path, data=data, method=method, headers={
                "Authorization": "Bot " + self.token, "Content-Type": "application/json",
                "User-Agent": "DiscordBot (https://usyc.bg, 1.0)"})
            try:
                with urllib.request.urlopen(req, timeout=30) as resp:
                    raw = resp.read()
                time.sleep(0.3)
                return json.loads(raw) if raw else None
            except urllib.error.HTTPError as err:
                text = err.read().decode("utf-8", "replace")
                if err.code == 429:
                    try:
                        wait = float(json.loads(text)["retry_after"])
                    except (ValueError, KeyError):
                        wait = 5.0
                    time.sleep(wait + 0.5)
                    continue
                if err.code == 401:
                    raise DiscordError("Невалиден токен на бота.")
                raise DiscordError("%s %s -> HTTP %s: %s" % (method, path, err.code, text[:300]))
        raise DiscordError("Твърде много опити към Discord.")


# ---------------------------------------------------------------- имена

def tokens(text):
    ascii_text = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z ]", " ", ascii_text.replace("-", " ")).split()


def name_key(parts):
    return " ".join(sorted(parts))


def build_index(members):
    index = {}
    for person in members:
        index.setdefault(name_key(tokens(person["name"])), []).append(person)
    return index


def find_person(text, index):
    """-> (човек, None) | (None, 'много'|'близо:<ключ>'|'няма')"""
    parts = tokens(text)
    if len(parts) < 2 or len(parts) > 4:
        return None, "няма"
    tries = [name_key(parts)]
    if len(parts) > 2:
        tries.append(name_key([parts[0], parts[-1]]))
    for key in tries:
        hits = index.get(key, [])
        if len(hits) == 1:
            return hits[0], None
        if len(hits) > 1:
            return None, "много"
    close = difflib.get_close_matches(name_key(parts), list(index), n=1, cutoff=0.86)
    return (None, "близо:" + close[0]) if close else (None, "няма")


def roles_for(person):
    """-> (автоматични роли, роли за потвърждение)"""
    auto = [MEMBER]
    auto += [CHAPTER_ROLE[c] for c in person.get("chapters", []) if c in CHAPTER_ROLE]
    auto += [DEPT_ROLE[d] for d in person.get("departments", []) if d in DEPT_ROLE]
    need = []
    if person.get("national_board"):
        need.append(NATIONAL)
    if person.get("chapter_board"):
        need.append(BRANCH_BOARD)
    return list(dict.fromkeys(auto)), need


# ---------------------------------------------------------------- Discord помощници

def clean(text, limit=80):
    """Без споменавания и нови редове (за записи в логовете)."""
    text = re.sub(r"[@<>`|\n\r]", " ", text or "")
    return text.strip()[:limit]


def channel_ids(api, guild):
    out = {}
    for ch in api("GET", "/guilds/%s/channels" % guild):
        out.setdefault(ch["name"], ch["id"])
    return out


def role_ids(api, guild):
    return {r["name"]: r["id"] for r in api("GET", "/guilds/%s/roles" % guild)}


def history(api, channel, limit=300):
    out, before = [], None
    while len(out) < limit:
        path = "/channels/%s/messages?limit=100" % channel + ("&before=" + before if before else "")
        page = api("GET", path)
        out += page
        if len(page) < 100:
            break
        before = page[-1]["id"]
    return out


def parse_time(text):
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def say(api, channel, text, users=(), roles=()):
    return api("POST", "/channels/%s/messages" % channel, {
        "content": text[:1900],
        "allowed_mentions": {"users": list(users), "roles": list(roles)}})


def give(api, guild, uid, role_id):
    api("PUT", "/guilds/%s/members/%s/roles/%s" % (guild, uid, role_id))


# ---------------------------------------------------------------- verify

class Verifier:
    def __init__(self, api, guild, members):
        self.api, self.guild = api, guild
        self.index = build_index(members)
        self.roles = role_ids(api, guild)
        self.chan = channel_ids(api, guild)
        for name in (VERIFY_CH, APPROVE_CH, LOG_CH):
            if name not in self.chan:
                raise DiscordError("Липсва канал #%s. Първо пуснете режим setup." % name)
        self.bot = api("GET", "/users/@me")["id"]
        self.owner = api("GET", "/guilds/%s" % guild)["owner_id"]
        self.claims = {}
        self.reminded = {}      # uid -> (колко напомняния са пратени, кога е последното)
        for msg in history(api, self.chan[LOG_CH], 5000):
            if msg["author"]["id"] != self.bot:
                continue
            if msg["content"].startswith("claim|"):
                _, key, uid, _ = (msg["content"].split("|", 3) + [""])[:4]
                self.claims[key] = uid
            elif msg["content"].startswith("remind|"):
                parts = msg["content"].split("|")
                if len(parts) >= 3 and parts[2].isdigit():
                    when = parse_time(msg["timestamp"])
                    old = self.reminded.get(parts[1])
                    if not old or int(parts[2]) > old[0]:
                        self.reminded[parts[1]] = (int(parts[2]), when)
        self.warned = set()
        self.next_remind = 0

    def log(self, text, ping=False):
        roles = [self.roles[NATIONAL]] if ping and NATIONAL in self.roles else []
        say(self.api, self.chan[LOG_CH], text, roles=roles)

    def assign(self, uid, names):
        done, missing = [], []
        for name in names:
            rid = self.roles.get(name)
            if not rid:
                missing.append(name)
                continue
            give(self.api, self.guild, uid, rid)
            done.append(name)
        if missing:
            self.log("⚠️ Липсват роли в сървъра: %s. Пуснете режим setup." % ", ".join(missing))
        return done

    # --- заявки за имена
    def handle_message(self, msg):
        uid, text = msg["author"]["id"], msg["content"]
        key_info, reason = find_person(text, self.index)
        reply = None
        if key_info is None:
            if re.search(r"[а-яА-Я]", text):
                reply = "Моля, напиши името си на латиница (например: Ivan Petrov)."
            elif reason.startswith("близо"):
                reply = ("Името ти прилича на име от списъка, но не съвпада напълно. "
                         "Провери изписването (име и фамилия на латиница) и го напиши отново.")
                self.log("❓ Близко име от <@%s>: `%s` (%s)" % (uid, clean(text), reason))
            else:
                done = self.assign(uid, [MEMBER])
                reply = ("✅ Добре дошъл/дошла! Не намерих името ти в списъка с членове, затова получаваш ролята: %s. "
                         "Ако си член на USYC и искаш роли за клон и отдел, пиши на модератор."
                         % ", ".join(done))
                self.log("❓ Непознато име от <@%s>: `%s` (%s) → дадена само ролята Участник." % (uid, clean(text), reason))
        else:
            person = key_info
            key = name_key(tokens(person["name"]))
            holder = self.claims.get(key)
            if holder and holder != uid:
                reply = "Това име вече е свързано с друг профил. Модератор ще го провери."
                self.log("⚠️ Конфликт: „%s“ е заявено от <@%s>, а сега и от <@%s>." % (person["name"], holder, uid),
                         ping=True)
            else:
                auto, need = roles_for(person)
                done = self.assign(uid, auto)
                if not holder:
                    say(self.api, self.chan[LOG_CH], "claim|%s|%s|%s" % (key, uid, person["name"]))
                    self.claims[key] = uid
                    self.log("✅ <@%s> → %s: %s" % (uid, person["name"], ", ".join(done)))
                reply = "✅ Добре дошъл/дошла! Ролите ти са дадени: %s." % ", ".join(done)
                if need:
                    self.request_board(uid, key, person, need)
                    reply += " За ролята %s чакаме потвърждение от модератор." % " и ".join(need)
        say(self.api, self.chan[VERIFY_CH], "<@%s> %s" % (uid, reply), users=[uid])
        try:
            self.api("DELETE", "/channels/%s/messages/%s" % (self.chan[VERIFY_CH], msg["id"]))
        except DiscordError:
            pass

    def request_board(self, uid, key, person, need):
        marker = "req|%s|%s|%s" % (uid, key, ",".join(need))
        for old in history(self.api, self.chan[APPROVE_CH], 100):
            if old["author"]["id"] == self.bot and ("req|%s|%s|" % (uid, key)) in old["content"]:
                return
        where = ", ".join(CHAPTER_NAME.get(c, c) for c in person.get("chapter_board", []))
        body = ("⏳ **Заявка за роля:** <@%s> твърди, че е **%s**.\nИска: %s%s.\n"
                "Реагирай ✅, ако е той/тя, или ❌, ако не е.\n`%s`") % (
            uid, person["name"], " и ".join(need), (" (клон: %s)" % where) if where else "", marker)
        posted = say(self.api, self.chan[APPROVE_CH], body, users=[uid])
        for emoji in (OK, NO):
            self.api("PUT", "/channels/%s/messages/%s/reactions/%s/@me" % (self.chan[APPROVE_CH], posted["id"], emoji))

    # --- потвърждения
    def can_approve(self, uid):
        if uid == self.owner:
            return True
        try:
            member = self.api("GET", "/guilds/%s/members/%s" % (self.guild, uid))
        except DiscordError:
            return False
        allowed = {self.roles.get(NATIONAL), self.roles.get(MOD)} - {None}
        return bool(allowed & set(member.get("roles", [])))

    def reactors(self, message_id, emoji):
        users = self.api("GET", "/channels/%s/messages/%s/reactions/%s?limit=50" % (
            self.chan[APPROVE_CH], message_id, emoji)) or []
        return [u["id"] for u in users if u["id"] != self.bot]

    def handle_approvals(self):
        ch = self.chan[APPROVE_CH]
        for msg in history(self.api, ch, 100):
            text = msg["content"]
            if msg["author"]["id"] != self.bot or "⏳" not in text:
                continue
            m = re.search(r"req\|(\d+)\|([a-z ]+)\|([^`]+)", text)
            if not m:
                continue
            uid, key, roles = m.group(1), m.group(2), m.group(3).split(",")
            verdict = None
            for emoji, result in ((OK, "ok"), (NO, "no")):
                for reactor in self.reactors(msg["id"], emoji):
                    if self.can_approve(reactor):
                        verdict, by = result, reactor
                        break
                if verdict:
                    break
            if not verdict:
                continue
            if verdict == "ok":
                try:
                    self.assign(uid, roles)
                    status = "✅ Потвърдено от <@%s>" % by
                except DiscordError:
                    status = "⚠️ Не успях да дам ролята (потребителят не е в сървъра?)"
            else:
                status = "❌ Отказано от <@%s>" % by
            self.api("PATCH", "/channels/%s/messages/%s" % (ch, msg["id"]), {
                "content": text.replace("⏳", status.split(" ")[0], 1) + "\n" + status,
                "allowed_mentions": {"parse": []}})
            self.log("%s: <@%s> (%s)" % ("Роля дадена" if verdict == "ok" else "Отказ", uid, ", ".join(roles)))

    def cleanup(self):
        """Маха отговорите на бота след 3 минути, за да остане приветствието последно в канала."""
        limit = datetime.now(timezone.utc) - timedelta(minutes=3)
        for msg in history(self.api, self.chan[VERIFY_CH], 100):
            if msg["author"]["id"] != self.bot or msg.get("pinned"):
                continue
            made = datetime.fromisoformat(msg["timestamp"].replace("Z", "+00:00"))
            if made < limit:
                try:
                    self.api("DELETE", "/channels/%s/messages/%s" % (self.chan[VERIFY_CH], msg["id"]))
                except DiscordError:
                    pass

    # --- напомняния по лични съобщения за хората без роля
    def members(self):
        out, after = [], None
        while True:
            page = self.api("GET", "/guilds/%s/members?limit=1000" % self.guild + ("&after=" + after if after else ""))
            out += page
            if len(page) < 1000:
                return out
            after = page[-1]["user"]["id"]

    def reminder_text(self, n):
        link = "https://discord.com/channels/%s/%s" % (self.guild, self.chan[VERIFY_CH])
        first = ("Здравей! 👋 Добре дошъл/дошла в USYC Общност. За да виждаш каналите на сървъра, "
                 "напиши името си на латиница в канала #верификация (например: Ivan Petrov). "
                 "Отнема по-малко от минута.")
        texts = {
            1: first,
            2: "Напомняне: още не си минал/минала верификацията в USYC Общност. Напиши името си на латиница в #верификация и ще виждаш всички канали.",
            3: "Последно напомняне от USYC Общност: за да получиш достъп до сървъра, напиши името си на латиница в #верификация.",
        }
        return texts[n] + "\n" + link + "\n(Автоматично съобщение от бота. Няма нужда да отговаряш тук.)"

    def remind(self):
        now_t = time.time()
        if now_t < self.next_remind:
            return
        self.next_remind = now_t + REMIND_EVERY
        try:
            people = self.members()
        except DiscordError as err:
            self.next_remind = now_t + 3600
            if "members" not in self.warned:
                self.warned.add("members")
                self.log("⚠️ Не мога да чета списъка с членове (напомняния). Включете „Server Members Intent“ "
                         "в Discord Developer Portal -> Bot. %s" % clean(str(err), 150), ping=True)
            return
        have = {self.roles[n] for n in (MEMBER, MOD, NATIONAL, BRANCH_BOARD) if n in self.roles}
        now = datetime.now(timezone.utc)
        due = []
        for m in people:
            uid = m["user"]["id"]
            if m["user"].get("bot") or uid in (self.owner, self.bot) or have & set(m.get("roles", [])):
                continue
            joined = parse_time(m["joined_at"])
            n, last = self.reminded.get(uid, (0, None))
            if n >= len(REMIND_AFTER) or now - joined < REMIND_AFTER[n]:
                continue
            if last and now - last < REMIND_GAP:
                continue
            due.append((joined, uid, n + 1, m))
        sent = failed = 0
        for _, uid, n, m in sorted(due, key=lambda d: d[0])[:REMIND_BATCH]:
            ok = True
            try:
                dm = self.api("POST", "/users/@me/channels", {"recipient_id": uid})
                say(self.api, dm["id"], self.reminder_text(n))
                sent += 1
            except DiscordError:
                ok = False
                failed += 1          # затворени лични съобщения: няма да опитваме същото пак
            u = m["user"]
            shown = clean(m.get("nick") or u.get("global_name") or "", 60)
            name = clean(u.get("username", ""), 40)
            who = "%s (@%s)" % (shown, name) if shown else "@%s" % name
            say(self.api, self.chan[LOG_CH], "remind|%s|%d|<@%s> %s%s" % (
                uid, n, uid, who, "" if ok else " — ЛС затворени"))
            self.reminded[uid] = (n, now)
        if sent or failed:
            self.log("📨 Напомняния за верификация: изпратени %d, неуспешни (затворени лични съобщения) %d. "
                     "Чакат още: %d." % (sent, failed, max(0, len(due) - sent - failed)))

    def loop(self, seconds, interval=20):
        """Работи в продължение на `seconds`, като проверява на всеки `interval` секунди."""
        deadline, fails = time.time() + seconds, 0
        while time.time() < deadline:
            try:
                self.run()
                fails = 0
            except DiscordError as err:
                fails += 1
                print("Грешка:", err)
                if fails >= 4:
                    raise
            time.sleep(interval)

    def run(self):
        try:
            done = ensure_welcome(self.api, self.chan[VERIFY_CH], self.bot)
            if done:
                self.log("ℹ️ Приветствието в #%s беше %s наново." % (VERIFY_CH, done))
        except DiscordError as err:
            self.log("⚠️ Приветствието не може да се възстанови: %s" % clean(str(err), 200))
        queue = [m for m in history(self.api, self.chan[VERIFY_CH], 100)
                 if m["author"]["id"] != self.bot and not m["author"].get("bot")]
        for msg in sorted(queue, key=lambda m: int(m["id"])):
            if not msg["content"].strip():
                if "intent" not in self.warned:
                    self.warned.add("intent")
                    self.log("⚠️ Ботът не вижда текста на съобщенията. Включете „Message Content Intent“ "
                             "в Discord Developer Portal -> Bot.", ping=True)
                continue
            try:
                self.handle_message(msg)
            except DiscordError as err:
                self.log("⚠️ Грешка при <@%s>: %s" % (msg["author"]["id"], clean(str(err), 200)))
                try:
                    self.api("DELETE", "/channels/%s/messages/%s" % (self.chan[VERIFY_CH], msg["id"]))
                except DiscordError:
                    pass
        self.handle_approvals()
        self.cleanup()
        try:
            self.remind()
        except DiscordError as err:
            print("Напомняния: грешка", err)
        print("Обработени имена: %d" % len(queue))


# ---------------------------------------------------------------- setup

WELCOME_MARK = "👋 **Добре дошъл/дошла в USYC Общност!**"
WELCOME = (
    "👋 **Добре дошъл/дошла в USYC Общност!**\n\n"
    "Този канал служи, за да получиш достъп до сървъра.\n\n"
    "**Какво да направиш:**\n"
    "1️⃣ Напиши в чата **името си на латиница**, както си член в USYC "
    "(име и фамилия, например: `Ivan Petrov`).\n"
    "2️⃣ В рамките на 5–10 минути ботът ще ти даде ролите автоматично "
    "(Участник, твоят клон и отдел) и ще ти отговори тук.\n"
    "3️⃣ След това този канал изчезва от списъка ти и виждаш всички канали на общността.\n\n"
    "**Важно:**\n"
    "• Името се изписва с латински букви. С кирилица ботът няма да те разпознае.\n"
    "• Съобщението ти се изтрива автоматично, за да не се вижда името ти от останалите.\n"
    "• Едно име може да се свърже само с един профил.\n"
    "• Ролите „Национален борд“ и „Борд на клон“ се потвърждават ръчно от модератор.\n"
    "• Името ти го няма в списъка? Пак получаваш достъп като Участник, но без роля за клон и отдел. "
    "Ако си член на USYC, пиши на модератор.\n\n"
    "_Ботът не пази нищо друго, освен връзката между името и твоя Discord профил._"
)


def ensure_welcome(api, channel, me):
    """Гарантира, че приветствието е публикувано от бота, актуално и закачено."""
    mine = [m for m in history(api, channel, 300)
            if m["author"]["id"] == me and m["content"].startswith(WELCOME_MARK)]
    if mine:
        first, changed = mine[0], None
        if first["content"] != WELCOME:
            api("PATCH", "/channels/%s/messages/%s" % (channel, first["id"]),
                {"content": WELCOME, "allowed_mentions": {"parse": []}})
            changed = "обновено"
        if not first.get("pinned"):
            api("PUT", "/channels/%s/pins/%s" % (channel, first["id"]))
            changed = changed or "закачено"
        return changed
    msg = api("POST", "/channels/%s/messages" % channel, {"content": WELCOME, "allowed_mentions": {"parse": []}})
    api("PUT", "/channels/%s/pins/%s" % (channel, msg["id"]))
    return "публикувано"


def overwrites(rules, roles):
    return [{"id": roles[n], "type": 0, "allow": str(a), "deny": str(d)} for n, (a, d) in rules.items() if n in roles]


def setup(api, guild):
    roles = role_ids(api, guild)
    roles["@everyone"] = guild
    for name in NEW_ROLES:
        if name not in roles:
            roles[name] = api("POST", "/guilds/%s/roles" % guild, {"name": name, "permissions": "0"})["id"]
            print("роля:", name)
    chans = api("GET", "/guilds/%s/channels" % guild)

    def find(name, kind, parent):
        return next((c for c in chans if c["name"].lower() == name.lower() and c["type"] == kind
                     and c.get("parent_id") == parent), None)

    def ensure(name, kind, rules, parent=None):
        found = find(name, kind, parent)
        if found:
            return found["id"]
        body = {"name": name, "type": kind, "permission_overwrites": overwrites(rules, roles)}
        if parent:
            body["parent_id"] = parent
        created = api("POST", "/guilds/%s/channels" % guild, body)
        chans.append(created)
        print("канал:", name)
        return created["id"]

    def category(prefix):
        return next((c["id"] for c in chans if c["type"] == CATEGORY and prefix in c["name"]), None)

    hidden = {"@everyone": [0, VIEW]}
    def only(*names):
        rules = dict(hidden)
        for n in names:
            rules[n] = [VIEW, 0]
        return rules

    # Клон Стара Загора
    sz = "Клон Стара Загора"
    cat = ensure("🏙️ " + sz, CATEGORY, merge(only(sz, NATIONAL), {BRANCH_BOARD: [MANAGE_MESSAGES, 0]}))
    ensure("обяви-стара-загора", TEXT, merge(only(sz, NATIONAL), {"@everyone": [0, VIEW | SEND],
           BRANCH_BOARD: [SEND, 0], NATIONAL: [VIEW | SEND, 0], sz: [VIEW, SEND]}), cat)
    ensure("чат-стара-загора", TEXT, merge(only(sz, NATIONAL), {BRANCH_BOARD: [MANAGE_MESSAGES, 0]}), cat)
    ensure("Зала Стара Загора", VOICE, merge(only(sz, NATIONAL), {BRANCH_BOARD: [MANAGE_MESSAGES, 0]}), cat)
    # нови отдели
    dept = category("Отдели")
    if dept:
        ensure("вътрешни-събития", TEXT, only("Отдел Вътрешни събития", NATIONAL), dept)
        ensure("съветници", TEXT, only("Отдел Съветници", NATIONAL), dept)
    # верификация
    start = category("Начало")
    old = next((c for c in chans if c["name"] == VERIFY_CH and c["type"] == TEXT), None)  # може вече да е преместен
    vid = old["id"] if old else ensure(VERIFY_CH, TEXT, {"@everyone": [VIEW | SEND | READ_HISTORY, 0], MEMBER: [0, VIEW]}, start)
    # правата на @everyone: да вижда канала, да пише и да чете историята (приветствието)
    api("PUT", "/channels/%s/permissions/%s" % (vid, guild),
        {"type": 0, "allow": str(VIEW | SEND | READ_HISTORY), "deny": "0"})
    # най-отгоре в списъка, извън категориите, за да се вижда първо
    api("PATCH", "/channels/%s" % vid, {"parent_id": None, "position": 0})
    # закачено приветствено съобщение
    me = api("GET", "/users/@me")["id"]
    done = ensure_welcome(api, vid, me)
    if done:
        print("приветствено съобщение:", done)
    hide_from_newcomers(api, guild, roles)
    admin = category("Управление")
    ensure(APPROVE_CH, TEXT, only(NATIONAL, MOD), admin)
    ensure(LOG_CH, TEXT, only(NATIONAL, MOD), admin)


HIDDEN_CATEGORIES = ("Начало", "Събития", "Новини", "AI ментор")


def retune(api, ch, target, add_allow=0, add_deny=0, rm_allow=0, rm_deny=0):
    """Променя само избрани битове в правата на роля за канал."""
    cur = next((o for o in ch.get("permission_overwrites", []) if o["id"] == target and o["type"] == 0), None)
    allow, deny = (int(cur["allow"]), int(cur["deny"])) if cur else (0, 0)
    allow = (allow | add_allow) & ~rm_allow
    deny = (deny | add_deny) & ~rm_deny
    api("PUT", "/channels/%s/permissions/%s" % (ch["id"], target),
        {"type": 0, "allow": str(allow), "deny": str(deny)})


def hide_from_newcomers(api, guild, roles):
    """Хората без роля виждат само #верификация: другите категории се виждат от Участник и по-горните роли."""
    chans = api("GET", "/guilds/%s/channels" % guild)
    cats = [c for c in chans if c["type"] == CATEGORY and any(p in c["name"] for p in HIDDEN_CATEGORIES)]
    for cat in cats:
        for ch in [cat] + [c for c in chans if c.get("parent_id") == cat["id"]]:
            retune(api, ch, guild, add_deny=VIEW, rm_allow=VIEW)
            for name in (MEMBER, MOD, NATIONAL, BRANCH_BOARD):
                if name in roles:
                    retune(api, ch, roles[name], add_allow=VIEW, rm_deny=VIEW)
        print("скрита за нови:", cat["name"])


def merge(*sets):
    out = {}
    for rules in sets:
        for role, (allow, deny) in rules.items():
            old = out.get(role, [0, 0])
            out[role] = [old[0] | allow, old[1] | deny]
    return out


def main():
    mode = sys.argv[1] if len(sys.argv) > 1 else "verify"
    token = os.environ.get("DISCORD_BOT_TOKEN", "").strip()
    guild = os.environ.get("DISCORD_GUILD_ID", "").strip()
    if not token:
        sys.exit("Липсва DISCORD_BOT_TOKEN.")
    api = Client(token)
    try:
        if not guild:
            guilds = api("GET", "/users/@me/guilds")
            if len(guilds) != 1:
                sys.exit("Ботът трябва да е точно в един сървър (или задайте DISCORD_GUILD_ID).")
            guild = guilds[0]["id"]
        if mode == "setup":
            setup(api, guild)
        elif mode == "verify":
            members = json.loads(os.environ["MEMBERS_JSON"])
            Verifier(api, guild, members).loop(int(os.environ.get("VERIFY_SECONDS", "3000")))
        else:
            sys.exit("Режим: setup | verify")
    except DiscordError as err:
        sys.exit("Грешка: %s" % err)


if __name__ == "__main__":
    main()
