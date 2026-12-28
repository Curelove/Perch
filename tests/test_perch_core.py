"""Perch comprehensive unit, migration, mock-notifier, DPAPI, QR, and live zero-login tests."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = Path(__file__).resolve().parent.parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from perch import auth, bili_api, clues, db, network, notifiers, pm_engine, qr_svg, scanner, weixin_ilink, server


def test_clues_and_obfuscation() -> None:
    text = (
        "整理好了，代码在 github点com / Curelove / Perch ，网盘 pan . quark . cn / s / abc123456 "
        "提取码：9527，或者看专栏 cv1234567，备用度盘 /s/1AbCdEfGh99"
    )
    c = clues.extract_clues(text)
    assert "https://github.com/Curelove/Perch" in c["github_urls"], c
    assert "https://pan.quark.cn/s/abc123456" in c["netdisk_urls"], c
    assert "https://pan.baidu.com/s/1AbCdEfGh99" in c["netdisk_urls"], c
    assert "9527" in c["extract_codes"], c
    assert "cv1234567" in c["cvids"], c
    assert c["has_direct_resource"] is True
    assert len(clues.PRESETS) == 4

    c_contact = clues.extract_clues("回复 @路人 :你加我吧 1008612345")
    flat = clues.flatten_resource_items(c_contact)
    assert any(it["kind"] == "contact" and it["label"] == "联系方式" and it["value"] == "1008612345" for it in flat), flat
    print("[PASS] test_clues_and_obfuscation")


def test_qr_poll_falsy_zero_and_errors() -> None:
    """Regression test: data.code == 0 MUST succeed (never turned into -1 -> retry -> 86038 expired!)."""
    orig_get = network.bili_get_json
    orig_check = auth.check_auth_status
    try:
        with tempfile.TemporaryDirectory(prefix="perch_qr_reg_") as td:
            store = Path(td) / "auth.dpapi"

            # 1. Simulate Bilibili returning data.code == 0 (falsy int 0!) with Set-Cookie
            def mock_ok(url, **kwargs):
                return (
                    {"code": 0, "data": {"code": 0, "refresh_token": "ref_xyz", "url": ""}},
                    [
                        "SESSDATA=mock_sess_ok; Path=/; HttpOnly",
                        "bili_jct=mock_jct_ok; Path=/",
                        "DedeUserID=123456; Path=/",
                    ],
                )

            network.bili_get_json = mock_ok
            auth.check_auth_status = lambda store_path=None: {
                "mode": "logged_in",
                "logged_in": True,
                "expired": False,
                "uid": 123456,
                "uname": "测试号",
            }
            res = auth.poll_qr_login("mock_key_0", store_path=store)
            assert res["ok"] is True and res["status"] == "done" and res["code"] == 0, res
            saved = auth.load_session(store_path=store)
            assert saved and saved["sessdata"] == "mock_sess_ok" and saved["dedeuserid"] == "123456"

            # 2. Simulate non-86038 Bilibili error -> MUST return status='error' with exact code, NEVER 'expired'
            network.bili_get_json = lambda url, **kw: ({"code": 0, "data": {"code": 86999, "message": "风控校验"}}, [])
            res_err = auth.poll_qr_login("mock_key_err", store_path=store)
            assert res_err["ok"] is False and res_err["status"] == "error" and "86999" in res_err["message"], res_err

            # 3. Simulate network exception -> MUST return status='network_error', NEVER 'expired'
            def mock_net_err(url, **kw):
                raise ConnectionRefusedError("[WinError 10061] refused")

            network.bili_get_json = mock_net_err
            res_net = auth.poll_qr_login("mock_key_net", store_path=store)
            assert res_net["ok"] is False and res_net["status"] == "network_error", res_net
    finally:
        network.bili_get_json = orig_get
        auth.check_auth_status = orig_check
    print("[PASS] test_qr_poll_falsy_zero_and_errors")


def test_qq_bot_protocols_and_humanized_errors() -> None:
    """Verify Satori, Milky, OneBot HTTP, and humanized WinError 10061 messages."""
    hits: list[dict] = []

    class MockBotHub(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            hits.append({
                "path": self.path,
                "auth": self.headers.get("Authorization"),
                "platform": self.headers.get("X-Platform"),
                "self_id": self.headers.get("X-Self-ID"),
                "body": body,
            })
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"code":0,"retcode":0,"status":"ok","message":"success"}')

    srv = HTTPServer(("127.0.0.1", 0), MockBotHub)
    port = srv.server_port
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    digest = {
        "title": "Perch 测试",
        "toast_body": "正文",
        "text": "测试消息内容",
        "markdown": "测试消息内容",
        "html": "<p>测试</p>",
        "first_target_key": "BV1",
        "first_jump_url": "https://www.bilibili.com/video/BV1",
        "count": 1,
    }
    try:
        r_sat = notifiers.dispatch_channel(
            {
                "kind": "satori",
                "config": {
                    "base_url": f"http://127.0.0.1:{port}",
                    "token": "sat_tok",
                    "platform": "chronocat",
                    "self_id": "88888",
                    "channel_id": "group_123",
                },
            },
            digest,
        )
        assert r_sat["ok"] is True, r_sat
        assert hits[-1]["path"] == "/v1/message.create" and hits[-1]["platform"] == "chronocat" and hits[-1]["self_id"] == "88888"

        r_milky = notifiers.dispatch_channel(
            {
                "kind": "milky",
                "config": {
                    "base_url": f"http://127.0.0.1:{port}",
                    "token": "mk_tok",
                    "target_type": "group",
                    "target_id": "999888",
                },
            },
            digest,
        )
        assert r_milky["ok"] is True, r_milky
        assert hits[-1]["path"] == "/api/send_group_message" and hits[-1]["body"]["group_id"] == 999888
        assert hits[-1]["body"]["message"][0]["type"] == "text"

        # Humanized error test for connection refused (WinError 10061)
        msg = notifiers.humanize_error(ConnectionRefusedError("[WinError 10061] 由于目标计算机积极拒绝，无法连接。"), "127.0.0.1:3001")
        assert "服务未启动" in msg and "127.0.0.1:3001" in msg and "10061" in msg, msg
    finally:
        srv.shutdown()
        srv.server_close()
    print("[PASS] test_qq_bot_protocols_and_humanized_errors")


def test_qr_svg_and_dpapi() -> None:
    sample_url = "https://passport.bilibili.com/h5-app/passport/login/scan?navhide=1&qrcode_key=0123456789abcdef0123456789abcdef&from=main-fe-header"
    svg = qr_svg.render_qr_svg(sample_url)
    assert svg.startswith("<svg") and "<rect " in svg and svg.endswith("</svg>")
    data_uri = qr_svg.render_qr_data_uri(sample_url)
    assert data_uri.startswith("data:image/svg+xml;base64,")

    # Verify QR actually decodes if opencv-python is available in the local test env
    try:
        import cv2  # type: ignore
        import numpy as np  # type: ignore

        mat = qr_svg.encode_qr_matrix(sample_url)
        n = len(mat)
        border = 4
        scale = 6
        img = np.full(((n + border * 2) * scale, (n + border * 2) * scale), 255, dtype=np.uint8)
        for y, row in enumerate(mat):
            for x, val in enumerate(row):
                if val:
                    y0 = (y + border) * scale
                    x0 = (x + border) * scale
                    img[y0 : y0 + scale, x0 : x0 + scale] = 0
        det = cv2.QRCodeDetector()
        decoded, _, _ = det.detectAndDecode(img)
        assert decoded == sample_url, f"QR decode mismatch: {decoded!r} != {sample_url!r}"
        print("[PASS] test_qr_svg_opencv_real_decode")
    except ImportError:
        print("[INFO] cv2 not installed; skipping raster QR decode check (matrix generated cleanly)")

    with tempfile.TemporaryDirectory(prefix="perch_dpapi_") as td:
        store = Path(td) / "auth.dpapi"
        auth.save_session(
            {"sessdata": "secret_sess_token_123", "bili_jct": "csrf_abc", "dedeuserid": "12345"},
            store_path=store,
        )
        raw_bytes = store.read_bytes()
        if sys.platform == "win32":
            assert b"secret_sess_token_123" not in raw_bytes, "DPAPI ciphertext leaked plaintext!"
        loaded = auth.load_session(store_path=store)
        assert loaded and loaded["sessdata"] == "secret_sess_token_123"
        assert auth.clear_session(store_path=store) is True
        assert auth.load_session(store_path=store) is None
    print("[PASS] test_qr_svg_and_dpapi")


def test_annealing_schedule() -> None:
    now = 1_800_000_000
    n_active = scanner.compute_next_check_at(
        now=now, created_at=now - 3600, last_signal_at=0, base_interval_min=20, smart_backoff=True
    )
    n_warm = scanner.compute_next_check_at(
        now=now, created_at=now - 4 * 86400, last_signal_at=0, base_interval_min=20, smart_backoff=True
    )
    n_cool = scanner.compute_next_check_at(
        now=now, created_at=now - 15 * 86400, last_signal_at=0, base_interval_min=20, smart_backoff=True
    )
    n_cold = scanner.compute_next_check_at(
        now=now, created_at=now - 45 * 86400, last_signal_at=0, base_interval_min=20, smart_backoff=True
    )
    assert 15 * 60 <= (n_active - now) <= 25 * 60
    assert 30 * 60 <= (n_warm - now) <= 50 * 60
    assert 60 * 60 <= (n_cool - now) <= 100 * 60
    assert 180 * 60 <= (n_cold - now) <= 300 * 60
    print("[PASS] test_annealing_schedule")


def test_idempotent_multi_channel_notifiers_and_rss() -> None:
    received: list[dict] = []
    fail_flag = {"fail": True}

    class MockOneBot(BaseHTTPRequestHandler):
        def log_message(self, *args):
            return

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            body = json.loads(self.rfile.read(n).decode("utf-8"))
            if fail_flag["fail"]:
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"status":"failed"}')
                return
            received.append({"path": self.path, "auth": self.headers.get("Authorization"), "body": body})
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"status":"ok","retcode":0}')

    srv = HTTPServer(("127.0.0.1", 0), MockOneBot)
    port = srv.server_port
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()

    try:
        with tempfile.TemporaryDirectory(prefix="perch_notify_") as td:
            tdb = Path(td) / "perch.db"
            db.init_db(tdb)
            db.upsert_notify_channel(
                "onebot_test",
                "onebot_v11",
                "测试 OneBot",
                True,
                {"base_url": f"http://127.0.0.1:{port}", "token": "tok123", "target_type": "private", "target_id": "10001"},
                db_path=tdb,
            )
            conn = db.get_conn(tdb)
            now = db.now_ts()
            conn.execute(
                "INSERT INTO targets(target_key, target_type, bvid, title, author, jump_url, baseline_done, created_at, updated_at) "
                "VALUES ('BV1TEST00001', 'video', 'BV1TEST00001', '测试蹲更视频', '测试UP', 'https://www.bilibili.com/video/BV1TEST00001', 1, ?, ?)",
                (now, now),
            )
            db.insert_signal_if_new(
                conn,
                {
                    "target_key": "BV1TEST00001",
                    "fingerprint": "fp_unit_1",
                    "channel": "pinned_added",
                    "priority": "high",
                    "is_baseline": False,
                    "notify_status": "pending",
                    "author_name": "测试UP",
                    "author_mid": 100,
                    "is_up": True,
                    "title": "UP 主新增置顶",
                    "content": "链接放这里了 https://github.com/Curelove/Perch",
                    "clues": clues.extract_clues("https://github.com/Curelove/Perch"),
                    "jump_url": "https://www.bilibili.com/video/BV1TEST00001#reply1",
                },
            )
            conn.commit()
            conn.close()

            _, seq_before = notifiers.pop_host_events_since(0)
            # Round 1: desktop_toast succeeds, onebot fails -> signal remains pending for onebot
            r1 = notifiers.flush_pending_notifications(db_path=tdb)
            assert r1["ok"] is False and r1["sent"] == 0
            ev1, seq_after_1 = notifiers.pop_host_events_since(seq_before)
            assert len(ev1) == 1 and "测试蹲更视频" in ev1[0]["body"]

            # Round 2: onebot recovers -> onebot delivers, desktop_toast MUST NOT duplicate!
            fail_flag["fail"] = False
            r2 = notifiers.flush_pending_notifications(db_path=tdb)
            assert r2["ok"] is True and r2["sent"] == 1
            ev2, _ = notifiers.pop_host_events_since(seq_after_1)
            assert len(ev2) == 0, f"Desktop toast duplicated! {ev2}"
            assert len(received) == 1 and received[0]["auth"] == "Bearer tok123"
            assert received[0]["body"]["user_id"] == 10001

            # RSS check
            rss = notifiers.build_rss_xml(db_path=tdb)
            assert "<rss version=\"2.0\">" in rss and "测试蹲更视频" in rss
    finally:
        srv.shutdown()
        srv.server_close()
    print("[PASS] test_idempotent_multi_channel_notifiers_and_rss")


def test_pm_rule_matching_and_filters() -> None:
    # 1. Double-serialized Bilibili PM content parsing
    t1, imgs1 = bili_api.parse_pm_msg_content(1, '{"content":"您好，想咨询一下商单合作报价"}')
    assert t1 == "您好，想咨询一下商单合作报价" and imgs1 == []
    t2, imgs2 = bili_api.parse_pm_msg_content(2, '{"url":"https://i0.hdslb.com/bfs/test.jpg"}')
    assert t2 == "[图片]" and len(imgs2) == 1
    t5, _ = bili_api.parse_pm_msg_content(5, '{"content":"xxx"}')
    assert "撤回" in t5

    my_uid = 999999
    now_local = int(time.time())
    sender_biz = {
        "uid": 1001, "name": "某品牌方", "face": "https://i0.hdslb.com/bfs/face/a.jpg",
        "followers": 25000, "level": 5, "official_type": 1, "official_title": "官方机构",
        "relation_attr": 0, "be_relation_attr": 2,
    }
    msg_biz = {
        "talker_id": 1001, "sender_uid": 1001, "msg_key": "k1", "msg_seqno": 10,
        "msg_type": 1, "text": "您好，这里有商单合作需求，资料放 https://github.com/Curelove/Perch",
        "images": [], "timestamp": now_local,
    }
    # Own message must NEVER trigger
    own_msg = dict(msg_biz, sender_uid=my_uid)
    ok_own, _, _ = pm_engine.evaluate_pm_rule({"mode": "rule", "relation_scope": "all"}, own_msg, sender_biz, {}, my_uid)
    assert ok_own is False

    # High-follower + level + official + keyword + exclude + link combo
    rule_combo = {
        "mode": "rule", "relation_scope": "follower",
        "min_followers": 10000, "max_followers": 50000,
        "min_level": 4, "max_level": 6, "official_only": True,
        "keywords": "商单, 合作", "exclude_keywords": "兼职, 刷单",
        "require_links": True,
    }
    ok_hit, reasons, ext = pm_engine.evaluate_pm_rule(rule_combo, msg_biz, sender_biz, {"is_follow": 0}, my_uid)
    assert ok_hit is True and any("商单" in x for x in reasons) and ext.get("has_direct_resource"), (ok_hit, reasons)

    # Exclude keyword blocks spam cleanly
    spam_msg = dict(msg_biz, text="您好，有商单合作兼职刷单日结")
    ok_spam, _, _ = pm_engine.evaluate_pm_rule(rule_combo, spam_msg, sender_biz, {"is_follow": 0}, my_uid)
    assert ok_spam is False

    # Follower out-of-range fails
    rule_hi = dict(rule_combo, min_followers=50000)
    ok_hi, _, _ = pm_engine.evaluate_pm_rule(rule_hi, msg_biz, sender_biz, {"is_follow": 0}, my_uid)
    assert ok_hi is False

    # Reply-after-my-msg filter
    rule_reply = {"mode": "person", "target_uids": [1001], "only_after_my_msg": True}
    ok_before, _, _ = pm_engine.evaluate_pm_rule(rule_reply, msg_biz, sender_biz, {"last_my_msg_ts": now_local + 60}, my_uid)
    assert ok_before is False
    ok_after, r_after, _ = pm_engine.evaluate_pm_rule(rule_reply, msg_biz, sender_biz, {"last_my_msg_ts": now_local - 60}, my_uid)
    assert ok_after is True and "回复了你的私信" in r_after

    # Daily time window (including overnight wrap)
    assert pm_engine._in_daily_window(1700000000, "", "") is True
    from datetime import datetime
    dt_noon = int(datetime(2026, 12, 27, 12, 30).timestamp())
    dt_late = int(datetime(2026, 12, 27, 23, 30).timestamp())
    assert pm_engine._in_daily_window(dt_noon, "09:00", "22:00") is True
    assert pm_engine._in_daily_window(dt_late, "09:00", "22:00") is False
    assert pm_engine._in_daily_window(dt_late, "22:00", "08:00") is True
    assert pm_engine._in_daily_window(dt_noon, "22:00", "08:00") is False
    print("[PASS] test_pm_rule_matching_and_filters")


def test_pm_poll_baseline_muted_and_desktop_toast() -> None:
    with tempfile.TemporaryDirectory(prefix="perch_pm_") as td:
        tdb = Path(td) / "perch.db"
        db.init_db(tdb)
        db.upsert_pm_rule({
            "id": "pm_r_active", "mode": "rule", "name": "商单监控",
            "enabled": True, "muted": False, "relation_scope": "all", "keywords": "商单",
        }, tdb)
        db.upsert_pm_rule({
            "id": "pm_r_muted", "mode": "rule", "name": "静音归档",
            "enabled": True, "muted": True, "relation_scope": "all", "keywords": "商单",
        }, tdb)

        state = {"round": 1}
        orig_uid = pm_engine._get_logged_in_uid
        orig_sess = bili_api.fetch_pm_sessions
        orig_msgs = bili_api.fetch_pm_session_msgs
        orig_cards = bili_api.fetch_user_cards_batch
        orig_card_detail = bili_api.fetch_user_card_detail
        try:
            pm_engine._get_logged_in_uid = lambda: 888888
            bili_api.fetch_user_cards_batch = lambda uids: {
                2001: {"uid": 2001, "name": "合作方小王", "face": "https://i0.hdslb.com/bfs/face/b.jpg", "level": 5, "official_type": -1, "official_title": ""}
            }
            bili_api.fetch_user_card_detail = lambda mid: {
                "uid": mid, "name": "合作方小王", "face": "https://i0.hdslb.com/bfs/face/b.jpg",
                "followers": 3200, "following": False, "level": 5, "official_type": -1, "official_title": "",
            }

            def fake_sessions(**kwargs):
                max_seq = 100 if state["round"] == 1 else 101
                return {"session_list": [{
                    "talker_id": 2001, "session_type": 1, "is_follow": 0, "max_seqno": max_seq,
                    "session_ts": int(time.time()), "account_info": {"name": "合作方小王"},
                }]}

            def fake_msgs(talker_id, **kwargs):
                msgs = [{
                    "sender_uid": 2001, "msg_key": "m100", "msg_seqno": 100, "msg_type": 1,
                    "content": '{"content":"历史商单记录"}', "timestamp": int(time.time()) - 300,
                }]
                if state["round"] >= 2:
                    msgs.append({
                        "sender_uid": 2001, "msg_key": "m101", "msg_seqno": 101, "msg_type": 1,
                        "content": '{"content":"新的商单报价发你看看"}', "timestamp": int(time.time()),
                    })
                return {"messages": msgs}

            bili_api.fetch_pm_sessions = fake_sessions
            bili_api.fetch_pm_session_msgs = fake_msgs

            _, seq0 = notifiers.pop_host_events_since(0)
            # Round 1: baseline only, zero popups!
            r1 = pm_engine.poll_pm_rules(trigger="test", db_path=tdb)
            assert r1["baseline_matches"] == 2 and r1["new_matches"] == 0, r1
            n1 = notifiers.flush_pending_pm_notifications(db_path=tdb)
            assert n1["sent"] == 0
            ev1, seq1 = notifiers.pop_host_events_since(seq0)
            assert len(ev1) == 0

            # Round 2: new incoming PM! Active rule fires rich desktop card, muted rule records silently
            state["round"] = 2
            r2 = pm_engine.poll_pm_rules(trigger="test", db_path=tdb)
            assert r2["new_matches"] == 2, r2
            n2 = notifiers.flush_pending_pm_notifications(db_path=tdb)
            assert n2["ok"] is True and n2["sent"] == 1, n2
            ev2, seq2 = notifiers.pop_host_events_since(seq1)
            assert len(ev2) == 1, ev2
            assert ev2[0]["category"] == "pm" and ev2[0]["pm_rule_id"] == "pm_r_active"
            assert "合作方小王" in ev2[0]["title"] and "商单报价" in ev2[0]["body"]
            assert ev2[0]["jump_url"] == "https://message.bilibili.com/#/whisper/mid2001"
            # Verify muted rule still captured unread record in DB
            muted_detail = db.get_pm_rule_detail("pm_r_muted", tdb)
            assert muted_detail and muted_detail["unread_count"] == 1
        finally:
            pm_engine._get_logged_in_uid = orig_uid
            bili_api.fetch_pm_sessions = orig_sess
            bili_api.fetch_pm_session_msgs = orig_msgs
            bili_api.fetch_user_cards_batch = orig_cards
            bili_api.fetch_user_card_detail = orig_card_detail
    print("[PASS] test_pm_poll_baseline_muted_and_desktop_toast")


def test_weixin_ilink_dpapi_and_send() -> None:
    with tempfile.TemporaryDirectory(prefix="perch_wx_") as td:
        store = Path(td) / "weixin_ilink.dpapi"
        weixin_ilink.save_state({
            "bot_token": "tok_wx_test",
            "baseurl": "https://ilinkai.weixin.qq.com",
            "ilink_bot_id": "abc@im.bot",
            "ilink_user_id": "u1@im.wechat",
            "context_token": "",
        }, store_path=store)
        loaded = weixin_ilink.load_state(store_path=store)
        assert loaded and loaded["bot_token"] == "tok_wx_test"
        if sys.platform == "win32":
            assert b"tok_wx_test" not in store.read_bytes(), "WeChat token must be DPAPI encrypted!"

        # Missing context_token must produce clear plain-Chinese prompt
        try:
            weixin_ilink.send_text("hello", store_path=store)
            assert False, "Expected ValueError without context_token"
        except ValueError as exc:
            assert "发一句" in str(exc)

        # With valid context_token -> mocked POST verifies exact iLink schema
        loaded["context_token"] = "ctx_live_123"
        loaded["context_updated_at"] = int(time.time())
        weixin_ilink.save_state(loaded, store_path=store)
        captured = {}
        orig_post = weixin_ilink._ilink_post
        try:
            def fake_post(url, payload, *, bot_token="", timeout=15.0):
                captured["url"] = url
                captured["payload"] = payload
                captured["bot_token"] = bot_token
                return {"ret": 0}
            weixin_ilink._ilink_post = fake_post
            res = weixin_ilink.send_text("Perch 测试推送", store_path=store)
            assert res["ok"] is True
            assert captured["url"].endswith("/ilink/bot/sendmessage")
            assert captured["bot_token"] == "tok_wx_test"
            msg = captured["payload"]["msg"]
            assert msg["message_type"] == 2 and msg["message_state"] == 2
            assert msg["context_token"] == "ctx_live_123"
            assert msg["item_list"][0]["text_item"]["text"] == "Perch 测试推送"
        finally:
            weixin_ilink._ilink_post = orig_post
    print("[PASS] test_weixin_ilink_dpapi_and_send")


def test_legacy_migration() -> None:
    import sqlite3

    with tempfile.TemporaryDirectory(prefix="perch_mig_") as td:
        env_legacy = os.environ.get("PERCH_LEGACY_DB", "").strip()
        if env_legacy and Path(env_legacy).exists():
            legacy = Path(env_legacy)
        else:
            legacy = Path(td) / "legacy_radar.db"
            lconn = sqlite3.connect(str(legacy))
            lconn.executescript(
                """
                CREATE TABLE videos (
                    bvid TEXT PRIMARY KEY,
                    aid INTEGER DEFAULT 0,
                    title TEXT DEFAULT '',
                    author TEXT DEFAULT '',
                    author_mid INTEGER DEFAULT 0,
                    cover_url TEXT DEFAULT '',
                    pubdate INTEGER DEFAULT 0,
                    description TEXT DEFAULT '',
                    stat_json TEXT DEFAULT '{}',
                    pinned_json TEXT DEFAULT '[]',
                    watch_note TEXT DEFAULT '',
                    source_type TEXT DEFAULT 'manual',
                    source_fav_id TEXT DEFAULT '',
                    source_fav_name TEXT DEFAULT '',
                    status TEXT DEFAULT 'watching',
                    monitor_up_dynamics INTEGER DEFAULT 1,
                    baseline_done INTEGER DEFAULT 1,
                    created_at INTEGER DEFAULT 0,
                    updated_at INTEGER DEFAULT 0,
                    last_checked_at INTEGER DEFAULT 0,
                    last_signal_at INTEGER DEFAULT 0,
                    last_error TEXT DEFAULT ''
                );
                CREATE TABLE signals (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    bvid TEXT DEFAULT '',
                    fingerprint TEXT UNIQUE,
                    channel TEXT DEFAULT '',
                    priority TEXT DEFAULT 'high',
                    is_baseline INTEGER DEFAULT 0,
                    is_read INTEGER DEFAULT 0,
                    notify_status TEXT DEFAULT 'sent',
                    author_name TEXT DEFAULT '',
                    author_mid INTEGER DEFAULT 0,
                    is_up INTEGER DEFAULT 0,
                    title TEXT DEFAULT '',
                    content TEXT DEFAULT '',
                    parent_author TEXT DEFAULT '',
                    parent_content TEXT DEFAULT '',
                    diff_before TEXT DEFAULT '',
                    diff_after TEXT DEFAULT '',
                    clues_json TEXT DEFAULT '{}',
                    jump_url TEXT DEFAULT '',
                    source_ts INTEGER DEFAULT 0,
                    created_at INTEGER DEFAULT 0,
                    notified_at INTEGER DEFAULT 0
                );
                INSERT INTO videos(bvid, aid, title, author, status, baseline_done, created_at, updated_at)
                VALUES ('BV1LEGACYTST', 123456, '旧版数据迁移测试', '测试UP', 'watching', 1, 1700000000, 1700000100);
                INSERT INTO signals(bvid, fingerprint, channel, priority, is_baseline, is_read, notify_status, author_name, is_up, title, content, jump_url, source_ts, created_at)
                VALUES ('BV1LEGACYTST', 'fp_legacy_1', 'pinned_added', 'high', 0, 0, 'sent', '测试UP', 1, 'UP 主新增置顶', 'https://github.com/Curelove/Perch', 'https://www.bilibili.com/video/BV1LEGACYTST', 1700000100, 1700000100);
                """
            )
            lconn.commit()
            lconn.close()

        tdb = Path(td) / "perch.db"
        res = db.import_legacy_radar_db(legacy, db_path=tdb)
        assert res["ok"] is True and res["imported_targets"] >= 1, res
        targets = db.list_targets_with_counts(tdb)
        assert len(targets) == res["imported_targets"]
        # Re-importing must be 100% idempotent (0 duplicates)
        res2 = db.import_legacy_radar_db(legacy, db_path=tdb)
        assert res2["imported_targets"] == 0 and res2["imported_signals"] == 0
        print(f"[PASS] test_legacy_migration (targets={res['imported_targets']}, signals={res['imported_signals']})")


def test_fav_scope_and_partial_sync():
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"PERCH_DATA_DIR": td, "PERCH_SECRET_DIR": td}):
        def folder(uid, fid):
            return dict(media_id=fid, owner_uid=uid, owner_name="样例", title="默认收藏夹", media_count=35, is_public=True)
        a, b = folder(1,"10001"), folder(2,"20001")
        with patch.object(bili_api, "fetch_user_fav_folders", side_effect=[[a], [b], [], [a]]):
            assert len(scanner.lookup_fav_folders_for_uid(1)) == 1
            conn = db.get_conn()
            conn.execute("UPDATE fav_folders SET enabled=1")
            conn.commit()
            assert [x["media_id"] for x in scanner.lookup_fav_folders_for_uid(2)] == ["20001"]
            boot = server._get_bootstrap_payload()
            assert [x["owner_uid"] for x in boot["fav_folders"]] == [2]
            assert [x["owner_uid"] for x in boot["synced_folders"]] == [1]
            scanner.lookup_fav_folders_for_uid(2)
            assert server._get_bootstrap_payload()["fav_folders"] == []
            scanner.lookup_fav_folders_for_uid(1)
        with patch.object(bili_api, "fetch_fav_folder_meta", return_value=folder(1,"10002")):
            scanner.add_fav_folder_by_media_id("10002")
            assert [x["media_id"] for x in server._get_bootstrap_payload()["fav_folders"]] == ["10002"]
        db.update_settings({"fav_auto_pause_removed": True})
        ids = ["BV%010d" % i for i in range(36)]
        conn.executemany("INSERT INTO targets(target_key,source_type,source_fav_id) VALUES (?,'fav','10001')", [(k,) for k in ids])
        conn.commit()
        def page(items, count, more):
            return {"code":0, "data":{"medias":[{"bvid":x} for x in items],"info":{"media_count":count},"has_more":more}}
        with patch.object(network,"bili_get_json",side_effect=[
            page(ids[:20],35,True),page(ids[20:35],35,False),
            page(ids[:1],2,False),page(ids[:2],2,False)
        ]):
            first = scanner.sync_enabled_fav_folders()
            assert first["ok"] and not first["paused_keys"], first
            assert conn.execute("SELECT media_count FROM fav_folders WHERE enabled=1").fetchone()[0] == 35
            second = scanner.sync_enabled_fav_folders()
            assert second["ok"] and not second["paused_keys"]
            third = scanner.sync_enabled_fav_folders()
            assert third["ok"] and set(third["paused_keys"]) == set(ids[2:]), third
        conn.close()
    print("[PASS] test_fav_scope_and_partial_sync")


def test_pm_only_opt_in():
    from unittest.mock import patch
    with tempfile.TemporaryDirectory() as td, patch.dict(os.environ, {"PERCH_DATA_DIR": td, "PERCH_SECRET_DIR": td}):
        db.init_db()
        db.upsert_pm_rule({"id":"pm_demo", "mode":"rule","name":"约稿"})
        db.upsert_notify_channel("remote","generic_webhook","模拟",True,{})
        conn = db.get_conn()
        def push(n):
            db.insert_pm_message_if_new(conn, dict(rule_id="pm_demo",fingerprint=str(n),talker_id=1,
                                        sender_uid=1,content="约稿示例"+str(n),source_ts=1000+n))
            conn.commit()
        sent = []
        def dispatch(ch, digest):
            sent.append((ch["kind"],digest["text"]))
            return {"ok": True}
        with patch.object(notifiers,"dispatch_channel",side_effect=dispatch):
            push(1)
            assert notifiers.flush_pending_notifications()["sent"] == 1
            assert [c for c,t in sent] == ["desktop_toast"]
            push(2)
            db.update_settings({"pm_external_notifications":True})
            push(3)
            assert notifiers.flush_pending_notifications()["sent"] == 2
            external = [t for c,t in sent if c != "desktop_toast"]
            assert len(external)==1 and "约稿示例3" in external[0] and "约稿示例2" not in external[0]
            assert notifiers.flush_pending_notifications()["sent"] == 0
            db.update_settings({"pm_external_notifications":False})
            push(4)
            assert notifiers.flush_pending_pm_notifications()["sent"] == 1
            assert sent[-1][0] == "desktop_toast" and len(sent) == 4
            assert not conn.execute("SELECT 1 FROM notify_logs WHERE summary LIKE '%约稿示例%'").fetchone()
        conn.close()
    print("[PASS] test_pm_only_opt_in")


def test_live_zero_login_e2e() -> None:
    """Live zero-login test against real Bilibili APIs using isolated temp data & secret dirs."""
    with tempfile.TemporaryDirectory(prefix="perch_live_") as td:
        os.environ["PERCH_DATA_DIR"] = str(Path(td) / "data")
        os.environ["PERCH_SECRET_DIR"] = str(Path(td) / "secrets")
        network.configure_network("direct_cn" if sys.platform == "win32" else "system")

        # Confirm zero login
        st = auth.check_auth_status()
        assert st["mode"] == "zero_login" and st["logged_in"] is False

        # 1. Add & scan a real public video with zero login
        res = scanner.add_target("BV1B3UxzrEuE", watch_note="零登录测试", scan_now=True)
        assert res["ok"] is True and res["scan"]["ok"] is True, res
        detail = res["target"]
        assert detail["baseline_done"] is True
        assert len(detail["signals"]) >= 1, "Expected pinned/reply/dynamic baseline signals in zero-login mode"
        print(
            f"[PASS] live_zero_login_video: signals={len(detail['signals'])}, "
            f"pinned={len(detail['pinned'])}, pages={len(detail['pages'])}"
        )

        # 2. Nickname search (zero login)
        users = bili_api.search_users_by_nickname("影视飓风", limit=3)
        assert any(u["uid"] == 946974 for u in users), users
        print(f"[PASS] live_zero_login_user_search: found {len(users)} candidates")

        # 3. Public fav folder list & items (zero login)
        folders = scanner.lookup_fav_folders_for_uid(2267573, owner_name="测试用户")
        assert len(folders) >= 1 and any(f["is_public"] for f in folders), folders
        items = bili_api.fetch_fav_folder_videos(folders[0]["media_id"], max_items=3, prefer_auth=False)
        assert len(items) >= 1, items
        print(f"[PASS] live_zero_login_public_fav: folders={len(folders)}, sample_items={len(items)}")

        # 4. Official QR challenge generation & poll (zero login)
        qr = auth.start_qr_login()
        assert qr["ok"] is True and qr["qr_image"].startswith("data:image/svg+xml;base64,")
        polled = auth.poll_qr_login(qr["qrcode_key"])
        assert polled["ok"] is True and polled["status"] == "waiting", polled
        print("[PASS] live_official_qr_generate_and_poll")

        # 5. Live WeChat official iLink QR challenge generation & poll
        wx_qr = weixin_ilink.start_qr_login()
        assert wx_qr["ok"] is True and wx_qr["qr_image"].startswith("data:image/svg+xml;base64,")
        wx_poll = weixin_ilink.poll_qr_login(wx_qr["qrcode"])
        assert wx_poll["ok"] is True and wx_poll["status"] == "waiting", wx_poll
        print("[PASS] live_weixin_ilink_qr_generate_and_poll")


if __name__ == "__main__":
    test_clues_and_obfuscation()
    test_qr_poll_falsy_zero_and_errors()
    test_qq_bot_protocols_and_humanized_errors()
    test_qr_svg_and_dpapi()
    test_annealing_schedule()
    test_idempotent_multi_channel_notifiers_and_rss()
    test_pm_rule_matching_and_filters()
    test_pm_poll_baseline_muted_and_desktop_toast()
    test_weixin_ilink_dpapi_and_send()
    test_legacy_migration()
    test_fav_scope_and_partial_sync()
    test_pm_only_opt_in()
    if "--live" in sys.argv:
        test_live_zero_login_e2e()
    print("\nALL_TESTS_PASSED")
