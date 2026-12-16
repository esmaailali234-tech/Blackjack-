import asyncio
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
import re
import secrets
import threading
import time
import urllib.parse
import urllib.request

# --- الإعدادات الأساسية ---
BOT_TOKEN = "9083542159:AAE4l_jbe6IcdfYmNI7bPHqZ0FbPnl9owZA"
ADMIN_IDS = {6729393719}
FIREBASE_DB_URL = "https://blackjack-bot-27797-default-rtdb.firebaseio.com"
WEBSITE_URL = "https://blackjack-urko.onrender.com"

MIN_DEPOSIT = 200.0
MIN_WITHDRAW = 2000.0
OPS_FEE_RATE = 0.10  # 10% أغراض تشغيلية

TG_API = f"https://api.telegram.org/bot{BOT_TOKEN}"
USER_STATES = {}


# --- سيرفر الويب لعرض الـ Mini App وإبقاء Render نشطاً ---
class _MiniAppHandler(BaseHTTPRequestHandler):
    def do_GET(self):
        parsed = urllib.parse.urlparse(self.path)
        if parsed.path in ("/", "/index.html"):
            try:
                base_dir = os.path.dirname(os.path.abspath(__file__))
                html_path = os.path.join(base_dir, "index.html")
                with open(html_path, "rb") as f:
                    content = f.read()
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("Cache-Control", "no-cache")
                self.end_headers()
                self.wfile.write(content)
                return
            except Exception as e:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(f"Error loading Mini App: {e}".encode("utf-8"))
                return

        self.send_response(200)
        self.send_header("Content-Type", "text/plain; charset=utf-8")
        self.end_headers()
        self.wfile.write(b"OK")

    def log_message(self, format, *args):
        return


def start_keepalive_server():
    port = int(os.environ.get("PORT", "10000"))
    server = HTTPServer(("0.0.0.0", port), _MiniAppHandler)
    t = threading.Thread(target=server.serve_forever, daemon=True)
    t.start()
    print(f"Mini App & HTTP server listening on port {port}")


# --- دوال الاتصال بـ Firebase Realtime Database ---
def _fb_url(path: str) -> str:
    base = FIREBASE_DB_URL.rstrip("/")
    clean = path.strip("/")
    return f"{base}/{clean}.json"


def fb_get(path: str):
    try:
        with urllib.request.urlopen(_fb_url(path), timeout=10) as resp:
            raw = resp.read().decode("utf-8")
            return json.loads(raw) if raw and raw != "null" else None
    except Exception:
        return None


def fb_put(path: str, data):
    req = urllib.request.Request(
        _fb_url(path),
        data=json.dumps(data).encode("utf-8"),
        method="PUT",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fb_patch(path: str, data: dict):
    req = urllib.request.Request(
        _fb_url(path),
        data=json.dumps(data).encode("utf-8"),
        method="PATCH",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


def fb_post(path: str, data: dict):
    req = urllib.request.Request(
        _fb_url(path),
        data=json.dumps(data).encode("utf-8"),
        method="POST",
        headers={"Content-Type": "application/json"},
    )
    with urllib.request.urlopen(req, timeout=10) as resp:
        return json.loads(resp.read().decode("utf-8"))


# --- دوال الاتصال بـ Telegram API ---
def tg_call(method: str, payload: dict):
    try:
        req = urllib.request.Request(
            f"{TG_API}/{method}",
            data=json.dumps(payload).encode("utf-8"),
            method="POST",
            headers={"Content-Type": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=20) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except Exception as e:
        print("TG Error:", method, e)
        return None


def send_msg(chat_id: int, text: str, reply_markup=None):
    data = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": "HTML",
    }
    if reply_markup is not None:
        data["reply_markup"] = reply_markup
    return tg_call("sendMessage", data)


def edit_msg_text(chat_id: int, message_id: int, text: str, reply_markup=None):
    data = {
        "chat_id": chat_id,
        "message_id": message_id,
        "text": text,
        "parse_mode": "HTML",
    }
    if reply_markup is not None:
        data["reply_markup"] = reply_markup
    return tg_call("editMessageText", data)


def send_photo(chat_id: int, photo_id: str, caption: str, reply_markup=None):
    data = {
        "chat_id": chat_id,
        "photo": photo_id,
        "caption": caption,
        "parse_mode": "HTML",
    }
    if reply_markup is not None:
        data["reply_markup"] = reply_markup
    return tg_call("sendPhoto", data)


def answer_cb(callback_query_id: str, text: str = "", show_alert: bool = False):
    return tg_call(
        "answerCallbackQuery",
        {
            "callback_query_id": callback_query_id,
            "text": text,
            "show_alert": show_alert,
        },
    )


# --- الإعدادات والحسابات والطلبات ---
def init_defaults():
    if fb_get("settings/syriatel_code") is None:
        fb_put("settings/syriatel_code", "000000")
    if fb_get("settings/shamcash_code") is None:
        fb_put("settings/shamcash_code", "SHAM-000000")
    if fb_get("settings/support_contact") is None:
        fb_put("settings/support_contact", "+963900000000")
    if fb_get("stats/ops_total") is None:
        fb_put("stats/ops_total", 0.0)


def get_setting(key: str, default_val: str) -> str:
    val = fb_get(f"settings/{key}")
    return str(val) if val is not None and str(val).strip() != "" else default_val


def set_setting(key: str, new_val: str):
    fb_put(f"settings/{key}", new_val.strip())


def calc_withdraw_breakdown(amount: float) -> tuple[float, float]:
    gross = round(float(amount), 2)
    ops_fee = round(gross * OPS_FEE_RATE, 2)
    net_payout = round(gross - ops_fee, 2)
    return ops_fee, net_payout


def record_ops_fee(fee_amount: float):
    current = float(fb_get("stats/ops_total") or 0.0)
    fb_put("stats/ops_total", round(current + float(fee_amount), 2))


def ensure_user(tg_id: int, name: str) -> dict:
    path = f"users/{tg_id}"
    u = fb_get(path)
    if not u:
        u = {
            "tg_id": tg_id,
            "name": name,
            "balance": 0.0,
            "token": secrets.token_urlsafe(18),
            "last_bonus": 0,
        }
        fb_put(path, u)
    else:
        patch = {"name": name}
        if not u.get("token"):
            patch["token"] = secrets.token_urlsafe(18)
        if "balance" not in u:
            patch["balance"] = 0.0
        if "last_bonus" not in u:
            patch["last_bonus"] = 0
        fb_patch(path, patch)
        u.update(patch)
    return u


def get_user(tg_id: int) -> dict | None:
    return fb_get(f"users/{tg_id}")


def create_order(
    tg_id: int,
    kind: str,
    method: str,
    amount: float,
    info: str,
    photo_id: str | None = None,
    ops_fee: float = 0.0,
    net_amount: float | None = None,
) -> str:
    res = fb_post(
        "orders",
        {
            "tg_id": tg_id,
            "kind": kind,
            "method": method,
            "amount": float(amount),
            "ops_fee": float(ops_fee),
            "net_amount": float(net_amount if net_amount is not None else amount),
            "info": info,
            "photo_id": photo_id,
            "status": "pending",
            "created_at": int(time.time()),
        },
    )
    return str(res.get("name", ""))


def get_user_orders(tg_id: int, limit: int = 6) -> list:
    all_orders = fb_get("orders")
    if not isinstance(all_orders, dict):
        return []
    items = []
    for oid, od in all_orders.items():
        if isinstance(od, dict) and od.get("tg_id") == tg_id:
            row = dict(od)
            row["id"] = oid
            items.append(row)
    items.sort(key=lambda x: x.get("created_at", 0), reverse=True)
    return items[:limit]


def decide_order(order_id: str, approve: bool):
    order = fb_get(f"orders/{order_id}")
    if not order or order.get("status") != "pending":
        return False, "تمت معالجة الطلب مسبقاً أو غير موجود.", None

    new_status = "approved" if approve else "rejected"
    tg_id = order["tg_id"]
    amt = float(order["amount"])
    ops_fee = float(order.get("ops_fee", round(amt * OPS_FEE_RATE, 2)))
    u = get_user(tg_id) or {"tg_id": tg_id, "name": "مستخدم", "balance": 0.0}
    bal = float(u.get("balance", 0.0))

    if order.get("kind") == "deposit" and approve:
        fb_patch(f"users/{tg_id}", {"balance": round(bal + amt, 2)})
    elif order.get("kind") == "withdraw":
        if approve:
            record_ops_fee(ops_fee)
        else:
            fb_patch(f"users/{tg_id}", {"balance": round(bal + amt, 2)})

    fb_patch(f"orders/{order_id}", {"status": new_status})
    order["status"] = new_status
    return True, new_status, order


def is_admin(uid: int) -> bool:
    return uid in ADMIN_IDS


def site_link_for(token: str) -> str:
    sep = "&" if "?" in WEBSITE_URL else "?"
    return f"{WEBSITE_URL}{sep}auth_token={urllib.parse.quote(token)}"


# --- أزرار داخل الرسائل (Inline Keyboards) ---
def main_inline_kb(uid: int, token: str) -> dict:
    rows = [
        [{"text": "🎮 دخول الألعاب (Mini App)", "web_app": {"url": site_link_for(token)}}],
        [
            {"text": "👤 حسابي", "callback_data": "menu:profile"},
            {"text": "💰 رصيدي", "callback_data": "menu:balance"},
        ],
        [
            {"text": "📥 شحن سيرياتيل كاش", "callback_data": "menu:dep:syriatel"},
            {"text": "🏦 شحن شام كاش", "callback_data": "menu:dep:shamcash"},
        ],
        [
            {"text": "📤 سحب رصيد", "callback_data": "menu:withdraw"},
            {"text": "📜 طلباتي", "callback_data": "menu:orders"},
        ],
        [
            {"text": "🎁 هدية يومية", "callback_data": "menu:bonus"},
            {"text": "📞 تواصل مع الدعم", "callback_data": "menu:support"},
        ],
    ]
    if is_admin(uid):
        rows.append([{"text": "⚙️ لوحة الأدمن", "callback_data": "menu:admin"}])
    return {"inline_keyboard": rows}


def back_inline_kb() -> dict:
    return {
        "inline_keyboard": [
            [{"text": "🔙 رجوع للقائمة", "callback_data": "menu:home"}]
        ]
    }


def admin_panel_kb() -> dict:
    return {
        "inline_keyboard": [
            [{"text": "🔄 تغيير كود سيرياتيل كاش", "callback_data": "adm:set:syriatel_code"}],
            [{"text": "🏦 تغيير كود شام كاش", "callback_data": "adm:set:shamcash_code"}],
            [{"text": "📞 تعديل رقم/بيانات الدعم", "callback_data": "adm:set:support_contact"}],
            [{"text": "🔙 رجوع للقائمة", "callback_data": "menu:home"}],
        ]
    }


def decision_kb(order_id: str) -> dict:
    return {
        "inline_keyboard": [
            [
                {"text": "✅ قبول", "callback_data": f"ord:ok:{order_id}"},
                {"text": "❌ رفض", "callback_data": f"ord:no:{order_id}"},
            ]
        ]
    }


def support_kb(support_val: str) -> dict:
    cleaned = re.sub(r"[^\d+]", "", support_val)
    buttons = []
    if len(cleaned) >= 7:
        tel_num = cleaned if cleaned.startswith("+") else f"+{cleaned}"
        buttons.append([{"text": f"📲 اتصال: {support_val}", "url": f"tel:{tel_num}"}])
    uname = support_val.lstrip("@").strip()
    if re.fullmatch(r"[A-Za-z0-9_]{4,32}", uname) and not support_val.replace("+", "").isdigit():
        buttons.append([{"text": "💬 مراسلة الدعم", "url": f"https://t.me/{uname}"}])
    buttons.append([{"text": "🔙 رجوع للقائمة", "callback_data": "menu:home"}])
    return {"inline_keyboard": buttons}


def build_home_text(u: dict) -> str:
    return (
        f"أهلاً بك يا <b>{u['name']}</b> 👋\n"
        f"💰 رصيدك الحالي: <b>{float(u.get('balance', 0)):g}</b>\n"
        f"• أقل مبلغ للشحن: <b>{MIN_DEPOSIT:g}</b>\n"
        f"• أقل مبلغ للسحب: <b>{MIN_WITHDRAW:g}</b> (خصم 10% أغراض تشغيلية)\n\n"
        f"اختر من الأزرار بالأسفل:"
    )


def send_home_menu(chat_id: int, uid: int, name: str, message_id: int | None = None):
    u = ensure_user(uid, name)
    txt = build_home_text(u)
    kb = main_inline_kb(uid, u["token"])
    if message_id:
        edit_msg_text(chat_id, message_id, txt, kb)
    else:
        send_msg(chat_id, txt, kb)


def cancel_to_main(uid: int, chat_id: int, name: str, note: str = "تم إلغاء العملية والعودة للقائمة."):
    USER_STATES.pop(uid, None)
    u = ensure_user(uid, name)
    send_msg(chat_id, f"{note}\n\n{build_home_text(u)}", main_inline_kb(uid, u["token"]))


# --- معالجة الرسائل النصية / الإثباتات ---
def handle_message(msg: dict):
    chat_id = msg["chat"]["id"]
    from_user = msg.get("from", {})
    uid = from_user.get("id")
    if not uid:
        return
    name = (from_user.get("first_name", "") + " " + from_user.get("last_name", "")).strip() or "مستخدم"
    text = (msg.get("text") or "").strip()
    photos = msg.get("photo") or []
    photo_id = photos[-1]["file_id"] if photos else None
    caption = (msg.get("caption") or "").strip()

    if text in ("/start", "/cancel"):
        USER_STATES.pop(uid, None)
        send_home_menu(chat_id, uid, name)
        return

    state_info = USER_STATES.get(uid)
    if not state_info:
        send_home_menu(chat_id, uid, name)
        return

    st = state_info.get("state")

    if st == "dep_amount":
        try:
            amt = float(text.replace(",", "."))
            if amt < MIN_DEPOSIT:
                send_msg(
                    chat_id,
                    f"❌ أقل مبلغ للشحن هو <b>{MIN_DEPOSIT:g}</b>. أرسل مبلغاً يساوي {MIN_DEPOSIT:g} أو أكثر:",
                    back_inline_kb(),
                )
                return
        except ValueError:
            send_msg(
                chat_id,
                f"❌ اكتب مبلغاً صحيحاً (الحد الأدنى <b>{MIN_DEPOSIT:g}</b>):",
                back_inline_kb(),
            )
            return
        method = state_info.get("method", "syriatel")
        USER_STATES[uid] = {"state": "dep_proof", "method": method, "amt": amt}
        send_msg(chat_id, "أرسل <b>رقم العملية</b> أو <b>صورة إشعار التحويل</b>:", back_inline_kb())
        return

    if st == "dep_proof":
        amt = state_info["amt"]
        method = state_info.get("method", "syriatel")
        method_label = "سيرياتيل كاش" if method == "syriatel" else "شام كاش"
        info = caption or text or "إثبات مرفق"
        oid = create_order(uid, "deposit", method, amt, info, photo_id)
        USER_STATES.pop(uid, None)
        u = ensure_user(uid, name)
        send_msg(
            chat_id,
            f"✅ تم إرسال طلب الشحن ({method_label}) رقم <b>#{oid}</b> بقيمة <b>{amt:g}</b>.",
            main_inline_kb(uid, u["token"]),
        )
        cap = (
            f"📥 <b>طلب شحن #{oid}</b> ({method_label})\n"
            f"👤 من: {name} (<code>{uid}</code>)\n"
            f"💵 المبلغ: <b>{amt:g}</b>\n"
            f"📝 التفاصيل: {info}"
        )
        for aid in ADMIN_IDS:
            if photo_id:
                send_photo(aid, photo_id, cap, decision_kb(oid))
            else:
                send_msg(aid, cap, decision_kb(oid))
        return

    if st == "wd_amount":
        try:
            amt = float(text.replace(",", "."))
            if amt < MIN_WITHDRAW:
                send_msg(
                    chat_id,
                    f"❌ أقل مبلغ للسحب هو <b>{MIN_WITHDRAW:g}</b>. أرسل مبلغاً يساوي {MIN_WITHDRAW:g} أو أكثر:",
                    back_inline_kb(),
                )
                return
        except ValueError:
            send_msg(
                chat_id,
                f"❌ اكتب مبلغاً صحيحاً (الحد الأدنى للسحب <b>{MIN_WITHDRAW:g}</b>):",
                back_inline_kb(),
            )
            return
        u = get_user(uid)
        bal = float(u.get("balance", 0.0)) if u else 0.0
        if bal < amt:
            send_msg(
                chat_id,
                f"❌ رصيدك الحالي (<b>{bal:g}</b>) غير كافٍ لسحب <b>{amt:g}</b>. أرسل مبلغاً أقل:",
                back_inline_kb(),
            )
            return
        ops_fee, net_payout = calc_withdraw_breakdown(amt)
        USER_STATES[uid] = {
            "state": "wd_target",
            "amt": amt,
            "ops_fee": ops_fee,
            "net_payout": net_payout,
        }
        send_msg(
            chat_id,
            f"📊 تفاصيل السحب:\n"
            f"• المبلغ المخصوم من الرصيد: <b>{amt:g}</b>\n"
            f"• نسبة الأغراض التشغيلية (10%): <b>{ops_fee:g}</b>\n"
            f"• الصافي المستحق لك: <b>{net_payout:g}</b>\n\n"
            f"أرسل الآن <b>رقم السيرياتيل كاش أو شام كاش</b> أو بيانات الاستلام:",
            back_inline_kb(),
        )
        return

    if st == "wd_target":
        if not text:
            send_msg(chat_id, "❌ أرسل بيانات الاستلام:", back_inline_kb())
            return
        amt = float(state_info["amt"])
        ops_fee, net_payout = calc_withdraw_breakdown(amt)
        u = get_user(uid)
        bal = float(u.get("balance", 0.0)) if u else 0.0
        if bal < amt:
            cancel_to_main(uid, chat_id, name, "❌ رصيدك غير كافٍ.")
            return
        fb_patch(f"users/{uid}", {"balance": round(bal - amt, 2)})
        oid = create_order(
            uid,
            "withdraw",
            "wallet",
            amt,
            text,
            ops_fee=ops_fee,
            net_amount=net_payout,
        )
        USER_STATES.pop(uid, None)
        u_after = ensure_user(uid, name)
        send_msg(
            chat_id,
            f"✅ تم تسجيل طلب السحب رقم <b>#{oid}</b>:\n"
            f"• المبلغ المطلوب: <b>{amt:g}</b>\n"
            f"• الأغراض التشغيلية (10%): <b>{ops_fee:g}</b>\n"
            f"• الصافي للاستلام: <b>{net_payout:g}</b>",
            main_inline_kb(uid, u_after["token"]),
        )
        txt = (
            f"📤 <b>طلب سحب #{oid}</b>\n"
            f"👤 من: {name} (<code>{uid}</code>)\n"
            f"💵 المبلغ الإجمالي: <b>{amt:g}</b>\n"
            f"⚙️ أغراض تشغيلية (10%): <b>{ops_fee:g}</b>\n"
            f"💸 الصافي للتحويل: <b>{net_payout:g}</b>\n"
            f"📲 الاستلام: <code>{text}</code>"
        )
        for aid in ADMIN_IDS:
            send_msg(aid, txt, decision_kb(oid))
        return

    if st == "admin_setting" and is_admin(uid):
        if not text:
            send_msg(chat_id, "❌ القيمة لا يمكن أن تكون فارغة. أرسل القيمة الجديدة:", back_inline_kb())
            return
        key = state_info["key"]
        set_setting(key, text)
        USER_STATES.pop(uid, None)
        names_map = {
            "syriatel_code": "كود سيرياتيل كاش",
            "shamcash_code": "كود شام كاش",
            "support_contact": "رقم/بيانات الدعم",
        }
        lbl = names_map.get(key, key)
        u_adm = ensure_user(uid, name)
        send_msg(
            chat_id,
            f"✅ تم تحديث <b>{lbl}</b> إلى: <code>{text}</code>",
            main_inline_kb(uid, u_adm["token"]),
        )


# --- معالجة ضغطات الأزرار داخل الرسائل ---
def handle_callback(cb: dict):
    cb_id = cb["id"]
    from_user = cb.get("from", {})
    uid = from_user.get("id")
    if not uid:
        return
    name = (from_user.get("first_name", "") + " " + from_user.get("last_name", "")).strip() or "مستخدم"
    data = cb.get("data") or ""
    msg = cb.get("message") or {}
    chat_id = msg.get("chat", {}).get("id", uid)
    message_id = msg.get("message_id")

    if data == "menu:home":
        USER_STATES.pop(uid, None)
        send_home_menu(chat_id, uid, name, message_id)
        answer_cb(cb_id)
        return

    if data == "menu:profile":
        u = ensure_user(uid, name)
        txt = (
            f"👤 <b>حسابك:</b>\n"
            f"• الاسم: {u['name']}\n"
            f"• الآيدي: <code>{u['tg_id']}</code>\n"
            f"• الرصيد: <b>{float(u.get('balance', 0)):g}</b>"
        )
        kb = {
            "inline_keyboard": [
                [{"text": "🎮 فتح الألعاب (Mini App)", "web_app": {"url": site_link_for(u["token"])}}],
                [{"text": "🔙 رجوع للقائمة", "callback_data": "menu:home"}],
            ]
        }
        if message_id:
            edit_msg_text(chat_id, message_id, txt, kb)
        else:
            send_msg(chat_id, txt, kb)
        answer_cb(cb_id)
        return

    if data == "menu:balance":
        u = ensure_user(uid, name)
        answer_cb(cb_id, f"رصيدك الحالي: {float(u.get('balance', 0)):g}", show_alert=True)
        return

    if data.startswith("menu:dep:"):
        method = data.split(":", 2)[2]
        ensure_user(uid, name)
        USER_STATES[uid] = {"state": "dep_amount", "method": method}
        if method == "syriatel":
            code = get_setting("syriatel_code", "000000")
            txt = (
                f"📥 <b>الشحن عبر سيرياتيل كاش</b>\n"
                f"كود التحويل الحالي: <code>{code}</code>\n"
                f"أقل مبلغ للشحن: <b>{MIN_DEPOSIT:g}</b>\n\n"
                f"أرسل <b>المبلغ</b> الذي حوّلته (أرقام فقط):"
            )
        else:
            code = get_setting("shamcash_code", "SHAM-000000")
            txt = (
                f"🏦 <b>الشحن عبر شام كاش</b>\n"
                f"كود / حساب التحويل الحالي: <code>{code}</code>\n"
                f"أقل مبلغ للشحن: <b>{MIN_DEPOSIT:g}</b>\n\n"
                f"أرسل <b>المبلغ</b> الذي حوّلته (أرقام فقط):"
            )
        if message_id:
            edit_msg_text(chat_id, message_id, txt, back_inline_kb())
        else:
            send_msg(chat_id, txt, back_inline_kb())
        answer_cb(cb_id)
        return

    if data == "menu:withdraw":
        u = ensure_user(uid, name)
        bal = float(u.get("balance", 0.0))
        USER_STATES[uid] = {"state": "wd_amount"}
        txt = (
            f"📤 رصيدك المتاح: <b>{bal:g}</b>\n"
            f"• أقل مبلغ للسحب: <b>{MIN_WITHDRAW:g}</b>\n"
            f"• نسبة الأغراض التشغيلية: <b>10%</b>\n\n"
            f"أرسل <b>المبلغ</b> المطلوب سحبه:"
        )
        if message_id:
            edit_msg_text(chat_id, message_id, txt, back_inline_kb())
        else:
            send_msg(chat_id, txt, back_inline_kb())
        answer_cb(cb_id)
        return

    if data == "menu:orders":
        ensure_user(uid, name)
        orders = get_user_orders(uid, limit=6)
        if not orders:
            txt = "📜 لا يوجد لديك طلبات سابقة حتى الآن."
        else:
            status_ar = {
                "pending": "⏳ قيد المراجعة",
                "approved": "✅ مقبول",
                "rejected": "❌ مرفوض",
            }
            kind_ar = {
                "deposit": "شحن",
                "withdraw": "سحب",
            }
            lines = ["📜 <b>آخر طلباتك:</b>"]
            for o in orders:
                k = kind_ar.get(o.get("kind", ""), o.get("kind", ""))
                st = status_ar.get(o.get("status", ""), o.get("status", ""))
                amt = float(o.get("amount", 0))
                if o.get("kind") == "withdraw":
                    net = float(o.get("net_amount", round(amt * 0.9, 2)))
                    lines.append(f"• <b>{k}</b> ({amt:g} | صافي {net:g}) — {st}")
                else:
                    lines.append(f"• <b>{k}</b> ({amt:g}) — {st}")
            txt = "\n".join(lines)
        if message_id:
            edit_msg_text(chat_id, message_id, txt, back_inline_kb())
        else:
            send_msg(chat_id, txt, back_inline_kb())
        answer_cb(cb_id)
        return

    if data == "menu:bonus":
        u = ensure_user(uid, name)
        now_ts = int(time.time())
        last_b = int(u.get("last_bonus", 0) or 0)
        cooldown = 86400
        if now_ts - last_b < cooldown:
            rem = cooldown - (now_ts - last_b)
            hrs = rem // 3600
            mins = (rem % 3600) // 60
            answer_cb(cb_id, f"الهدية اليومية متاحة بعد {hrs} ساعة و {mins} دقيقة", show_alert=True)
            return
        bonus_amt = 10.0
        new_bal = round(float(u.get("balance", 0.0)) + bonus_amt, 2)
        fb_patch(f"users/{uid}", {"balance": new_bal, "last_bonus": now_ts})
        u["balance"] = new_bal
        answer_cb(cb_id, f"مبروك! حصلت على هدية يومية +{bonus_amt:g}", show_alert=True)
        if message_id:
            edit_msg_text(chat_id, message_id, build_home_text(u), main_inline_kb(uid, u["token"]))
        return

    if data == "menu:support":
        sup = get_setting("support_contact", "+963900000000")
        txt = (
            f"📞 <b>التواصل مع الدعم الفني</b>\n"
            f"رقم / بيانات الدعم الحالية: <code>{sup}</code>"
        )
        if message_id:
            edit_msg_text(chat_id, message_id, txt, support_kb(sup))
        else:
            send_msg(chat_id, txt, support_kb(sup))
        answer_cb(cb_id)
        return

    if data == "menu:admin":
        if not is_admin(uid):
            answer_cb(cb_id, "غير مسموح", True)
            return
        USER_STATES.pop(uid, None)
        s_code = get_setting("syriatel_code", "000000")
        c_code = get_setting("shamcash_code", "SHAM-000000")
        sup = get_setting("support_contact", "+963900000000")
        ops_total = float(fb_get("stats/ops_total") or 0.0)
        txt = (
            f"⚙️ <b>لوحة الأدمن</b>\n"
            f"• كود سيرياتيل كاش: <code>{s_code}</code>\n"
            f"• كود شام كاش: <code>{c_code}</code>\n"
            f"• رقم/بيانات الدعم: <code>{sup}</code>\n"
            f"• إجمالي الأغراض التشغيلية (10%): <b>{ops_total:g}</b>\n"
            f"• أقل شحن: <b>{MIN_DEPOSIT:g}</b> | أقل سحب: <b>{MIN_WITHDRAW:g}</b>"
        )
        if message_id:
            edit_msg_text(chat_id, message_id, txt, admin_panel_kb())
        else:
            send_msg(chat_id, txt, admin_panel_kb())
        answer_cb(cb_id)
        return

    if data.startswith("adm:set:"):
        if not is_admin(uid):
            answer_cb(cb_id, "غير مسموح", True)
            return
        key = data.split(":", 2)[2]
        prompts = {
            "syriatel_code": "أرسل كود سيرياتيل كاش الجديد:",
            "shamcash_code": "أرسل كود/حساب شام كاش الجديد:",
            "support_contact": "أرسل رقم الدعم الجديد (مثال: +9639xxxxxxxx) أو يوزر الدعم:",
        }
        USER_STATES[uid] = {"state": "admin_setting", "key": key}
        txt = prompts.get(key, "أرسل القيمة الجديدة:")
        if message_id:
            edit_msg_text(chat_id, message_id, txt, back_inline_kb())
        else:
            send_msg(chat_id, txt, back_inline_kb())
        answer_cb(cb_id)
        return

    if data.startswith("ord:"):
        if not is_admin(uid):
            answer_cb(cb_id, "غير مسموح", True)
            return
        _, act, oid = data.split(":", 2)
        approve = act == "ok"
        ok, res, order = decide_order(oid, approve)
        if not ok:
            answer_cb(cb_id, res, True)
            return
        label = "مقبول ✅" if approve else "مرفوض ❌"
        answer_cb(cb_id, label)
        if order:
            u = get_user(order["tg_id"])
            bal = float(u.get("balance", 0.0)) if u else 0.0
            extra = ""
            if order.get("kind") == "withdraw" and approve:
                net = float(order.get("net_amount", round(float(order["amount"]) * 0.9, 2)))
                extra = f"\n💸 الصافي المستحق: <b>{net:g}</b>"
            send_msg(
                order["tg_id"],
                f"تحديث طلب رقم <b>#{oid}</b> (<b>{float(order['amount']):g}</b>): <b>{label}</b>{extra}\n"
                f"💰 رصيدك الحالي: <b>{bal:g}</b>",
            )


async def poll_loop():
    start_keepalive_server()
    init_defaults()
    print("Bot started successfully! Send /start on Telegram.")
    offset = None
    while True:
        params = {"timeout": 25}
        if offset is not None:
            params["offset"] = offset
        url = f"{TG_API}/getUpdates?{urllib.parse.urlencode(params)}"
        try:
            with urllib.request.urlopen(url, timeout=30) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            if data.get("ok"):
                for upd in data.get("result", []):
                    offset = upd["update_id"] + 1
                    if "message" in upd:
                        handle_message(upd["message"])
                    elif "callback_query" in upd:
                        handle_callback(upd["callback_query"])
        except Exception as e:
            print("Polling error:", e)
            await asyncio.sleep(3)
        await asyncio.sleep(0.2)


if __name__ == "__main__":
    asyncio.run(poll_loop())
