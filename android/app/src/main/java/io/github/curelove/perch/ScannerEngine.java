package io.github.curelove.perch;

import android.content.ContentValues;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import org.json.JSONArray;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.List;
import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Core video + fav folder + read-only PM scanning engine for Android. */
public final class ScannerEngine {
    private final PerchDb db;
    private final BiliClient bili;
    private final AndroidNotifier notifier;

    public ScannerEngine(PerchDb db, BiliClient bili, AndroidNotifier notifier) {
        this.db = db;
        this.bili = bili;
        this.notifier = notifier;
    }

    public JSONObject addTarget(String rawInput, String watchNote) throws Exception {
        String expanded = bili.expandShortUrl(rawInput == null ? "" : rawInput.trim());
        Matcher mBv = Pattern.compile("\\b(BV[0-9A-Za-z]{10})\\b").matcher(expanded);
        if (!mBv.find()) throw new IllegalArgumentException("暂未识别出 BV 号，请粘贴 B 站视频链接或直接从 B 站 App 分享到 Perch");
        String bvid = mBv.group(1);

        boolean existed = db.getTargetDetail(bvid) != null;
        if (!existed) {
            JSONObject view = bili.fetchVideoView(bvid);
            JSONObject owner = view.optJSONObject("owner");
            JSONObject stat = view.optJSONObject("stat");
            long now = PerchDb.nowTs();
            ContentValues cv = new ContentValues();
            cv.put("target_key", bvid);
            cv.put("target_type", "video");
            cv.put("bvid", bvid);
            cv.put("oid", String.valueOf(view.optLong("aid", 0)));
            cv.put("comment_type", 1);
            cv.put("title", view.optString("title", bvid));
            cv.put("author", owner != null ? owner.optString("name", "") : "");
            cv.put("author_mid", owner != null ? owner.optLong("mid", 0) : 0);
            cv.put("cover_url", BiliClient.normalizePic(view.optString("pic", "")));
            cv.put("jump_url", "https://www.bilibili.com/video/" + bvid);
            cv.put("pubdate", view.optLong("pubdate", 0));
            cv.put("description", view.optString("desc", ""));
            cv.put("stat_json", stat != null ? stat.toString() : "{}");
            cv.put("pages_json", view.optJSONArray("pages") != null ? view.optJSONArray("pages").toString() : "[]");
            cv.put("watch_note", watchNote == null ? "" : watchNote);
            cv.put("status", "watching");
            cv.put("created_at", now);
            cv.put("updated_at", now);
            db.getWritableDatabase().insertWithOnConflict("targets", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
        } else {
            ContentValues cv = new ContentValues();
            cv.put("status", "watching");
            cv.put("updated_at", PerchDb.nowTs());
            db.getWritableDatabase().update("targets", cv, "target_key = ?", new String[]{bvid});
        }

        JSONObject scanRes = scanTarget(bvid);
        JSONObject out = new JSONObject();
        out.put("ok", true);
        out.put("target_key", bvid);
        out.put("already_existed", existed);
        out.put("scan", scanRes);
        out.put("target", db.getTargetDetail(bvid));
        return out;
    }

    public JSONObject scanTarget(String targetKey) {
        JSONObject res = new JSONObject();
        JSONObject t = db.getTargetDetail(targetKey);
        if (t == null) {
            try { res.put("ok", false); res.put("error", "未找到条目"); } catch (Exception ignored) {}
            return res;
        }
        long now = PerchDb.nowTs();
        int newSignals = 0;
        boolean isBase = !t.optBoolean("baseline_done", false);
        try {
            JSONObject view = bili.fetchVideoView(t.optString("bvid", targetKey));
            String oid = String.valueOf(view.optLong("aid", 0));
            long upMid = view.optJSONObject("owner") != null ? view.optJSONObject("owner").optLong("mid", 0) : t.optLong("author_mid", 0);
            String upName = view.optJSONObject("owner") != null ? view.optJSONObject("owner").optString("name", "") : t.optString("author", "");
            String newDesc = view.optString("desc", "");
            String oldDesc = t.optString("description", "");

            JSONObject settings = db.getSettings();
            List<String> kws = CluesExtractor.splitWords(
                    !t.optString("custom_keywords", "").isEmpty()
                            ? t.optString("custom_keywords")
                            : settings.optString("custom_keywords", ""));

            // 1. Description change
            if (!isBase && !newDesc.trim().equals(oldDesc.trim())) {
                JSONObject c = CluesExtractor.extract(newDesc, kws, null, false);
                if (insertSig(targetKey, "desc:" + newDesc.hashCode(), "desc_changed", false, upName, upMid, true,
                        "简介改了", newDesc, oldDesc, newDesc, c, new JSONArray(), t.optString("jump_url"), now)) {
                    newSignals++;
                }
            }

            // 2. Pages added
            JSONArray newPages = view.optJSONArray("pages") != null ? view.optJSONArray("pages") : new JSONArray();
            JSONArray oldPages = t.optJSONArray("pages") != null ? t.optJSONArray("pages") : new JSONArray();
            if (!isBase && newPages.length() > oldPages.length()) {
                String addedTitle = newPages.getJSONObject(newPages.length() - 1).optString("part", "新分P");
                if (insertSig(targetKey, "pages:" + newPages.length(), "pages_added", false, upName, upMid, true,
                        "新增分P（共 " + newPages.length() + " P）", "最新分P：" + addedTitle, "", "",
                        new JSONObject(), new JSONArray(), t.optString("jump_url"), now)) {
                    newSignals++;
                }
            }

            // 3. Replies & Pinned (strictly bare anon when unauthenticated!)
            JSONObject rdata = bili.fetchReplyMain(oid, 1);
            JSONArray pinnedArr = new JSONArray();
            JSONObject topObj = rdata.optJSONObject("top");
            JSONObject upperTop = topObj != null ? topObj.optJSONObject("upper") : null;
            if (upperTop != null) {
                pinnedArr.put(upperTop);
                String msg = upperTop.optJSONObject("content") != null ? upperTop.optJSONObject("content").optString("message", "") : "";
                long rpid = upperTop.optLong("rpid", 0);
                JSONObject c = CluesExtractor.extract(msg, kws, extractJumpUrls(upperTop), false);
                if (insertSig(targetKey, "pin:" + rpid + ":" + msg.hashCode(), "pinned_added", isBase,
                        upName, upMid, true, "置顶评论", msg, "", "", c, extractPics(upperTop),
                        t.optString("jump_url") + "#reply" + rpid, upperTop.optLong("ctime", now))) {
                    if (!isBase) newSignals++;
                }
            }

            boolean upOnly = t.optBoolean("up_only", false);
            JSONArray replies = rdata.optJSONArray("replies");
            if (replies != null) {
                for (int i = 0; i < replies.length(); i++) {
                    JSONObject rep = replies.getJSONObject(i);
                    long rpid = rep.optLong("rpid", 0);
                    JSONObject mem = rep.optJSONObject("member");
                    long mid = mem != null ? mem.optLong("mid", 0) : 0;
                    String uname = mem != null ? mem.optString("uname", "") : "";
                    String msg = rep.optJSONObject("content") != null ? rep.optJSONObject("content").optString("message", "") : "";
                    JSONArray pics = extractPics(rep);
                    JSONObject c = CluesExtractor.extract(msg, kws, extractJumpUrls(rep), pics.length() > 0);
                    boolean isUp = (mid == upMid);
                    if (isUp) {
                        if (insertSig(targetKey, "rep:" + rpid, "up_comment", isBase, uname, mid, true,
                                "UP 主评论", msg, "", "", c, pics, t.optString("jump_url") + "#reply" + rpid, rep.optLong("ctime", now))) {
                            if (!isBase) newSignals++;
                        }
                    } else if (!upOnly && c.optBoolean("has_direct_resource", false)) {
                        if (insertSig(targetKey, "clue:" + rpid, "community_clue", isBase, uname, mid, false,
                                "评论区线索", msg, "", "", c, pics, t.optString("jump_url") + "#reply" + rpid, rep.optLong("ctime", now))) {
                            if (!isBase) newSignals++;
                        }
                    }
                    // Check embedded sub-replies from UP
                    JSONArray subs = rep.optJSONArray("replies");
                    if (subs != null) {
                        for (int j = 0; j < subs.length(); j++) {
                            JSONObject sub = subs.getJSONObject(j);
                            long srpid = sub.optLong("rpid", 0);
                            JSONObject smem = sub.optJSONObject("member");
                            long smid = smem != null ? smem.optLong("mid", 0) : 0;
                            if (smid != upMid) continue;
                            String smsg = sub.optJSONObject("content") != null ? sub.optJSONObject("content").optString("message", "") : "";
                            JSONArray spics = extractPics(sub);
                            JSONObject sc = CluesExtractor.extract(smsg, kws, extractJumpUrls(sub), spics.length() > 0);
                            if (insertSig(targetKey, "sub:" + srpid, "up_subreply", isBase, upName, upMid, true,
                                    "UP 主在楼中楼回复", smsg, "", "", sc, spics, t.optString("jump_url") + "#reply" + srpid, sub.optLong("ctime", now))) {
                                if (!isBase) newSignals++;
                            }
                        }
                    }
                }
            }

            ContentValues up = new ContentValues();
            up.put("title", view.optString("title", t.optString("title")));
            up.put("description", newDesc);
            up.put("stat_json", view.optJSONObject("stat") != null ? view.optJSONObject("stat").toString() : "{}");
            up.put("pages_json", newPages.toString());
            up.put("pinned_json", pinnedArr.toString());
            up.put("baseline_done", 1);
            up.put("last_checked_at", now);
            up.put("updated_at", now);
            up.put("last_error", "");
            if (newSignals > 0) up.put("last_signal_at", now);
            db.getWritableDatabase().update("targets", up, "target_key = ?", new String[]{targetKey});

            if (newSignals > 0) {
                notifier.notifyVideoUpdate(targetKey, view.optString("title", targetKey), newSignals, t.optString("jump_url"));
            }
            res.put("ok", true);
            res.put("new_signals", newSignals);
        } catch (Exception e) {
            ContentValues err = new ContentValues();
            err.put("last_checked_at", now);
            err.put("last_error", String.valueOf(e.getMessage()));
            db.getWritableDatabase().update("targets", err, "target_key = ?", new String[]{targetKey});
            try { res.put("ok", false); res.put("error", e.getMessage()); } catch (Exception ignored) {}
        }
        return res;
    }

    public JSONObject pollAllWatching() {
        JSONArray targets = db.listTargetsWithCounts();
        int checked = 0, totalNew = 0, failed = 0;
        for (int i = 0; i < targets.length(); i++) {
            JSONObject t = targets.optJSONObject(i);
            if (t == null || !"watching".equals(t.optString("status"))) continue;
            JSONObject r = scanTarget(t.optString("target_key"));
            checked++;
            if (!r.optBoolean("ok")) failed++;
            totalNew += r.optInt("new_signals", 0);
            try { Thread.sleep(250); } catch (InterruptedException ignored) {}
        }
        JSONObject out = new JSONObject();
        try { out.put("ok", true); out.put("checked", checked); out.put("failed",failed); out.put("new_signals", totalNew); } catch (Exception ignored) {}
        return out;
    }

    public JSONArray lookupFavFolders(long uid, String ownerName) throws Exception {
        JSONArray list = bili.fetchUserFavFolders(uid);
        return saveResults(uid,ownerName,"",list);
    }

    public JSONArray lookupOneFolder(String fid) throws Exception {
        JSONObject info = bili.fetchFavFolderInfo(fid).getJSONObject("info");
        JSONObject owner = info.getJSONObject("upper");
        JSONObject folder = new JSONObject().put("media_id",fid).put("title",info.getString("title"))
                .put("media_count",info.optInt("media_count")).put("is_public",(info.optInt("attr") & 1)==0);
        return saveResults(owner.getLong("mid"),owner.optString("name"),fid,new JSONArray().put(folder));
    }

    private JSONArray saveResults(long uid, String ownerName, String fid, JSONArray list) throws Exception {
        SQLiteDatabase wdb = db.getWritableDatabase();
        JSONArray ids = new JSONArray();
        wdb.beginTransaction();
        try {
            for (int i = 0; i < list.length(); i++) {
                JSONObject f = list.getJSONObject(i);
                ContentValues cv = new ContentValues();
                cv.put("media_id", f.getString("media_id"));
                cv.put("owner_uid", uid);
                cv.put("owner_name", ownerName == null ? "" : ownerName);
                cv.put("title", f.getString("title"));
                cv.put("media_count", f.optInt("media_count"));
                cv.put("is_public", f.optBoolean("is_public", true) ? 1 : 0);
                wdb.insertWithOnConflict("fav_folders", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
                wdb.update("fav_folders", cv, "media_id = ?", new String[]{f.getString("media_id")});
            }
            for (int i=0; i<list.length(); i++) ids.put(list.getJSONObject(i).getString("media_id"));
            db.updateSettings(new JSONObject().put("fav_lookup_uid",String.valueOf(uid))
                    .put("fav_lookup_name",ownerName).put("fav_lookup_fid",fid).put("fav_result_ids",ids));
            JSONArray results = folders(false);
            wdb.setTransactionSuccessful();
            return results;
        } finally { wdb.endTransaction(); }
    }

    public JSONArray folders(boolean enabledOnly) throws Exception {
        JSONObject s = db.getSettings();
        JSONArray ids = s.optJSONArray("fav_result_ids"), all = db.listFavFolders(), out = new JSONArray();
        java.util.Set<String> visible = new java.util.HashSet<>();
        if (ids != null) for (int i=0; i<ids.length(); i++) visible.add(ids.optString(i));
        for (int i=0;i<all.length();i++) {
            JSONObject f = all.getJSONObject(i);
            if (enabledOnly ? f.optBoolean("enabled") :
                (f.optLong("owner_uid") == s.optLong("fav_lookup_uid",-1) && visible.contains(f.optString("media_id"))))
                out.put(f);
        }
        return out;
    }

    public JSONObject syncEnabledFavFolders() {
        JSONArray folders = db.listFavFolders();
        JSONArray added = new JSONArray();
        JSONArray errors = new JSONArray();
        for (int i = 0; i < folders.length(); i++) {
            JSONObject f = folders.optJSONObject(i);
            if (f == null || !f.optBoolean("enabled", false)) continue;
            String fid = f.optString("media_id");
            try {
                JSONObject data = bili.fetchFavFolderInfo(fid);
                JSONArray medias = data.optJSONArray("medias");
                if (medias != null) {
                    for (int j = 0; j < Math.min(20, medias.length()); j++) {
                        JSONObject m = medias.getJSONObject(j);
                        String bvid = m.optString("bvid", m.optString("bv_id", ""));
                        if (bvid.startsWith("BV") && db.getTargetDetail(bvid) == null) {
                            addTarget(bvid, "");
                            added.put(bvid);
                        }
                    }
                }
                ContentValues cv = new ContentValues();
                cv.put("last_synced_at", PerchDb.nowTs());
                cv.put("last_error", "");
                db.getWritableDatabase().update("fav_folders", cv, "media_id = ?", new String[]{fid});
            } catch (Exception e) {
                ContentValues cv = new ContentValues();
                cv.put("last_error",e.getMessage());
                db.getWritableDatabase().update("fav_folders",cv,"media_id = ?",new String[]{fid});
                errors.put(e.getMessage());
            }
        }
        JSONObject out = new JSONObject();
        try { out.put("ok", errors.length() == 0); out.put("added_keys", added); out.put("errors", errors); } catch (Exception ignored) {}
        return out;
    }

    public JSONObject pollPmRules(String onlyRuleId) throws Exception {
        long myUid = bili.getLoggedInUid();
        JSONObject out = new JSONObject();
        if (myUid <= 0) {
            out.put("ok", true); out.put("skipped", "not_logged_in"); out.put("new_matches", 0);
            return out;
        }
        JSONArray rules = db.listPmRulesWithCounts();
        List<JSONObject> active = new ArrayList<>();
        for (int i = 0; i < rules.length(); i++) {
            JSONObject r = rules.getJSONObject(i);
            if (r.optBoolean("enabled") && (onlyRuleId == null || onlyRuleId.isEmpty() || onlyRuleId.equals(r.optString("id")))) {
                active.add(r);
            }
        }
        if (active.isEmpty()) {
            out.put("ok", true); out.put("skipped", "no_enabled_rules"); out.put("new_matches", 0);
            return out;
        }

        JSONObject sessData = bili.fetchPmSessions(4, 30);
        JSONArray slist = sessData.optJSONArray("session_list");
        long now = PerchDb.nowTs();
        int newMatches = 0;
        if (slist != null) {
            for (int i = 0; i < slist.length(); i++) {
                JSONObject s = slist.getJSONObject(i);
                long tid = s.optLong("talker_id", 0);
                int stype = s.optInt("session_type", 1);
                if (tid <= 0 || stype != 1 || s.optInt("system_msg_type", 0) > 0) continue;
                JSONObject mdata = bili.fetchPmMessages(tid, stype, 15, 0);
                JSONArray msgs = mdata.optJSONArray("messages");
                if (msgs == null || msgs.length() == 0) continue;
                long lastMyTs = 0;
                for (int j = 0; j < msgs.length(); j++) {
                    JSONObject m = msgs.getJSONObject(j);
                    if (m.optLong("sender_uid") == myUid) lastMyTs = Math.max(lastMyTs, m.optLong("timestamp"));
                }
                JSONObject acct = s.optJSONObject("account_info");
                String sname = acct != null ? acct.optString("name", "UID " + tid) : ("UID " + tid);
                String sface = acct != null ? BiliClient.normalizePic(acct.optString("pic_url", "")) : "";

                for (JSONObject rule : active) {
                    boolean isBase = !rule.optBoolean("baseline_done", false);
                    for (int j = 0; j < msgs.length(); j++) {
                        JSONObject m = msgs.getJSONObject(j);
                        long suid = m.optLong("sender_uid");
                        if (suid <= 0 || suid == myUid) continue;
                        String text = BiliClient.parsePmContent(m.optInt("msg_type", 1), m.optString("content", ""));
                        if (!matchesRuleQuick(rule, tid, text, m.optLong("timestamp"), lastMyTs, s.optInt("is_follow", -1))) continue;

                        String mkey = String.valueOf(m.optLong("msg_key", m.optLong("msg_seqno")));
                        String fp = "pm:" + rule.optString("id") + ":" + tid + ":" + mkey;
                        ContentValues cv = new ContentValues();
                        cv.put("rule_id", rule.optString("id"));
                        cv.put("fingerprint", fp);
                        cv.put("talker_id", tid);
                        cv.put("sender_uid", suid);
                        cv.put("sender_name", sname);
                        cv.put("sender_face", sface);
                        cv.put("content", text);
                        cv.put("matched_reasons_json", "[\"命中私信规则\"]");
                        cv.put("is_baseline", isBase ? 1 : 0);
                        cv.put("is_read", isBase ? 1 : 0);
                        cv.put("notify_status", isBase ? "baseline" : (rule.optBoolean("muted") ? "muted" : "sent"));
                        cv.put("jump_url", "https://message.bilibili.com/#/whisper/mid" + tid);
                        cv.put("source_ts", m.optLong("timestamp", now));
                        cv.put("created_at", now);
                        long rowId = db.getWritableDatabase().insertWithOnConflict("pm_messages", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
                        if (rowId > 0 && !isBase) {
                            newMatches++;
                            if (!rule.optBoolean("muted")) {
                                notifier.notifyPmMatch(rule.optString("id"), sname, text, "https://message.bilibili.com/#/whisper/mid" + tid);
                            }
                        }
                    }
                }
            }
        }
        for (JSONObject rule : active) {
            ContentValues up = new ContentValues();
            up.put("baseline_done", 1);
            up.put("last_checked_at", now);
            db.getWritableDatabase().update("pm_rules", up, "id = ?", new String[]{rule.optString("id")});
        }
        out.put("ok", true);
        out.put("new_matches", newMatches);
        return out;
    }

    private boolean matchesRuleQuick(JSONObject rule, long tid, String text, long msgTs, long lastMyTs, int isFollow) {
        JSONArray tuids = rule.optJSONArray("target_uids");
        if ("person".equals(rule.optString("mode")) || "specific".equals(rule.optString("relation_scope"))) {
            boolean found = false;
            if (tuids != null) {
                for (int i = 0; i < tuids.length(); i++) if (tuids.optLong(i) == tid) found = true;
            }
            if (!found) return false;
        } else if ("stranger".equals(rule.optString("relation_scope")) && isFollow == 1) {
            return false;
        } else if ("following".equals(rule.optString("relation_scope")) && isFollow == 0) {
            return false;
        }
        if (rule.optBoolean("only_after_my_msg") && (lastMyTs <= 0 || msgTs < lastMyTs)) return false;
        String low = text.toLowerCase(Locale.ROOT);
        for (String bad : CluesExtractor.splitWords(rule.optString("exclude_keywords", ""))) {
            if (low.contains(bad.toLowerCase(Locale.ROOT))) return false;
        }
        List<String> kws = CluesExtractor.splitWords(rule.optString("keywords", ""));
        if (!kws.isEmpty()) {
            boolean hit = false;
            for (String kw : kws) if (low.contains(kw.toLowerCase(Locale.ROOT))) { hit = true; break; }
            if (!hit && !(rule.optBoolean("require_links") && CluesExtractor.extract(text, kws, null, false).optBoolean("has_direct_resource"))) {
                return false;
            }
        }
        return true;
    }

    private boolean insertSig(String targetKey, String fp, String channel, boolean isBase,
                              String author, long mid, boolean isUp, String title, String content,
                              String diffBefore, String diffAfter, JSONObject clues, JSONArray images,
                              String jumpUrl, long sourceTs) {
        ContentValues cv = new ContentValues();
        cv.put("target_key", targetKey);
        cv.put("fingerprint", fp);
        cv.put("channel", channel);
        cv.put("priority", isUp ? "high" : "medium");
        cv.put("is_baseline", isBase ? 1 : 0);
        cv.put("is_read", isBase ? 1 : 0);
        cv.put("notify_status", isBase ? "baseline" : "sent");
        cv.put("author_name", author);
        cv.put("author_mid", mid);
        cv.put("is_up", isUp ? 1 : 0);
        cv.put("title", title);
        cv.put("content", content);
        cv.put("diff_before", diffBefore);
        cv.put("diff_after", diffAfter);
        cv.put("clues_json", clues != null ? clues.toString() : "{}");
        cv.put("images_json", images != null ? images.toString() : "[]");
        cv.put("jump_url", jumpUrl);
        cv.put("source_ts", sourceTs);
        cv.put("created_at", PerchDb.nowTs());
        return db.insertSignalIfNew(cv) > 0;
    }

    private static JSONArray extractPics(JSONObject reply) {
        JSONArray out = new JSONArray();
        JSONObject content = reply.optJSONObject("content");
        JSONArray pics = content != null ? content.optJSONArray("pictures") : null;
        if (pics != null) {
            for (int i = 0; i < Math.min(4, pics.length()); i++) {
                JSONObject po = pics.optJSONObject(i);
                String s = po != null ? BiliClient.normalizePic(po.optString("img_src", "")) : "";
                if (!s.isEmpty()) out.put(s);
            }
        }
        return out;
    }

    private static List<String> extractJumpUrls(JSONObject reply) {
        List<String> out = new ArrayList<>();
        JSONObject content = reply.optJSONObject("content");
        JSONObject jump = content != null ? content.optJSONObject("jump_url") : null;
        if (jump != null) {
            JSONArray names = jump.names();
            if (names != null) {
                for (int i = 0; i < names.length(); i++) {
                    String k = names.optString(i);
                    JSONObject v = jump.optJSONObject(k);
                    String u = v != null ? v.optString("pc_url", k) : k;
                    if (u.startsWith("http")) out.add(u);
                }
            }
        }
        return out;
    }
}
