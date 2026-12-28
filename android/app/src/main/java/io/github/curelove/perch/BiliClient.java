package io.github.curelove.perch;

import android.content.Context;
import android.content.SharedPreferences;
import org.json.JSONArray;
import org.json.JSONObject;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.net.URLEncoder;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Strictly read-only HTTP GET Bilibili client for Android (Tier 0 zero-login + Tier 1 optional QR). */
public final class BiliClient {
    private static final String UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/134.0.0.0 Safari/537.36";
    private static final int[] WBI_TAB = {
            46, 47, 18, 2, 53, 8, 23, 32, 15, 50, 10, 31, 58, 3, 45, 35,
            27, 43, 5, 49, 33, 9, 42, 19, 29, 28, 14, 39, 12, 38, 41, 13,
            37, 48, 7, 16, 24, 55, 40, 61, 26, 17, 0, 1, 60, 51, 30, 4,
            22, 25, 54, 21, 56, 59, 6, 63, 57, 62, 11, 36, 20, 34, 44, 52
    };

    private final SharedPreferences prefs;
    private volatile String guestBuvid3 = "";
    private volatile String guestBuvid4 = "";
    private volatile long guestFetchedAt = 0;
    private volatile String wbiMixin = "";
    private volatile long wbiFetchedAt = 0;

    public BiliClient(Context ctx) {
        this.prefs = ctx.getSharedPreferences("perch_auth_v2", Context.MODE_PRIVATE);
    }

    public static String normalizePic(String u) {
        if (u == null) return "";
        String s = u.trim();
        if (s.startsWith("//")) return "https:" + s;
        if (s.startsWith("http://")) return "https://" + s.substring(7);
        return s;
    }

    public String getLoggedInCookie() {
        String s = prefs.getString("sessdata", "");
        if (s == null || s.isEmpty()) return "";
        StringBuilder sb = new StringBuilder();
        sb.append("SESSDATA=").append(s);
        String jct = prefs.getString("bili_jct", "");
        if (!jct.isEmpty()) sb.append("; bili_jct=").append(jct);
        String uid = prefs.getString("dedeuserid", "");
        if (!uid.isEmpty()) sb.append("; DedeUserID=").append(uid);
        String b3 = prefs.getString("buvid3", "");
        if (!b3.isEmpty()) sb.append("; buvid3=").append(b3);
        String b4 = prefs.getString("buvid4", "");
        if (!b4.isEmpty()) sb.append("; buvid4=").append(b4);
        return sb.toString();
    }

    public long getLoggedInUid() {
        String u = prefs.getString("dedeuserid", "");
        try { return u.isEmpty() ? 0L : Long.parseLong(u); } catch (Exception e) { return 0L; }
    }

    public void clearSession() {
        prefs.edit().clear().apply();
    }

    public JSONObject checkAuthStatus() {
        JSONObject out = new JSONObject();
        String ck = getLoggedInCookie();
        try {
            out.put("storage", "Android 应用私有隔离存储");
            if (ck.isEmpty()) {
                out.put("mode", "zero_login");
                out.put("logged_in", false);
                out.put("expired", false);
                out.put("uid", 0);
                out.put("uname", "");
                out.put("face", "");
                out.put("error", "");
                return out;
            }
            JSONObject nav = getJson("https://api.bilibili.com/x/web-interface/nav", ck, "https://www.bilibili.com/");
            JSONObject data = nav.optJSONObject("data");
            if (nav.optInt("code", -1) == 0 && data != null && data.optBoolean("isLogin", false)) {
                out.put("mode", "logged_in");
                out.put("logged_in", true);
                out.put("expired", false);
                out.put("uid", data.optLong("mid", getLoggedInUid()));
                out.put("uname", data.optString("uname", ""));
                out.put("face", normalizePic(data.optString("face", "")));
                out.put("error", "");
            } else {
                out.put("mode", "zero_login");
                out.put("logged_in", false);
                out.put("expired", true);
                out.put("uid", getLoggedInUid());
                out.put("uname", "");
                out.put("face", "");
                out.put("error", "登录已过期，已自动切回免登录模式");
            }
        } catch (Exception e) {
            try {
                out.put("mode", ck.isEmpty() ? "zero_login" : "logged_in");
                out.put("logged_in", false);
                out.put("expired", false);
                out.put("error", "暂时连不上 B 站：" + e.getMessage());
            } catch (Exception ignored) {}
        }
        return out;
    }

    public synchronized String getGuestCookieHeader() {
        long now = PerchDb.nowTs();
        if (!guestBuvid3.isEmpty() && now - guestFetchedAt < 21600) {
            return "buvid3=" + guestBuvid3 + (guestBuvid4.isEmpty() ? "" : "; buvid4=" + guestBuvid4);
        }
        try {
            JSONObject r = getJson("https://api.bilibili.com/x/frontend/finger/spi", "", "https://www.bilibili.com/");
            JSONObject d = r.optJSONObject("data");
            if (d != null && !d.optString("b_3", "").isEmpty()) {
                guestBuvid3 = d.optString("b_3", "");
                guestBuvid4 = d.optString("b_4", "");
                guestFetchedAt = now;
            }
        } catch (Exception ignored) {}
        return guestBuvid3.isEmpty() ? "" : ("buvid3=" + guestBuvid3 + (guestBuvid4.isEmpty() ? "" : "; buvid4=" + guestBuvid4));
    }

    public String getGuestOrUserCookie() {
        String u = getLoggedInCookie();
        return u.isEmpty() ? getGuestCookieHeader() : u;
    }

    private synchronized String getWbiMixinKey(String cookie, boolean force) {
        long now = PerchDb.nowTs();
        if (!force && !wbiMixin.isEmpty() && now - wbiFetchedAt < 1800) return wbiMixin;
        try {
            JSONObject nav = getJson("https://api.bilibili.com/x/web-interface/nav", cookie, "https://www.bilibili.com/");
            JSONObject wbi = nav.optJSONObject("data") != null ? nav.optJSONObject("data").optJSONObject("wbi_img") : null;
            if (wbi != null) {
                String img = wbi.optString("img_url", "");
                String sub = wbi.optString("sub_url", "");
                String k1 = img.contains("/") ? img.substring(img.lastIndexOf('/') + 1).split("\\.")[0] : "";
                String k2 = sub.contains("/") ? sub.substring(sub.lastIndexOf('/') + 1).split("\\.")[0] : "";
                String raw = k1 + k2;
                if (raw.length() >= 32) {
                    StringBuilder sb = new StringBuilder(32);
                    for (int i = 0; i < 32; i++) sb.append(raw.charAt(WBI_TAB[i]));
                    wbiMixin = sb.toString();
                    wbiFetchedAt = now;
                }
            }
        } catch (Exception ignored) {}
        return wbiMixin;
    }

    public JSONObject getWbiJson(String baseUrl, Map<String, String> params, String cookie, String referer) throws Exception {
        String url = buildWbiUrl(baseUrl, params, cookie, false);
        JSONObject resp = getJson(url, cookie, referer);
        if (resp.optInt("code", 0) == -352) {
            url = buildWbiUrl(baseUrl, params, cookie, true);
            resp = getJson(url, cookie, referer);
        }
        return resp;
    }

    private String buildWbiUrl(String baseUrl, Map<String, String> params, String cookie, boolean force) throws Exception {
        String mixin = getWbiMixinKey(cookie, force);
        TreeMap<String, String> sorted = new TreeMap<>(params);
        sorted.put("wts", String.valueOf(PerchDb.nowTs()));
        StringBuilder qs = new StringBuilder();
        for (Map.Entry<String, String> e : sorted.entrySet()) {
            if (qs.length() > 0) qs.append('&');
            String cleanVal = e.getValue().replaceAll("[!'()*]", "");
            qs.append(URLEncoder.encode(e.getKey(), "UTF-8")).append('=').append(URLEncoder.encode(cleanVal, "UTF-8").replace("+", "%20"));
        }
        if (!mixin.isEmpty()) {
            String wrid = md5Hex(qs.toString() + mixin);
            qs.append("&w_rid=").append(wrid);
        }
        return baseUrl + "?" + qs;
    }

    private static String md5Hex(String s) throws Exception {
        MessageDigest md = MessageDigest.getInstance("MD5");
        byte[] dig = md.digest(s.getBytes(StandardCharsets.UTF_8));
        StringBuilder sb = new StringBuilder(32);
        for (byte b : dig) sb.append(String.format(Locale.US, "%02x", b & 0xff));
        return sb.toString();
    }

    public static final class HttpResult {
        public final int status;
        public final byte[] body;
        public final String contentType;
        public final List<String> setCookies;
        public final String finalUrl;
        public HttpResult(int status, byte[] body, String ct, List<String> sc, String finalUrl) {
            this.status = status; this.body = body; this.contentType = ct; this.setCookies = sc; this.finalUrl = finalUrl;
        }
    }

    public HttpResult httpGet(String urlStr, String cookie, String referer, int timeoutMs) throws Exception {
        URL u = new URL(urlStr);
        String host = u.getHost().toLowerCase(Locale.ROOT);
        boolean allowed = host.endsWith(".bilibili.com") || host.equals("bilibili.com")
                || host.endsWith(".hdslb.com") || host.equals("b23.tv") || host.equals("bili2233.cn");
        if (!allowed) throw new IllegalArgumentException("仅允许访问 B 站官方域名: " + host);

        HttpURLConnection conn = (HttpURLConnection) u.openConnection();
        conn.setRequestMethod("GET");
        conn.setInstanceFollowRedirects(true);
        conn.setConnectTimeout(timeoutMs);
        conn.setReadTimeout(timeoutMs);
        conn.setRequestProperty("User-Agent", UA);
        conn.setRequestProperty("Referer", referer != null ? referer : "https://www.bilibili.com/");
        conn.setRequestProperty("Accept", "application/json, text/plain, */*");
        if (cookie != null && !cookie.isEmpty()) conn.setRequestProperty("Cookie", cookie);

        int code = conn.getResponseCode();
        InputStream is = (code >= 200 && code < 400) ? conn.getInputStream() : conn.getErrorStream();
        ByteArrayOutputStream bos = new ByteArrayOutputStream();
        if (is != null) {
            byte[] buf = new byte[8192];
            int n;
            int total = 0;
            while ((n = is.read(buf)) > 0 && total < 4_000_000) {
                bos.write(buf, 0, n);
                total += n;
            }
            is.close();
        }
        List<String> cookies = new ArrayList<>();
        Map<String, List<String>> hdrs = conn.getHeaderFields();
        if (hdrs != null) {
            for (Map.Entry<String, List<String>> e : hdrs.entrySet()) {
                if (e.getKey() != null && e.getKey().equalsIgnoreCase("Set-Cookie") && e.getValue() != null) {
                    cookies.addAll(e.getValue());
                }
            }
        }
        String ct = conn.getContentType() != null ? conn.getContentType() : "application/octet-stream";
        String finalUrl = conn.getURL().toString();
        conn.disconnect();
        return new HttpResult(code, bos.toByteArray(), ct, cookies, finalUrl);
    }

    public JSONObject getJson(String urlStr, String cookie, String referer) throws Exception {
        HttpResult r = httpGet(urlStr, cookie, referer, 12000);
        if (r.status == 412 || r.status == 429) throw new RuntimeException("B 站触发频率限制 (HTTP " + r.status + ")");
        return new JSONObject(new String(r.body, StandardCharsets.UTF_8));
    }

    // ===== Official QR Login =====
    public JSONObject startQrLogin() throws Exception {
        getGuestCookieHeader();
        JSONObject resp = getJson("https://passport.bilibili.com/x/passport-login/web/qrcode/generate", "", "https://passport.bilibili.com/login");
        if (resp.optInt("code", -1) != 0) throw new RuntimeException("获取二维码失败：" + resp.optString("message"));
        JSONObject d = resp.getJSONObject("data");
        String qrKey = d.getString("qrcode_key");
        String qrUrl = d.getString("url");
        JSONObject out = new JSONObject();
        out.put("ok", true);
        out.put("qrcode_key", qrKey);
        out.put("qr_url", qrUrl);
        out.put("qr_image", QrEncoder.renderDataUri(qrUrl));
        out.put("expires_in", 180);
        return out;
    }

    public JSONObject pollQrLogin(String qrKey) {
        JSONObject out = new JSONObject();
        try {
            String url = "https://passport.bilibili.com/x/passport-login/web/qrcode/poll?qrcode_key=" + URLEncoder.encode(qrKey, "UTF-8");
            HttpResult hr = httpGet(url, getGuestCookieHeader(), "https://passport.bilibili.com/login", 10000);
            JSONObject resp = new JSONObject(new String(hr.body, StandardCharsets.UTF_8));
            if (resp.optInt("code", -1) != 0) {
                out.put("ok", false); out.put("status", "error"); out.put("message", "登录接口异常：" + resp.optString("message"));
                return out;
            }
            JSONObject d = resp.optJSONObject("data");
            if (d == null || !d.has("code") || d.isNull("code")) {
                out.put("ok", false); out.put("status", "error"); out.put("message", "返回缺少状态码（非二维码过期）");
                return out;
            }
            int code = d.getInt("code");
            if (code == 86101) { out.put("ok", true); out.put("status", "waiting"); out.put("message", "请用哔哩哔哩 App 扫一扫"); return out; }
            if (code == 86090) { out.put("ok", true); out.put("status", "scanned"); out.put("message", "已扫码，请在手机上点确认"); return out; }
            if (code == 86038) { out.put("ok", true); out.put("status", "expired"); out.put("message", "二维码已过期，请刷新重试"); return out; }
            if (code != 0) { out.put("ok", false); out.put("status", "error"); out.put("message", "登录异常 (code=" + code + ")：" + d.optString("message")); return out; }

            String sess = "", jct = "", uid = "";
            for (String sc : hr.setCookies) {
                String pair = sc.split(";", 2)[0];
                int eq = pair.indexOf('=');
                if (eq <= 0) continue;
                String k = pair.substring(0, eq).trim().toLowerCase(Locale.ROOT);
                String v = pair.substring(eq + 1).trim();
                if (k.equals("sessdata")) sess = v;
                else if (k.equals("bili_jct")) jct = v;
                else if (k.equals("dedeuserid")) uid = v;
            }
            if ((sess.isEmpty() || jct.isEmpty() || uid.isEmpty()) && !d.optString("url", "").isEmpty()) {
                URL cu = new URL(d.getString("url"));
                String q = cu.getQuery() == null ? "" : cu.getQuery();
                for (String part : q.split("&")) {
                    int eq = part.indexOf('=');
                    if (eq <= 0) continue;
                    String k = part.substring(0, eq);
                    String v = part.substring(eq + 1);
                    if (k.equals("SESSDATA") && sess.isEmpty()) sess = v;
                    if (k.equals("bili_jct") && jct.isEmpty()) jct = v;
                    if (k.equals("DedeUserID") && uid.isEmpty()) uid = v;
                }
            }
            if (sess.isEmpty()) {
                out.put("ok", false); out.put("status", "error"); out.put("message", "已确认但未返回 SESSDATA，请刷新重试");
                return out;
            }
            prefs.edit()
                    .putString("sessdata", sess)
                    .putString("bili_jct", jct)
                    .putString("dedeuserid", uid)
                    .putString("buvid3", guestBuvid3)
                    .putString("buvid4", guestBuvid4)
                    .apply();
            JSONObject authSt = checkAuthStatus();
            out.put("ok", true);
            out.put("status", "done");
            out.put("auth", authSt);
            out.put("message", "已登录：" + authSt.optString("uname"));
            return out;
        } catch (Exception e) {
            try { out.put("ok", false); out.put("status", "network_error"); out.put("message", "连不上 B 站登录接口：" + e.getMessage()); } catch (Exception ignored) {}
            return out;
        }
    }

    // ===== Public & Logged-in Read-Only Data Fetchers =====
    public String expandShortUrl(String text) {
        Matcher m = Pattern.compile("https?://(?:b23\\.tv|bili2233\\.cn)/[0-9A-Za-z]+").matcher(text);
        if (!m.find()) return text;
        try {
            HttpResult hr = httpGet(m.group(), "", "https://www.bilibili.com/", 10000);
            return text + "\n" + hr.finalUrl;
        } catch (Exception e) {
            return text;
        }
    }

    public JSONObject fetchVideoView(String bvid) throws Exception {
        JSONObject r = getJson("https://api.bilibili.com/x/web-interface/view?bvid=" + URLEncoder.encode(bvid, "UTF-8"), getLoggedInCookie(), "https://www.bilibili.com/");
        if (r.optInt("code", -1) != 0) throw new RuntimeException("获取视频信息失败：" + r.optString("message"));
        return r.getJSONObject("data");
    }

    public JSONObject fetchReplyMain(String oid, int commentType) throws Exception {
        // Empirical rule: MUST be bare anon (empty cookie) when unauthenticated to avoid 3-reply throttle!
        String url = "https://api.bilibili.com/x/v2/reply/main?type=" + commentType + "&oid=" + oid + "&mode=3&next=0&ps=20";
        JSONObject r = getJson(url, getLoggedInCookie(), "https://www.bilibili.com/");
        if (r.optInt("code", -1) != 0) throw new RuntimeException("读取评论区失败：" + r.optString("message"));
        return r.optJSONObject("data") != null ? r.getJSONObject("data") : new JSONObject();
    }

    public JSONArray searchUsers(String keyword) throws Exception {
        Map<String, String> p = new TreeMap<>();
        p.put("search_type", "bili_user");
        p.put("keyword", keyword);
        p.put("page", "1");
        p.put("page_size", "8");
        JSONObject r = getWbiJson("https://api.bilibili.com/x/web-interface/wbi/search/type", p, getGuestOrUserCookie(), "https://search.bilibili.com/");
        JSONArray res = r.optJSONObject("data") != null ? r.optJSONObject("data").optJSONArray("result") : null;
        JSONArray out = new JSONArray();
        if (res != null) {
            for (int i = 0; i < res.length(); i++) {
                JSONObject it = res.getJSONObject(i);
                JSONObject u = new JSONObject();
                u.put("uid", it.optLong("mid"));
                u.put("uname", it.optString("uname"));
                u.put("face", normalizePic(it.optString("upic")));
                u.put("sign", it.optString("usign"));
                u.put("fans", it.optInt("fans"));
                out.put(u);
            }
        }
        return out;
    }

    public JSONArray fetchUserFavFolders(long uid) throws Exception {
        String url = "https://api.bilibili.com/x/v3/fav/folder/created/list-all?up_mid=" + uid;
        JSONObject r = getJson(url, getLoggedInCookie(), "https://space.bilibili.com/");
        if (r.optInt("code") == -101) r = getJson(url, "", "https://space.bilibili.com/");
        if (r.optInt("code", -1) != 0) throw new RuntimeException("查找收藏夹失败：" + r.optString("message"));
        JSONArray list = r.optJSONObject("data") != null ? r.optJSONObject("data").optJSONArray("list") : null;
        JSONArray out = new JSONArray();
        if (list != null) {
            for (int i = 0; i < list.length(); i++) {
                JSONObject f = list.getJSONObject(i);
                int attr = f.optInt("attr", 0);
                JSONObject o = new JSONObject();
                o.put("media_id", String.valueOf(f.optLong("id")));
                o.put("title", f.optString("title"));
                o.put("media_count", f.optInt("media_count"));
                o.put("is_public", (attr & 1) == 0);
                o.put("owner_uid", uid);
                out.put(o);
            }
        }
        return out;
    }

    public JSONObject fetchFavFolderInfo(String mediaId) throws Exception {
        String url = "https://api.bilibili.com/x/v3/fav/resource/list?media_id=" + URLEncoder.encode(mediaId, "UTF-8") + "&pn=1&ps=20&platform=web";
        JSONObject r = getJson(url, getLoggedInCookie(), "https://space.bilibili.com/");
        if (r.optInt("code") == -101) r = getJson(url, "", "https://space.bilibili.com/");
        if (r.optInt("code", -1) != 0) throw new RuntimeException("读取收藏夹失败：" + r.optString("message"));
        return r.optJSONObject("data") != null ? r.getJSONObject("data") : new JSONObject();
    }

    public JSONObject fetchPmSessions(int sessionType, int size) throws Exception {
        String ck = getLoggedInCookie();
        if (ck.isEmpty()) throw new RuntimeException("读取私信需要先扫码登录 B 站");
        String url = "https://api.vc.bilibili.com/session_svr/v1/session_svr/get_sessions?session_type=" + sessionType
                + "&group_fold=0&unfollow_fold=0&sort_rule=2&size=" + size + "&build=0&mobi_app=web";
        JSONObject r = getJson(url, ck, "https://message.bilibili.com/");
        if (r.optInt("code", -1) != 0) throw new RuntimeException("读取私信会话失败：" + r.optString("message"));
        return r.optJSONObject("data") != null ? r.getJSONObject("data") : new JSONObject();
    }

    public JSONObject fetchPmMessages(long talkerId, int sessionType, int size, long beginSeq) throws Exception {
        String ck = getLoggedInCookie();
        if (ck.isEmpty()) throw new RuntimeException("读取私信需要先扫码登录 B 站");
        String url = "https://api.vc.bilibili.com/svr_sync/v1/svr_sync/fetch_session_msgs?talker_id=" + talkerId
                + "&session_type=" + sessionType + "&size=" + size + "&sender_device_id=1&build=0&mobi_app=web"
                + (beginSeq > 0 ? "&begin_seqno=" + beginSeq : "");
        JSONObject r = getJson(url, ck, "https://message.bilibili.com/");
        if (r.optInt("code", -1) != 0) throw new RuntimeException("读取私信记录失败：" + r.optString("message"));
        return r.optJSONObject("data") != null ? r.getJSONObject("data") : new JSONObject();
    }

    public JSONObject fetchUserCardDetail(long mid) throws Exception {
        JSONObject r = getJson("https://api.bilibili.com/x/web-interface/card?mid=" + mid, getLoggedInCookie(), "https://space.bilibili.com/");
        return r.optJSONObject("data") != null ? r.getJSONObject("data") : new JSONObject();
    }

    public static String parsePmContent(int msgType, String raw) {
        if (msgType == 5) return "[对方撤回了一条消息]";
        if (raw != null && raw.trim().startsWith("{")) {
            try {
                JSONObject o = new JSONObject(raw);
                if (msgType == 1) return o.optString("content", "");
                if (msgType == 2) return "[图片]";
                if (msgType == 6) return "[表情]";
                if (msgType == 7) return "[分享] " + o.optString("title", o.optString("text", ""));
                String body = o.optString("content", o.optString("text", o.optString("title", "")));
                if (!body.isEmpty()) return body;
            } catch (Exception ignored) {}
        }
        return raw == null ? "" : raw;
    }
}
