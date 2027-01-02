package io.github.curelove.perch;

import android.content.ContentValues;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.BufferedInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetAddress;
import java.net.ServerSocket;
import java.net.Socket;
import java.net.URLDecoder;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Locale;
import java.util.Map;
import java.util.UUID;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;

/** Pure-Java local loopback HTTP server implementing the exact Perch REST contract for WebView UI reuse. */
public final class LocalHttpServer {
    private final Context ctx;
    private final PerchDb db;
    private final BiliClient bili;
    private final ScannerEngine scanner;
    private final AndroidNotifier notifier;
    final AppUpdates updates;
    private ServerSocket serverSocket;
    private int port = 0;
    private volatile boolean running = false;
    private final ExecutorService pool = Executors.newCachedThreadPool();

    public LocalHttpServer(Context ctx, PerchDb db, BiliClient bili, ScannerEngine scanner, AndroidNotifier notifier) {
        this.ctx = ctx.getApplicationContext();
        this.updates = new AppUpdates(this.ctx);
        this.db = db;
        this.bili = bili;
        this.scanner = scanner;
        this.notifier = notifier;
    }

    public synchronized int start() throws IOException {
        if (running && port > 0) return port;
        serverSocket = new ServerSocket(0, 32, InetAddress.getByName("127.0.0.1"));
        port = serverSocket.getLocalPort();
        running = true;
        Thread t = new Thread(() -> {
            while (running) {
                try {
                    Socket s = serverSocket.accept();
                    pool.execute(() -> handleClient(s));
                } catch (IOException ignored) {
                    if (!running) break;
                }
            }
        }, "perch-android-http");
        t.setDaemon(true);
        t.start();
        return port;
    }

    public int getPort() { return port; }

    private void handleClient(Socket sock) {
        try (Socket s = sock) {
            s.setSoTimeout(15000);
            BufferedInputStream in = new BufferedInputStream(s.getInputStream());
            OutputStream out = s.getOutputStream();

            String reqLine = readLine(in);
            if (reqLine == null || reqLine.isEmpty()) return;
            String[] parts = reqLine.split(" ");
            if (parts.length < 2) return;
            String method = parts[0].toUpperCase(Locale.ROOT);
            String rawTarget = parts[1];

            int contentLen = 0;
            String host = "", origin = "", type = "";
            String line;
            while ((line = readLine(in)) != null && !line.isEmpty()) {
                int idx = line.indexOf(':');
                if (idx > 0) {
                    String key = line.substring(0,idx).trim().toLowerCase(Locale.US);
                    String val = line.substring(idx+1).trim();
                    if (key.equals("host")) host = val;
                    if (key.equals("origin")) origin = val;
                    if (key.equals("content-type")) type = val;
                }
                if (idx > 0 && line.substring(0, idx).trim().equalsIgnoreCase("Content-Length")) {
                    try { contentLen = Integer.parseInt(line.substring(idx + 1).trim()); } catch (Exception ignored) {}
                }
            }
            if (!host.equals("127.0.0.1:"+port) || (!origin.isEmpty() && !origin.equals("http://"+host))
                    || (method.equals("POST") && (!origin.equals("http://"+host)
                        || !type.split(";",2)[0].trim().equalsIgnoreCase("application/json")))) {
                sendError(out,403,"请从 Perch 内操作");
                return;
            }
            byte[] bodyBytes = new byte[0];
            if (contentLen > 0 && contentLen < 2_000_000) {
                bodyBytes = new byte[contentLen];
                int read = 0;
                while (read < contentLen) {
                    int n = in.read(bodyBytes, read, contentLen - read);
                    if (n < 0) break;
                    read += n;
                }
            }

            String path = rawTarget;
            Map<String, String> qs = new HashMap<>();
            int qIdx = rawTarget.indexOf('?');
            if (qIdx >= 0) {
                path = rawTarget.substring(0, qIdx);
                for (String kv : rawTarget.substring(qIdx + 1).split("&")) {
                    int eq = kv.indexOf('=');
                    if (eq > 0) qs.put(urlDecode(kv.substring(0, eq)), urlDecode(kv.substring(eq + 1)));
                }
            }

            try {
                JSONObject body = bodyBytes.length > 0 ? new JSONObject(new String(bodyBytes, StandardCharsets.UTF_8)) : new JSONObject();
                route(method, path, qs, body, out);
            } catch (Exception ex) {
                sendError(out, 400, ex.getMessage() == null ? "请求失败，请重试" : ex.getMessage());
            }
        } catch (Exception e) {
            try {
                JSONObject err = new JSONObject();
                err.put("ok", false);
                err.put("error", e.getMessage() != null ? e.getMessage() : e.toString());
                sendJson(sock.getOutputStream(), 500, err);
            } catch (Exception ignored) {}
        }
    }

    private void route(String method, String path, Map<String, String> qs, JSONObject body, OutputStream out) throws Exception {
        if ("GET".equals(method) && !path.startsWith("/api/")) {
            serveAsset(path, out);
            return;
        }
        if ("POST".equals(method) && "/api/app-update".equals(path)) {
            sendJson(out,200,updates.handle(body));
            return;
        }
        if ("GET".equals(method) && "/api/health".equals(path)) {
            JSONObject r = new JSONObject();
            r.put("ok", true); r.put("app", "Perch"); r.put("platform", "android"); r.put("version", "2.2.0-beta.1");
            sendJson(out, 200, r);
            return;
        }
        if ("GET".equals(method) && "/api/bootstrap".equals(path)) {
            sendJson(out, 200, buildBootstrap());
            return;
        }
        if ("GET".equals(method) && "/api/auth".equals(path)) {
            JSONObject r = new JSONObject();
            r.put("ok", true); r.put("auth", bili.checkAuthStatus());
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && "/api/auth/qr/start".equals(path)) {
            sendJson(out, 200, bili.startQrLogin());
            return;
        }
        if ("GET".equals(method) && "/api/auth/qr/poll".equals(path)) {
            sendJson(out, 200, bili.pollQrLogin(qs.getOrDefault("key", "")));
            return;
        }
        if ("POST".equals(method) && "/api/auth/logout".equals(path)) {
            bili.clearSession();
            JSONObject r = new JSONObject();
            r.put("ok", true); r.put("auth", bili.checkAuthStatus());
            sendJson(out, 200, r);
            return;
        }
        if ("GET".equals(method) && ("/api/image".equals(path) || "/api/cover".equals(path))) {
            String rawUrl = BiliClient.normalizePic(qs.getOrDefault("url", ""));
            BiliClient.HttpResult hr = bili.httpGet(rawUrl, "", "https://www.bilibili.com/", 10000);
            sendBytes(out, 200, hr.contentType, hr.body);
            return;
        }
        if ("POST".equals(method) && "/api/targets".equals(path)) {
            String inp = body.optString("input", body.optString("url", body.optString("bvid", "")));
            sendJson(out, 200, scanner.addTarget(inp, body.optString("watch_note", "")));
            return;
        }
        if ("POST".equals(method) && "/api/scan-all".equals(path)) {
            JSONObject p = scanner.pollAllWatching();
            JSONObject r = new JSONObject();
            r.put("ok", true); r.put("poll", p); r.put("bootstrap", buildBootstrap());
            sendJson(out, 200, r);
            return;
        }
        if (path.startsWith("/api/targets/")) {
            String sub = urlDecode(path.substring("/api/targets/".length()));
            if ("POST".equals(method) && sub.endsWith("/scan")) {
                String k = sub.substring(0, sub.length() - 5);
                JSONObject s = scanner.scanTarget(k);
                JSONObject r = new JSONObject();
                r.put("ok", s.optBoolean("ok", true)); r.put("scan", s); r.put("target", db.getTargetDetail(k));
                sendJson(out, 200, r);
                return;
            }
            if ("POST".equals(method) && sub.endsWith("/read-all")) {
                String k = sub.substring(0, sub.length() - 9);
                ContentValues cv = new ContentValues(); cv.put("is_read", 1);
                db.getWritableDatabase().update("signals", cv, "target_key = ?", new String[]{k});
                JSONObject r = new JSONObject();
                r.put("ok", true); r.put("target", db.getTargetDetail(k));
                sendJson(out, 200, r);
                return;
            }
            if ("GET".equals(method)) {
                JSONObject d = db.getTargetDetail(sub);
                if (d == null) { sendError(out, 404, "未找到条目"); return; }
                JSONObject r = new JSONObject(); r.put("ok", true); r.put("target", d);
                sendJson(out, 200, r);
                return;
            }
            if ("PATCH".equals(method)) {
                ContentValues cv = new ContentValues();
                if (body.has("watch_note")) cv.put("watch_note", body.optString("watch_note"));
                if (body.has("status")) cv.put("status", body.optString("status"));
                if (body.has("up_only")) cv.put("up_only", body.optBoolean("up_only") ? 1 : 0);
                if (body.has("deep_scan")) cv.put("deep_scan", body.optBoolean("deep_scan") ? 1 : 0);
                if (body.has("monitor_up_dynamics")) cv.put("monitor_up_dynamics", body.optBoolean("monitor_up_dynamics") ? 1 : 0);
                if (body.has("preset_id")) cv.put("preset_id", body.optString("preset_id"));
                if (body.has("custom_keywords")) cv.put("custom_keywords", body.optString("custom_keywords"));
                cv.put("updated_at", PerchDb.nowTs());
                db.getWritableDatabase().update("targets", cv, "target_key = ?", new String[]{sub});
                JSONObject r = new JSONObject(); r.put("ok", true); r.put("target", db.getTargetDetail(sub));
                sendJson(out, 200, r);
                return;
            }
            if ("DELETE".equals(method)) {
                db.getWritableDatabase().delete("targets", "target_key = ?", new String[]{sub});
                JSONObject r = new JSONObject(); r.put("ok", true); r.put("target_key", sub);
                sendJson(out, 200, r);
                return;
            }
        }
        if ("POST".equals(method) && path.startsWith("/api/signals/") && path.endsWith("/read")) {
            String sid = path.substring("/api/signals/".length(), path.length() - 5);
            ContentValues cv = new ContentValues(); cv.put("is_read", body.optBoolean("is_read", true) ? 1 : 0);
            db.getWritableDatabase().update("signals", cv, "id = ?", new String[]{sid});
            JSONObject r = new JSONObject(); r.put("ok", true);
            sendJson(out, 200, r);
            return;
        }
        if ("GET".equals(method) && "/api/users/search".equals(path)) {
            String q = qs.getOrDefault("q", "").trim();
            JSONObject r = new JSONObject();
            r.put("ok", true);
            java.util.regex.Matcher link = java.util.regex.Pattern.compile("[?&]fid=(\\d{1,18})(?:&|$|#)").matcher(q);
            java.util.regex.Matcher space = java.util.regex.Pattern.compile("space\\.bilibili\\.com/(\\d{1,18})").matcher(q);
            if (link.find()) {
                r.put("media_id",link.group(1)).put("fav_folders",scanner.lookupOneFolder(link.group(1)));
            } else if (space.find()) { r.put("uid",Long.parseLong(space.group(1))); r.put("users",new JSONArray()); }
            else if (q.matches("\\d{1,18}")) { r.put("uid", Long.parseLong(q)); r.put("users", new JSONArray()); }
            else { r.put("uid", 0); r.put("users", bili.searchUsers(q)); }
            sendJson(out, 200, r);
            return;
        }
        if ("GET".equals(method) && "/api/fav-folders".equals(path)) {
            String uidStr = qs.getOrDefault("uid", "");
            JSONObject r = new JSONObject();
            r.put("ok", true);
            if ("1".equals(qs.get("refresh"))) {
                JSONObject settings = db.getSettings();
                String fid = settings.optString("fav_lookup_fid","");
                r.put("fav_folders",fid.isEmpty() ? scanner.lookupFavFolders(settings.getLong("fav_lookup_uid"),
                        settings.optString("fav_lookup_name")) : scanner.lookupOneFolder(fid));
            } else if (!uidStr.isEmpty() && uidStr.matches("\\d+")) {
                r.put("fav_folders", scanner.lookupFavFolders(Long.parseLong(uidStr), qs.getOrDefault("uname", "")));
            } else {
                r.put("fav_folders", scanner.folders(false));
            }
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && path.startsWith("/api/fav-folders/") && path.endsWith("/toggle")) {
            String fid = urlDecode(path.substring("/api/fav-folders/".length(), path.length() - 7));
            ContentValues cv = new ContentValues(); cv.put("enabled", body.optBoolean("enabled") ? 1 : 0);
            db.getWritableDatabase().update("fav_folders", cv, "media_id = ?", new String[]{fid});
            JSONObject sync = body.optBoolean("enabled") ? scanner.syncEnabledFavFolders() : null;
            JSONObject r = new JSONObject(); r.put("ok", true); r.put("sync", sync);
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && "/api/fav-folders/sync".equals(path)) {
            JSONObject sync = scanner.syncEnabledFavFolders();
            JSONObject r = new JSONObject(); r.put("ok", true); r.put("sync", sync); r.put("bootstrap", buildBootstrap());
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && "/api/settings".equals(path)) {
            JSONObject r = new JSONObject();
            r.put("ok", true); r.put("settings", db.updateSettings(body));
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && path.startsWith("/api/notifiers/") && path.endsWith("/test")) {
            notifier.notifyTest();
            JSONObject r = new JSONObject(); r.put("ok", true); r.put("detail", "已发出安卓系统通知栏提醒");
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && "/api/notifiers".equals(path)) {
            String id = body.optString("id", "ch_" + PerchDb.nowTs());
            ContentValues cv = new ContentValues();
            cv.put("id", id);
            cv.put("kind", body.optString("kind", "desktop_toast"));
            cv.put("name", body.optString("name", "提醒通道"));
            cv.put("enabled", body.optBoolean("enabled", true) ? 1 : 0);
            cv.put("config_json", body.optJSONObject("config") != null ? body.optJSONObject("config").toString() : "{}");
            db.getWritableDatabase().insertWithOnConflict("notify_channels", null, cv, android.database.sqlite.SQLiteDatabase.CONFLICT_REPLACE);
            JSONObject r = new JSONObject(); r.put("ok", true); r.put("channels", db.listNotifyChannels());
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && "/api/open-external".equals(path)) {
            String url = body.optString("url", "");
            if (url.startsWith("http://") || url.startsWith("https://")) {
                Intent i = new Intent(Intent.ACTION_VIEW, Uri.parse(url));
                i.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
                ctx.startActivity(i);
            }
            JSONObject r = new JSONObject(); r.put("ok", true);
            sendJson(out, 200, r);
            return;
        }
        if ("GET".equals(method) && "/api/pm/rules".equals(path)) {
            JSONObject r = new JSONObject(); r.put("ok", true); r.put("rules", db.listPmRulesWithCounts()); r.put("presets", buildPmPresets());
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && "/api/pm/rules".equals(path)) {
            String rid = body.optString("id", "");
            if (rid.isEmpty()) rid = "pm_rule_" + UUID.randomUUID().toString().substring(0, 8);
            ContentValues cv = new ContentValues();
            cv.put("id", rid);
            cv.put("mode", "person".equals(body.optString("mode")) ? "person" : "rule");
            cv.put("name", body.optString("name", "私信规则"));
            cv.put("enabled", body.optBoolean("enabled", true) ? 1 : 0);
            cv.put("muted", body.optBoolean("muted", false) ? 1 : 0);
            cv.put("target_uids_json", body.optJSONArray("target_uids") != null ? body.optJSONArray("target_uids").toString() : "[]");
            cv.put("target_meta_json", body.optJSONObject("target_meta") != null ? body.optJSONObject("target_meta").toString() : "{}");
            cv.put("relation_scope", body.optString("relation_scope", "all"));
            cv.put("min_followers", body.optInt("min_followers", 0));
            cv.put("max_followers", body.optInt("max_followers", 0));
            cv.put("min_level", body.optInt("min_level", 0));
            cv.put("max_level", body.optInt("max_level", 6));
            cv.put("official_only", body.optBoolean("official_only", false) ? 1 : 0);
            cv.put("keywords", body.optString("keywords", ""));
            cv.put("exclude_keywords", body.optString("exclude_keywords", ""));
            cv.put("require_links", body.optBoolean("require_links", false) ? 1 : 0);
            cv.put("only_after_my_msg", body.optBoolean("only_after_my_msg", false) ? 1 : 0);
            cv.put("time_window_start", body.optString("time_window_start", ""));
            cv.put("time_window_end", body.optString("time_window_end", ""));
            cv.put("created_at", PerchDb.nowTs());
            cv.put("updated_at", PerchDb.nowTs());
            db.getWritableDatabase().insertWithOnConflict("pm_rules", null, cv, android.database.sqlite.SQLiteDatabase.CONFLICT_REPLACE);
            if (bili.getLoggedInUid() > 0) {
                try { scanner.pollPmRules(rid); } catch (Exception ignored) {}
            }
            JSONObject r = new JSONObject(); r.put("ok", true); r.put("rule", db.getPmRuleDetail(rid)); r.put("rules", db.listPmRulesWithCounts());
            sendJson(out, 200, r);
            return;
        }
        if ("POST".equals(method) && "/api/pm/scan".equals(path)) {
            JSONObject sc = scanner.pollPmRules(body.optString("rule_id", ""));
            JSONObject r = new JSONObject(); r.put("ok", true); r.put("scan", sc); r.put("rules", db.listPmRulesWithCounts());
            sendJson(out, 200, r);
            return;
        }
        if (path.startsWith("/api/pm/rules/")) {
            String rid = urlDecode(path.substring("/api/pm/rules/".length()));
            if ("GET".equals(method)) {
                JSONObject d = db.getPmRuleDetail(rid);
                if (d == null) { sendError(out, 404, "未找到私信规则"); return; }
                JSONObject r = new JSONObject(); r.put("ok", true); r.put("rule", d);
                sendJson(out, 200, r);
                return;
            }
            if ("DELETE".equals(method)) {
                db.getWritableDatabase().delete("pm_rules", "id = ?", new String[]{rid});
                JSONObject r = new JSONObject(); r.put("ok", true); r.put("rules", db.listPmRulesWithCounts());
                sendJson(out, 200, r);
                return;
            }
        }
        sendError(out, 404, "未知接口：" + path);
    }

    private JSONObject buildBootstrap() throws Exception {
        JSONObject b = new JSONObject();
        JSONArray targets = db.listTargetsWithCounts();
        JSONArray pmRules = db.listPmRulesWithCounts();
        int unread = 0, pmUnread = 0;
        for (int i = 0; i < targets.length(); i++) unread += targets.getJSONObject(i).optInt("unread_count", 0);
        for (int i = 0; i < pmRules.length(); i++) pmUnread += pmRules.getJSONObject(i).optInt("unread_count", 0);

        b.put("ok", true);
        b.put("app", "Perch");
        b.put("service", "perch-android-v2");
        b.put("version", "2.2.0-beta.1 (Android)");
        b.put("targets", targets);
        b.put("unread_total", unread);
        b.put("pm_rules", pmRules);
        b.put("pm_presets", buildPmPresets());
        b.put("pm_unread_total", pmUnread);
        b.put("settings", db.getSettings());
        b.put("presets", new JSONArray(CluesExtractor.PRESETS.values()));
        b.put("fav_folders", scanner.folders(false));
        b.put("synced_folders", scanner.folders(true));
        b.put("notify_channels", db.listNotifyChannels());
        JSONArray cat = new JSONArray();
        JSONObject c0 = new JSONObject();
        c0.put("kind", "desktop_toast"); c0.put("name", "手机通知栏提醒"); c0.put("group", "desktop");
        c0.put("desc", "系统原生通知栏推送，点击直达对应内容");
        cat.put(c0);
        b.put("channel_catalog", cat);
        b.put("smtp_presets", new JSONObject());
        b.put("notify_logs", db.listNotifyLogs());
        b.put("auth", bili.checkAuthStatus());
        b.put("network", new JSONObject().put("mode", "system").put("direct_cn_supported", false));
        b.put("data_dir", ctx.getFilesDir().getAbsolutePath());
        return b;
    }

    private static JSONArray buildPmPresets() {
        JSONArray arr = new JSONArray();
        try {
            arr.put(new JSONObject().put("id", "business").put("name", "商单与商务合作").put("desc", "筛出商单、推广、报价等商业私信").put("keywords", "商单, 合作, 推广, 报价, 商务"));
            arr.put(new JSONObject().put("id", "commission").put("name", "约稿与委托接单").put("desc", "筛出约稿、定制、排期、定金等私信").put("keywords", "约稿, 委托, 接单, 定金, 排期"));
            arr.put(new JSONObject().put("id", "resource").put("name", "发来链接或文件线索").put("desc", "自动捞出私信里的网盘、开源仓库与提取码").put("require_links", true).put("keywords", "网盘, 链接, 提取码, 源码"));
            arr.put(new JSONObject().put("id", "my_replies").put("name", "我问过的人回复了").put("desc", "你先发过私信的人发来新回复时立刻提醒").put("only_after_my_msg", true));
        } catch (Exception ignored) {}
        return arr;
    }

    private void serveAsset(String path, OutputStream out) throws IOException {
        String rel = "/".equals(path) ? "index.html" : path.replaceAll("^/+", "");
        if (rel.contains("..")) { sendError(out, 403, "Forbidden"); return; }
        String assetPath = "ui/" + rel;
        try (InputStream is = ctx.getAssets().open(assetPath)) {
            ByteArrayOutputStream bos = new ByteArrayOutputStream();
            byte[] buf = new byte[8192];
            int n;
            while ((n = is.read(buf)) > 0) bos.write(buf, 0, n);
            String ct = rel.endsWith(".html") ? "text/html; charset=utf-8"
                    : rel.endsWith(".css") ? "text/css; charset=utf-8"
                    : rel.endsWith(".js") ? "application/javascript; charset=utf-8"
                    : rel.endsWith(".svg") ? "image/svg+xml" : "application/octet-stream";
            sendBytes(out, 200, ct, bos.toByteArray());
        } catch (IOException e) {
            sendError(out, 404, "Not found");
        }
    }

    private static void sendJson(OutputStream out, int code, JSONObject o) throws IOException {
        sendBytes(out, code, "application/json; charset=utf-8", o.toString().getBytes(StandardCharsets.UTF_8));
    }

    private static void sendError(OutputStream out, int code, String msg) throws IOException {
        JSONObject o = new JSONObject();
        try { o.put("ok", false); o.put("error", msg); } catch (Exception ignored) {}
        sendJson(out, code, o);
    }

    private static void sendBytes(OutputStream out, int code, String ct, byte[] data) throws IOException {
        String hdr = "HTTP/1.1 " + code + " OK\r\n" +
                "Content-Type: " + ct + "\r\n" +
                "Cache-Control: no-store\r\n" +
                "Content-Length: " + data.length + "\r\n" +
                "Connection: close\r\n\r\n";
        out.write(hdr.getBytes(StandardCharsets.US_ASCII));
        out.write(data);
        out.flush();
    }

    private static String readLine(InputStream in) throws IOException {
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        int prev = -1, ch;
        while ((ch = in.read()) != -1) {
            if (ch == '\n') {
                byte[] b = bos.toByteArray();
                int len = (prev == '\r' && b.length > 0) ? b.length - 1 : b.length;
                return new String(b, 0, len, StandardCharsets.UTF_8);
            }
            bos.write(ch);
            prev = ch;
        }
        return bos.size() == 0 ? null : new String(bos.toByteArray(), StandardCharsets.UTF_8);
    }

    private static String urlDecode(String s) {
        try { return URLDecoder.decode(s, "UTF-8"); } catch (Exception e) { return s; }
    }
}
