package io.github.curelove.perch;

import org.json.JSONArray;
import org.json.JSONObject;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/** Clues & link extractor ported 1:1 from perch/clues.py (including anti-censor obfuscated links). */
public final class CluesExtractor {
    public static final String DEFAULT_PRESET_ID = "dev_tools";

    public static final Map<String, JSONObject> PRESETS = new LinkedHashMap<>();
    static {
        addPreset("dev_tools", "工具与开源资源", "蹲开源项目、网盘分享、代码仓库与教程附件",
                "开源, github, 仓库, 链接, 地址, 代码, 源码, 发布, 放出, 已放, 网盘, 夸克, 百度, 阿里, 提取码, 下载, 补发, 更新, 置顶, 简介, 插件, 脚本, 整理好, 做好了");
        addPreset("anime_fan", "番剧 / 二创 / 配布", "蹲模型配布、曲包、工程文件、分P与后续更新",
                "配布, 链接, 网盘, 百度, 夸克, 提取码, 密码, 借物表, 工程, 模组, 补档, 置顶, 简介, 后续, 下期, 更新, 做好了, 放评论区");
        addPreset("tutorial", "课程 / 资料 / 笔记", "蹲课件、思维导图、源码包、PDF 与勘误补充",
                "课件, 资料, 笔记, 源码, 网盘, 提取码, 链接, 置顶, 简介, 勘误, 补充, 评论区, 下载, 文档, 模板");
        addPreset("general", "通用蹲更", "只按最通用的放链接/更新词判断，适合任意题材",
                "链接, 置顶, 简介, 网盘, 提取码, 更新, 补发, 放出, 整理好, 发出来了");
    }

    private static void addPreset(String id, String name, String desc, String kws) {
        try {
            JSONObject o = new JSONObject();
            o.put("id", id);
            o.put("name", name);
            o.put("desc", desc);
            JSONArray arr = new JSONArray();
            for (String k : splitWords(kws)) arr.put(k);
            o.put("keywords", arr);
            PRESETS.put(id, o);
        } catch (Exception ignored) {}
    }

    private static final Pattern GITHUB_RE = Pattern.compile("https?://(?:www\\.)?github\\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[^\\s<>\"'\\)）\\]】]*)?", Pattern.CASE_INSENSITIVE);
    private static final Pattern GITEE_RE = Pattern.compile("https?://(?:www\\.)?gitee\\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[^\\s<>\"'\\)）\\]】]*)?", Pattern.CASE_INSENSITIVE);
    private static final Pattern HF_RE = Pattern.compile("https?://huggingface\\.co/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)?(?:/[^\\s<>\"'\\)）\\]】]*)?", Pattern.CASE_INSENSITIVE);
    private static final Pattern NETDISK_RE = Pattern.compile("https?://(?:pan\\.baidu\\.com|pan\\.quark\\.cn|www\\.alipan\\.com|www\\.aliyundrive\\.com|www\\.123pan\\.com|www\\.123684\\.com|www\\.123865\\.com|[a-z0-9-]+\\.lanzou[a-z]\\.com)/[^\\s<>\"'\\)）\\]】]+", Pattern.CASE_INSENSITIVE);
    private static final Pattern GENERIC_URL_RE = Pattern.compile("https?://[A-Za-z0-9.-]+\\.[A-Za-z]{2,}(?:/[^\\s<>\"'\\)）\\]】]*)?", Pattern.CASE_INSENSITIVE);
    private static final Pattern OBF_GH_RE = Pattern.compile("github\\s*(?:\\.|点|dot)\\s*com\\s*/\\s*([A-Za-z0-9_.-]{2,40})\\s*/\\s*([A-Za-z0-9_.-]{2,80})", Pattern.CASE_INSENSITIVE);
    private static final Pattern OBF_QUARK_RE = Pattern.compile("pan\\s*(?:\\.|点)\\s*quark\\s*(?:\\.|点)\\s*cn\\s*/\\s*s\\s*/\\s*([A-Za-z0-9]{8,20})", Pattern.CASE_INSENSITIVE);
    private static final Pattern OBF_BAIDU_RE = Pattern.compile("pan\\s*(?:\\.|点)\\s*baidu\\s*(?:\\.|点)\\s*com\\s*/\\s*s\\s*/\\s*([A-Za-z0-9_-]{8,30})", Pattern.CASE_INSENSITIVE);
    private static final Pattern CODE_RE = Pattern.compile("(?:提取码|密码|访问码|口令|code)\\s*[:：=为是]?\\s*([A-Za-z0-9]{4,8})", Pattern.CASE_INSENSITIVE);
    private static final Pattern CONTACT_RE = Pattern.compile("(?:(?:QQ|Q群|交流群|粉丝群|群号|加我|联系我|扣扣|微信号?|vx|wx)\\s*[:：号是]?\\s*([1-9][0-9]{5,11}))", Pattern.CASE_INSENSITIVE);

    public static List<String> splitWords(String raw) {
        List<String> out = new ArrayList<>();
        if (raw == null || raw.trim().isEmpty()) return out;
        for (String p : raw.replace('，', ',').replace('\n', ',').split(",")) {
            String s = p.trim();
            if (!s.isEmpty()) out.add(s);
        }
        return out;
    }

    private static String cleanUrl(String u) {
        if (u == null) return "";
        return u.trim().replaceAll("[,.;:!?)）\\]】\"']+$", "");
    }

    public static JSONObject extract(String rawText, List<String> keywords, List<String> extraUrls, boolean hasImages) {
        String text = rawText == null ? "" : rawText;
        StringBuilder blobSb = new StringBuilder(text);
        if (extraUrls != null) {
            for (String u : extraUrls) blobSb.append('\n').append(u);
        }
        String blob = blobSb.toString();

        Set<String> seen = new LinkedHashSet<>();
        List<String> gh = new ArrayList<>(), gitee = new ArrayList<>(), hf = new ArrayList<>(), nd = new ArrayList<>(), other = new ArrayList<>();
        collect(GITHUB_RE, blob, seen, gh);
        collect(GITEE_RE, blob, seen, gitee);
        collect(HF_RE, blob, seen, hf);
        collect(NETDISK_RE, blob, seen, nd);

        Matcher m = OBF_GH_RE.matcher(text);
        while (m.find()) addUnique("https://github.com/" + m.group(1) + "/" + m.group(2), seen, gh);
        m = OBF_QUARK_RE.matcher(text);
        while (m.find()) addUnique("https://pan.quark.cn/s/" + m.group(1), seen, nd);
        m = OBF_BAIDU_RE.matcher(text);
        while (m.find()) addUnique("https://pan.baidu.com/s/" + m.group(1), seen, nd);

        Matcher mg = GENERIC_URL_RE.matcher(blob);
        while (mg.find()) {
            String cu = cleanUrl(mg.group());
            String low = cu.toLowerCase(Locale.ROOT);
            if (seen.contains(cu) || low.contains("hdslb.com/bfs/emote") || low.contains("search.bilibili.com/all?keyword=")) continue;
            addUnique(cu, seen, other);
        }

        List<String> codes = findGroups(CODE_RE, blob);
        List<String> contacts = findGroups(CONTACT_RE, blob);
        List<String> matchedKw = new ArrayList<>();
        String lowBlob = blob.toLowerCase(Locale.ROOT);
        if (keywords != null) {
            for (String kw : keywords) {
                if (kw != null && !kw.isEmpty() && lowBlob.contains(kw.toLowerCase(Locale.ROOT)) && !matchedKw.contains(kw)) {
                    matchedKw.add(kw);
                }
            }
        }

        boolean hasDirect = !gh.isEmpty() || !gitee.isEmpty() || !hf.isEmpty() || !nd.isEmpty() || !other.isEmpty() || !codes.isEmpty();
        boolean hasHint = hasDirect || !contacts.isEmpty() || !matchedKw.isEmpty() || hasImages;

        JSONObject o = new JSONObject();
        try {
            o.put("github_urls", new JSONArray(gh));
            o.put("gitee_urls", new JSONArray(gitee));
            o.put("hf_urls", new JSONArray(hf));
            o.put("netdisk_urls", new JSONArray(nd));
            o.put("other_urls", new JSONArray(other));
            o.put("shorthand_repos", new JSONArray());
            o.put("extract_codes", new JSONArray(codes));
            o.put("contacts", new JSONArray(contacts));
            o.put("matched_keywords", new JSONArray(matchedKw));
            o.put("has_direct_resource", hasDirect);
            o.put("has_actionable_hint", hasHint);
        } catch (Exception ignored) {}
        return o;
    }

    public static JSONArray flattenResources(JSONObject clues) {
        JSONArray out = new JSONArray();
        if (clues == null) return out;
        addRes(out, clues.optJSONArray("github_urls"), "github", "GitHub", true);
        addRes(out, clues.optJSONArray("gitee_urls"), "gitee", "Gitee", true);
        addRes(out, clues.optJSONArray("hf_urls"), "hf", "HuggingFace", true);
        addRes(out, clues.optJSONArray("netdisk_urls"), "netdisk", "网盘", true);
        addRes(out, clues.optJSONArray("other_urls"), "link", "链接", true);
        addRes(out, clues.optJSONArray("extract_codes"), "code", "提取码", false);
        addRes(out, clues.optJSONArray("contacts"), "contact", "联系方式", false);
        return out;
    }

    private static void addRes(JSONArray out, JSONArray arr, String kind, String label, boolean isUrl) {
        if (arr == null) return;
        for (int i = 0; i < arr.length(); i++) {
            String v = arr.optString(i, "");
            if (v.isEmpty()) continue;
            try {
                JSONObject it = new JSONObject();
                it.put("kind", kind);
                it.put("label", label);
                it.put("value", v);
                it.put("url", isUrl ? v : "");
                out.put(it);
            } catch (Exception ignored) {}
        }
    }

    private static void collect(Pattern p, String blob, Set<String> seen, List<String> target) {
        Matcher m = p.matcher(blob);
        while (m.find()) addUnique(cleanUrl(m.group()), seen, target);
    }

    private static void addUnique(String u, Set<String> seen, List<String> target) {
        if (u != null && !u.isEmpty() && seen.add(u)) target.add(u);
    }

    private static List<String> findGroups(Pattern p, String blob) {
        Set<String> s = new LinkedHashSet<>();
        Matcher m = p.matcher(blob);
        while (m.find()) {
            String g = m.group(1);
            if (g != null && !g.trim().isEmpty()) s.add(g.trim());
        }
        return new ArrayList<>(s);
    }
}
