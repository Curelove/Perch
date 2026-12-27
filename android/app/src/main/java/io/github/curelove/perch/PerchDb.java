package io.github.curelove.perch;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.List;

/** Local SQLite WAL persistence matching Perch desktop Schema v3. */
public final class PerchDb extends SQLiteOpenHelper {
    private static final String DB_NAME = "perch.db";
    private static final int DB_VERSION = 3;

    public PerchDb(Context ctx) {
        super(ctx, DB_NAME, null, DB_VERSION);
        setWriteAheadLoggingEnabled(true);
    }

    public static long nowTs() {
        return System.currentTimeMillis() / 1000L;
    }

    @Override
    public void onConfigure(SQLiteDatabase db) {
        super.onConfigure(db);
        db.setForeignKeyConstraintsEnabled(true);
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE IF NOT EXISTS targets (" +
                "target_key TEXT PRIMARY KEY, target_type TEXT NOT NULL DEFAULT 'video', " +
                "bvid TEXT NOT NULL DEFAULT '', oid TEXT NOT NULL DEFAULT '', comment_type INTEGER NOT NULL DEFAULT 1, " +
                "title TEXT NOT NULL DEFAULT '', author TEXT NOT NULL DEFAULT '', author_mid INTEGER NOT NULL DEFAULT 0, " +
                "cover_url TEXT NOT NULL DEFAULT '', jump_url TEXT NOT NULL DEFAULT '', pubdate INTEGER NOT NULL DEFAULT 0, " +
                "description TEXT NOT NULL DEFAULT '', stat_json TEXT NOT NULL DEFAULT '{}', pinned_json TEXT NOT NULL DEFAULT '[]', " +
                "pages_json TEXT NOT NULL DEFAULT '[]', season_json TEXT NOT NULL DEFAULT '{}', watch_note TEXT NOT NULL DEFAULT '', " +
                "preset_id TEXT NOT NULL DEFAULT '', custom_keywords TEXT NOT NULL DEFAULT '', up_only INTEGER NOT NULL DEFAULT 0, " +
                "deep_scan INTEGER NOT NULL DEFAULT 0, source_type TEXT NOT NULL DEFAULT 'manual', source_fav_id TEXT NOT NULL DEFAULT '', " +
                "source_fav_name TEXT NOT NULL DEFAULT '', status TEXT NOT NULL DEFAULT 'watching', monitor_up_dynamics INTEGER NOT NULL DEFAULT 1, " +
                "baseline_done INTEGER NOT NULL DEFAULT 0, created_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0, " +
                "last_checked_at INTEGER NOT NULL DEFAULT 0, next_check_at INTEGER NOT NULL DEFAULT 0, last_signal_at INTEGER NOT NULL DEFAULT 0, " +
                "last_error TEXT NOT NULL DEFAULT '')");

        db.execSQL("CREATE TABLE IF NOT EXISTS signals (" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT, target_key TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, " +
                "channel TEXT NOT NULL, priority TEXT NOT NULL DEFAULT 'high', is_baseline INTEGER NOT NULL DEFAULT 0, " +
                "is_read INTEGER NOT NULL DEFAULT 0, notify_status TEXT NOT NULL DEFAULT 'skip', author_name TEXT NOT NULL DEFAULT '', " +
                "author_mid INTEGER NOT NULL DEFAULT 0, is_up INTEGER NOT NULL DEFAULT 0, title TEXT NOT NULL DEFAULT '', " +
                "content TEXT NOT NULL DEFAULT '', parent_author TEXT NOT NULL DEFAULT '', parent_content TEXT NOT NULL DEFAULT '', " +
                "diff_before TEXT NOT NULL DEFAULT '', diff_after TEXT NOT NULL DEFAULT '', clues_json TEXT NOT NULL DEFAULT '{}', " +
                "images_json TEXT NOT NULL DEFAULT '[]', jump_url TEXT NOT NULL DEFAULT '', source_ts INTEGER NOT NULL DEFAULT 0, " +
                "created_at INTEGER NOT NULL DEFAULT 0, notified_at INTEGER NOT NULL DEFAULT 0, " +
                "FOREIGN KEY (target_key) REFERENCES targets(target_key) ON DELETE CASCADE)");

        db.execSQL("CREATE TABLE IF NOT EXISTS fav_folders (" +
                "media_id TEXT PRIMARY KEY, owner_uid INTEGER NOT NULL DEFAULT 0, owner_name TEXT NOT NULL DEFAULT '', " +
                "title TEXT NOT NULL DEFAULT '', media_count INTEGER NOT NULL DEFAULT 0, is_public INTEGER NOT NULL DEFAULT 1, " +
                "enabled INTEGER NOT NULL DEFAULT 0, last_synced_at INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '')");

        db.execSQL("CREATE TABLE IF NOT EXISTS pm_rules (" +
                "id TEXT PRIMARY KEY, mode TEXT NOT NULL DEFAULT 'rule', name TEXT NOT NULL DEFAULT '', " +
                "enabled INTEGER NOT NULL DEFAULT 1, muted INTEGER NOT NULL DEFAULT 0, target_uids_json TEXT NOT NULL DEFAULT '[]', " +
                "target_meta_json TEXT NOT NULL DEFAULT '{}', relation_scope TEXT NOT NULL DEFAULT 'all', " +
                "min_followers INTEGER NOT NULL DEFAULT 0, max_followers INTEGER NOT NULL DEFAULT 0, " +
                "min_level INTEGER NOT NULL DEFAULT 0, max_level INTEGER NOT NULL DEFAULT 6, official_only INTEGER NOT NULL DEFAULT 0, " +
                "keywords TEXT NOT NULL DEFAULT '', exclude_keywords TEXT NOT NULL DEFAULT '', require_links INTEGER NOT NULL DEFAULT 0, " +
                "only_after_my_msg INTEGER NOT NULL DEFAULT 0, time_window_start TEXT NOT NULL DEFAULT '', time_window_end TEXT NOT NULL DEFAULT '', " +
                "preset_id TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', baseline_done INTEGER NOT NULL DEFAULT 0, " +
                "created_at INTEGER NOT NULL DEFAULT 0, updated_at INTEGER NOT NULL DEFAULT 0, last_checked_at INTEGER NOT NULL DEFAULT 0, " +
                "last_match_at INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '')");

        db.execSQL("CREATE TABLE IF NOT EXISTS pm_messages (" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT, rule_id TEXT NOT NULL, fingerprint TEXT NOT NULL UNIQUE, " +
                "talker_id INTEGER NOT NULL, sender_uid INTEGER NOT NULL, sender_name TEXT NOT NULL DEFAULT '', " +
                "sender_face TEXT NOT NULL DEFAULT '', sender_followers INTEGER NOT NULL DEFAULT -1, sender_level INTEGER NOT NULL DEFAULT 0, " +
                "sender_official TEXT NOT NULL DEFAULT '', relation_label TEXT NOT NULL DEFAULT '', session_type INTEGER NOT NULL DEFAULT 1, " +
                "msg_key TEXT NOT NULL DEFAULT '', msg_seqno INTEGER NOT NULL DEFAULT 0, msg_type INTEGER NOT NULL DEFAULT 1, " +
                "content TEXT NOT NULL DEFAULT '', images_json TEXT NOT NULL DEFAULT '[]', clues_json TEXT NOT NULL DEFAULT '{}', " +
                "matched_reasons_json TEXT NOT NULL DEFAULT '[]', is_baseline INTEGER NOT NULL DEFAULT 0, is_read INTEGER NOT NULL DEFAULT 0, " +
                "notify_status TEXT NOT NULL DEFAULT 'pending', jump_url TEXT NOT NULL DEFAULT '', source_ts INTEGER NOT NULL DEFAULT 0, " +
                "created_at INTEGER NOT NULL DEFAULT 0, notified_at INTEGER NOT NULL DEFAULT 0, " +
                "FOREIGN KEY (rule_id) REFERENCES pm_rules(id) ON DELETE CASCADE)");

        db.execSQL("CREATE TABLE IF NOT EXISTS pm_session_cursors (" +
                "talker_id INTEGER NOT NULL, session_type INTEGER NOT NULL DEFAULT 1, last_seqno INTEGER NOT NULL DEFAULT 0, " +
                "last_my_msg_ts INTEGER NOT NULL DEFAULT 0, last_checked_at INTEGER NOT NULL DEFAULT 0, " +
                "PRIMARY KEY (talker_id, session_type))");

        db.execSQL("CREATE TABLE IF NOT EXISTS settings (key TEXT PRIMARY KEY, value_json TEXT NOT NULL)");
        db.execSQL("CREATE TABLE IF NOT EXISTS notify_channels (" +
                "id TEXT PRIMARY KEY, kind TEXT NOT NULL, name TEXT NOT NULL, enabled INTEGER NOT NULL DEFAULT 0, " +
                "config_json TEXT NOT NULL DEFAULT '{}', last_ok_at INTEGER NOT NULL DEFAULT 0, last_error TEXT NOT NULL DEFAULT '')");
        db.execSQL("CREATE TABLE IF NOT EXISTS notify_logs (" +
                "id INTEGER PRIMARY KEY AUTOINCREMENT, created_at INTEGER NOT NULL, channel_id TEXT NOT NULL DEFAULT '', " +
                "channel_name TEXT NOT NULL DEFAULT '', ok INTEGER NOT NULL, signal_count INTEGER NOT NULL DEFAULT 0, " +
                "summary TEXT NOT NULL DEFAULT '', error TEXT NOT NULL DEFAULT '')");

        db.execSQL("INSERT OR IGNORE INTO notify_channels(id, kind, name, enabled, config_json) " +
                "VALUES ('desktop_toast', 'desktop_toast', '手机通知栏提醒', 1, '{}')");
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        onCreate(db);
    }

    public JSONObject getSettings() {
        JSONObject s = new JSONObject();
        try {
            s.put("poll_interval_min", 20);
            s.put("pm_poll_interval_min", 5);
            s.put("active_hour_start", 8);
            s.put("active_hour_end", 23);
            s.put("scheduler_paused", false);
            s.put("smart_backoff", true);
            s.put("notify_up_dynamics", true);
            s.put("notify_community_links", true);
            s.put("default_preset", CluesExtractor.DEFAULT_PRESET_ID);
            s.put("custom_keywords", "开源, github, 仓库, 链接, 网盘, 夸克, 百度, 提取码, 下载, 置顶, 简介");
            s.put("network_mode", "system");
            s.put("theme", "light");
            s.put("close_to_tray", true);
            s.put("desktop_sound", true);
            s.put("desktop_card_duration_sec", 8);
            s.put("desktop_dnd", false);
            s.put("fav_lookup_uid", "");
            s.put("fav_lookup_name", "");
            s.put("prompt_template", "请帮我梳理这条 B 站蹲到的更新内容：\n- 标题：《{title}》（UP：{author}）\n- 链接：{url}\n{note_line}{resources_block}{quotes_block}");
        } catch (Exception ignored) {}

        try (Cursor c = getReadableDatabase().rawQuery("SELECT key, value_json FROM settings", null)) {
            while (c.moveToNext()) {
                String k = c.getString(0);
                String v = c.getString(1);
                try {
                    Object parsed = new JSONObject("{\"v\":" + v + "}").get("v");
                    s.put(k, parsed);
                } catch (Exception ignored) {}
            }
        }
        return s;
    }

    public JSONObject updateSettings(JSONObject patch) {
        SQLiteDatabase db = getWritableDatabase();
        JSONArray names = patch.names();
        if (names != null) {
            for (int i = 0; i < names.length(); i++) {
                String k = names.optString(i);
                Object v = patch.opt(k);
                ContentValues cv = new ContentValues();
                cv.put("key", k);
                cv.put("value_json", JSONObject.wrap(v) instanceof String ? JSONObject.quote((String) v) : String.valueOf(v));
                db.insertWithOnConflict("settings", null, cv, SQLiteDatabase.CONFLICT_REPLACE);
            }
        }
        return getSettings();
    }

    public JSONArray listTargetsWithCounts() {
        JSONArray arr = new JSONArray();
        String sql = "SELECT t.*, " +
                "(SELECT COUNT(*) FROM signals s WHERE s.target_key = t.target_key AND s.is_baseline = 0 AND s.is_read = 0) AS unread_count, " +
                "(SELECT COUNT(*) FROM signals s WHERE s.target_key = t.target_key AND s.is_baseline = 0) AS new_total_count " +
                "FROM targets t ORDER BY CASE t.status WHEN 'watching' THEN 0 WHEN 'found' THEN 1 ELSE 2 END ASC, unread_count DESC, t.last_signal_at DESC, t.created_at DESC";
        try (Cursor c = getReadableDatabase().rawQuery(sql, null)) {
            while (c.moveToNext()) arr.put(cursorToTarget(c));
        }
        return arr;
    }

    public JSONObject getTargetDetail(String targetKey) {
        JSONObject t = null;
        try (Cursor c = getReadableDatabase().rawQuery("SELECT * FROM targets WHERE target_key = ?", new String[]{targetKey})) {
            if (c.moveToFirst()) t = cursorToTarget(c);
        }
        if (t == null) return null;
        JSONArray sigs = new JSONArray();
        int unread = 0, newTotal = 0;
        try (Cursor c = getReadableDatabase().rawQuery(
                "SELECT * FROM signals WHERE target_key = ? ORDER BY is_baseline ASC, source_ts DESC, id DESC LIMIT 200",
                new String[]{targetKey})) {
            while (c.moveToNext()) {
                JSONObject s = cursorToSignal(c);
                sigs.put(s);
                if (!s.optBoolean("is_baseline")) {
                    newTotal++;
                    if (!s.optBoolean("is_read")) unread++;
                }
            }
        }
        try {
            t.put("signals", sigs);
            t.put("unread_count", unread);
            t.put("new_total_count", newTotal);
            t.put("resources", collectResources(t, sigs));
            t.put("copy_summary", buildSummary(t, sigs));
        } catch (Exception ignored) {}
        return t;
    }

    private JSONArray collectResources(JSONObject t, JSONArray sigs) {
        JSONArray out = new JSONArray();
        java.util.Set<String> seen = new java.util.HashSet<>();
        for (int i = 0; i < sigs.length(); i++) {
            JSONObject s = sigs.optJSONObject(i);
            if (s == null) continue;
            JSONArray flat = CluesExtractor.flattenResources(s.optJSONObject("clues"));
            for (int j = 0; j < flat.length(); j++) {
                JSONObject it = flat.optJSONObject(j);
                if (it == null) continue;
                String dedup = it.optString("kind") + "|" + it.optString("value");
                if (!seen.add(dedup)) continue;
                try {
                    it.put("from_up", s.optBoolean("is_up"));
                    it.put("source_ts", s.optLong("source_ts"));
                    it.put("source_jump_url", s.optString("jump_url"));
                    String excerpt = s.optString("content", "").replace('\n', ' ').trim();
                    if (excerpt.length() > 72) excerpt = excerpt.substring(0, 71) + "…";
                    it.put("source_excerpt", excerpt);
                    out.put(it);
                } catch (Exception ignored) {}
            }
        }
        return out;
    }

    private String buildSummary(JSONObject t, JSONArray sigs) {
        StringBuilder sb = new StringBuilder();
        sb.append("《").append(t.optString("title")).append("》（UP：").append(t.optString("author")).append("）\n");
        sb.append("链接：").append(t.optString("jump_url")).append("\n");
        int n = Math.min(5, sigs.length());
        for (int i = 0; i < n; i++) {
            JSONObject s = sigs.optJSONObject(i);
            if (s != null) sb.append("- ").append(s.optString("title")).append("：").append(s.optString("content")).append("\n");
        }
        return sb.toString();
    }

    public long insertSignalIfNew(ContentValues cv) {
        return getWritableDatabase().insertWithOnConflict("signals", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
    }

    public JSONArray listFavFolders() {
        JSONArray out = new JSONArray();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT * FROM fav_folders ORDER BY enabled DESC, media_count DESC, title ASC", null)) {
            while (c.moveToNext()) {
                JSONObject o = new JSONObject();
                try {
                    o.put("media_id", c.getString(c.getColumnIndexOrThrow("media_id")));
                    o.put("owner_uid", c.getLong(c.getColumnIndexOrThrow("owner_uid")));
                    o.put("owner_name", c.getString(c.getColumnIndexOrThrow("owner_name")));
                    o.put("title", c.getString(c.getColumnIndexOrThrow("title")));
                    o.put("media_count", c.getInt(c.getColumnIndexOrThrow("media_count")));
                    o.put("is_public", c.getInt(c.getColumnIndexOrThrow("is_public")) != 0);
                    o.put("enabled", c.getInt(c.getColumnIndexOrThrow("enabled")) != 0);
                    o.put("last_synced_at", c.getLong(c.getColumnIndexOrThrow("last_synced_at")));
                    o.put("last_error", c.getString(c.getColumnIndexOrThrow("last_error")));
                } catch (Exception ignored) {}
                out.put(o);
            }
        }
        return out;
    }

    public JSONArray listNotifyChannels() {
        JSONArray out = new JSONArray();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT * FROM notify_channels ORDER BY id ASC", null)) {
            while (c.moveToNext()) {
                JSONObject o = new JSONObject();
                try {
                    o.put("id", c.getString(0));
                    o.put("kind", c.getString(1));
                    o.put("name", c.getString(2));
                    o.put("enabled", c.getInt(3) != 0);
                    o.put("config", new JSONObject(c.getString(4)));
                    o.put("last_ok_at", c.getLong(5));
                    o.put("last_error", c.getString(6));
                } catch (Exception ignored) {}
                out.put(o);
            }
        }
        return out;
    }

    public JSONArray listNotifyLogs() {
        JSONArray out = new JSONArray();
        try (Cursor c = getReadableDatabase().rawQuery("SELECT * FROM notify_logs ORDER BY id DESC LIMIT 15", null)) {
            while (c.moveToNext()) {
                JSONObject o = new JSONObject();
                try {
                    o.put("id", c.getLong(0));
                    o.put("created_at", c.getLong(1));
                    o.put("channel_id", c.getString(2));
                    o.put("channel_name", c.getString(3));
                    o.put("ok", c.getInt(4) != 0);
                    o.put("signal_count", c.getInt(5));
                    o.put("summary", c.getString(6));
                    o.put("error", c.getString(7));
                } catch (Exception ignored) {}
                out.put(o);
            }
        }
        return out;
    }

    public JSONArray listPmRulesWithCounts() {
        JSONArray out = new JSONArray();
        String sql = "SELECT r.*, " +
                "(SELECT COUNT(*) FROM pm_messages m WHERE m.rule_id = r.id AND m.is_baseline = 0 AND m.is_read = 0) AS unread_count, " +
                "(SELECT COUNT(*) FROM pm_messages m WHERE m.rule_id = r.id AND m.is_baseline = 0) AS new_total_count " +
                "FROM pm_rules r ORDER BY r.enabled DESC, unread_count DESC, r.last_match_at DESC, r.created_at DESC";
        try (Cursor c = getReadableDatabase().rawQuery(sql, null)) {
            while (c.moveToNext()) out.put(cursorToPmRule(c));
        }
        return out;
    }

    public JSONObject getPmRuleDetail(String ruleId) {
        JSONObject rule = null;
        try (Cursor c = getReadableDatabase().rawQuery("SELECT * FROM pm_rules WHERE id = ?", new String[]{ruleId})) {
            if (c.moveToFirst()) rule = cursorToPmRule(c);
        }
        if (rule == null) return null;
        JSONArray msgs = new JSONArray();
        int unread = 0;
        try (Cursor c = getReadableDatabase().rawQuery(
                "SELECT * FROM pm_messages WHERE rule_id = ? ORDER BY is_baseline ASC, source_ts DESC, id DESC LIMIT 150",
                new String[]{ruleId})) {
            while (c.moveToNext()) {
                JSONObject m = cursorToPmMsg(c);
                msgs.put(m);
                if (!m.optBoolean("is_baseline") && !m.optBoolean("is_read")) unread++;
            }
        }
        try {
            rule.put("messages", msgs);
            rule.put("unread_count", unread);
        } catch (Exception ignored) {}
        return rule;
    }

    private JSONObject cursorToTarget(Cursor c) {
        JSONObject o = new JSONObject();
        try {
            o.put("target_key", getStr(c, "target_key"));
            o.put("target_type", getStr(c, "target_type"));
            o.put("bvid", getStr(c, "bvid"));
            o.put("oid", getStr(c, "oid"));
            o.put("comment_type", getInt(c, "comment_type"));
            o.put("title", getStr(c, "title"));
            o.put("author", getStr(c, "author"));
            o.put("author_mid", getLong(c, "author_mid"));
            o.put("cover_url", getStr(c, "cover_url"));
            o.put("jump_url", getStr(c, "jump_url"));
            o.put("pubdate", getLong(c, "pubdate"));
            o.put("description", getStr(c, "description"));
            o.put("stat", new JSONObject(getStr(c, "stat_json", "{}")));
            o.put("pinned", new JSONArray(getStr(c, "pinned_json", "[]")));
            o.put("pages", new JSONArray(getStr(c, "pages_json", "[]")));
            o.put("season", new JSONObject(getStr(c, "season_json", "{}")));
            o.put("watch_note", getStr(c, "watch_note"));
            o.put("preset_id", getStr(c, "preset_id"));
            o.put("custom_keywords", getStr(c, "custom_keywords"));
            o.put("up_only", getInt(c, "up_only") != 0);
            o.put("deep_scan", getInt(c, "deep_scan") != 0);
            o.put("source_type", getStr(c, "source_type"));
            o.put("source_fav_id", getStr(c, "source_fav_id"));
            o.put("source_fav_name", getStr(c, "source_fav_name"));
            o.put("status", getStr(c, "status"));
            o.put("monitor_up_dynamics", getInt(c, "monitor_up_dynamics") != 0);
            o.put("baseline_done", getInt(c, "baseline_done") != 0);
            o.put("created_at", getLong(c, "created_at"));
            o.put("updated_at", getLong(c, "updated_at"));
            o.put("last_checked_at", getLong(c, "last_checked_at"));
            o.put("next_check_at", getLong(c, "next_check_at"));
            o.put("last_signal_at", getLong(c, "last_signal_at"));
            o.put("last_error", getStr(c, "last_error"));
            int uIdx = c.getColumnIndex("unread_count");
            if (uIdx >= 0) o.put("unread_count", c.getInt(uIdx));
            int nIdx = c.getColumnIndex("new_total_count");
            if (nIdx >= 0) o.put("new_total_count", c.getInt(nIdx));
        } catch (Exception ignored) {}
        return o;
    }

    private JSONObject cursorToSignal(Cursor c) {
        JSONObject o = new JSONObject();
        try {
            o.put("id", getLong(c, "id"));
            o.put("target_key", getStr(c, "target_key"));
            o.put("fingerprint", getStr(c, "fingerprint"));
            o.put("channel", getStr(c, "channel"));
            o.put("priority", getStr(c, "priority"));
            o.put("is_baseline", getInt(c, "is_baseline") != 0);
            o.put("is_read", getInt(c, "is_read") != 0);
            o.put("notify_status", getStr(c, "notify_status"));
            o.put("author_name", getStr(c, "author_name"));
            o.put("author_mid", getLong(c, "author_mid"));
            o.put("is_up", getInt(c, "is_up") != 0);
            o.put("title", getStr(c, "title"));
            o.put("content", getStr(c, "content"));
            o.put("parent_author", getStr(c, "parent_author"));
            o.put("parent_content", getStr(c, "parent_content"));
            o.put("diff_before", getStr(c, "diff_before"));
            o.put("diff_after", getStr(c, "diff_after"));
            o.put("clues", new JSONObject(getStr(c, "clues_json", "{}")));
            o.put("images", new JSONArray(getStr(c, "images_json", "[]")));
            o.put("jump_url", getStr(c, "jump_url"));
            o.put("source_ts", getLong(c, "source_ts"));
            o.put("created_at", getLong(c, "created_at"));
        } catch (Exception ignored) {}
        return o;
    }

    private JSONObject cursorToPmRule(Cursor c) {
        JSONObject o = new JSONObject();
        try {
            o.put("id", getStr(c, "id"));
            o.put("mode", getStr(c, "mode"));
            o.put("name", getStr(c, "name"));
            o.put("enabled", getInt(c, "enabled") != 0);
            o.put("muted", getInt(c, "muted") != 0);
            o.put("target_uids", new JSONArray(getStr(c, "target_uids_json", "[]")));
            o.put("target_meta", new JSONObject(getStr(c, "target_meta_json", "{}")));
            o.put("relation_scope", getStr(c, "relation_scope"));
            o.put("min_followers", getInt(c, "min_followers"));
            o.put("max_followers", getInt(c, "max_followers"));
            o.put("min_level", getInt(c, "min_level"));
            o.put("max_level", getInt(c, "max_level"));
            o.put("official_only", getInt(c, "official_only") != 0);
            o.put("keywords", getStr(c, "keywords"));
            o.put("exclude_keywords", getStr(c, "exclude_keywords"));
            o.put("require_links", getInt(c, "require_links") != 0);
            o.put("only_after_my_msg", getInt(c, "only_after_my_msg") != 0);
            o.put("time_window_start", getStr(c, "time_window_start"));
            o.put("time_window_end", getStr(c, "time_window_end"));
            o.put("preset_id", getStr(c, "preset_id"));
            o.put("note", getStr(c, "note"));
            o.put("baseline_done", getInt(c, "baseline_done") != 0);
            o.put("last_checked_at", getLong(c, "last_checked_at"));
            o.put("last_match_at", getLong(c, "last_match_at"));
            o.put("last_error", getStr(c, "last_error"));
            int uIdx = c.getColumnIndex("unread_count");
            if (uIdx >= 0) o.put("unread_count", c.getInt(uIdx));
        } catch (Exception ignored) {}
        return o;
    }

    private JSONObject cursorToPmMsg(Cursor c) {
        JSONObject o = new JSONObject();
        try {
            o.put("id", getLong(c, "id"));
            o.put("rule_id", getStr(c, "rule_id"));
            o.put("talker_id", getLong(c, "talker_id"));
            o.put("sender_uid", getLong(c, "sender_uid"));
            o.put("sender_name", getStr(c, "sender_name"));
            o.put("sender_face", getStr(c, "sender_face"));
            o.put("sender_followers", getInt(c, "sender_followers"));
            o.put("sender_level", getInt(c, "sender_level"));
            o.put("sender_official", getStr(c, "sender_official"));
            o.put("relation_label", getStr(c, "relation_label"));
            o.put("content", getStr(c, "content"));
            o.put("images", new JSONArray(getStr(c, "images_json", "[]")));
            o.put("clues", new JSONObject(getStr(c, "clues_json", "{}")));
            o.put("matched_reasons", new JSONArray(getStr(c, "matched_reasons_json", "[]")));
            o.put("is_baseline", getInt(c, "is_baseline") != 0);
            o.put("is_read", getInt(c, "is_read") != 0);
            o.put("jump_url", getStr(c, "jump_url"));
            o.put("source_ts", getLong(c, "source_ts"));
        } catch (Exception ignored) {}
        return o;
    }

    private static String getStr(Cursor c, String col) { return getStr(c, col, ""); }
    private static String getStr(Cursor c, String col, String def) {
        int idx = c.getColumnIndex(col);
        if (idx < 0 || c.isNull(idx)) return def;
        return c.getString(idx);
    }
    private static int getInt(Cursor c, String col) {
        int idx = c.getColumnIndex(col);
        return (idx < 0 || c.isNull(idx)) ? 0 : c.getInt(idx);
    }
    private static long getLong(Cursor c, String col) {
        int idx = c.getColumnIndex(col);
        return (idx < 0 || c.isNull(idx)) ? 0L : c.getLong(idx);
    }
}
