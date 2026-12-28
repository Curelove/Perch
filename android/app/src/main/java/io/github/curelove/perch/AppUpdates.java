package io.github.curelove.perch;

import android.content.*;
import android.content.pm.*;
import android.net.Uri;
import org.json.*;
import javax.net.ssl.HttpsURLConnection;
import java.io.*;
import java.net.URL;
import java.security.MessageDigest;
import java.util.Locale;

final class AppUpdates {
    private static final String API = "https://api.github.com/repos/Curelove/Perch/releases/latest";
    private static final String BASE = "https://github.com/Curelove/Perch/releases/download/v";
    private static final String SEMVER = "[0-9]{1,8}\\.[0-9]{1,8}\\.[0-9]{1,8}";
    private final Context app;
    private final SharedPreferences prefs;
    private final String current;
    private volatile MainActivity activity;

    AppUpdates(Context context) {
        app = context.getApplicationContext();
        prefs = app.getSharedPreferences("app-releases", Context.MODE_PRIVATE);
        try { current = app.getPackageManager().getPackageInfo(app.getPackageName(), 0).versionName; }
        catch (Exception ex) { throw new IllegalStateException(ex); }
    }

    void attach(MainActivity a) { activity = a; }
    void detach(MainActivity a) { if (a == activity) activity = null; }

    static boolean newer(String a, String b) {
        if (!a.matches(SEMVER) || !b.matches(SEMVER)) return false;
        String[] aa = a.split("\\."), bb = b.split("\\.");
        for (int i = 0; i < 3; i++) {
            int diff = Integer.parseInt(aa[i]) - Integer.parseInt(bb[i]);
            if (diff != 0) return diff > 0;
        }
        return false;
    }

    private static void fetch(String address, OutputStream out, int limit, MessageDigest digest) throws Exception {
        URL url = new URL(address);
        for (int i = 0; i < 5; i++) {
            String host = url.getHost().toLowerCase(Locale.US);
            if (!"https".equals(url.getProtocol()) || url.getUserInfo()!=null ||
                !(host.equals("api.github.com") || host.equals("github.com") ||
                  host.endsWith(".githubusercontent.com"))) throw new IOException();
            HttpsURLConnection c = (HttpsURLConnection)url.openConnection();
            c.setConnectTimeout(6500);
            c.setReadTimeout(12000);
            c.setInstanceFollowRedirects(false);
            c.setUseCaches(false);
            c.setRequestProperty("User-Agent","Perch-Android");
            try {
                int status = c.getResponseCode();
                if (status >= 300 && status < 400) {
                    url = new URL(url, c.getHeaderField("Location"));
                    continue;
                }
                if (status != 200) throw new IOException();
                try (InputStream in = c.getInputStream()) {
                    byte[] buf = new byte[32768];
                    int count;
                    while ((count = in.read(buf)) != -1) {
                        if ((limit -= count) < 0) throw new IOException();
                        if (digest != null) digest.update(buf,0,count);
                        out.write(buf,0,count);
                    }
                }
                return;
            } finally { c.disconnect(); }
        }
        throw new IOException();
    }

    private static JSONObject latest() throws Exception {
        ByteArrayOutputStream out = new ByteArrayOutputStream();
        try { fetch(API, out, 2000000, null); }
        catch (IOException unavailable) {
            out.reset();
            fetch("https://github.com/Curelove/Perch/releases/latest/download/SHA256SUMS.txt",out,8192,null);
            java.util.regex.Matcher match = java.util.regex.Pattern.compile(
                    "(?m)^([0-9a-f]{64})[ \\t]+Perch-android-v("+SEMVER+")\\.apk\\r?$").matcher(out.toString("UTF-8"));
            if (!match.find()) throw new IOException();
            String digest = match.group(1), v = match.group(2);
            if (match.find()) throw new IOException();
            return new JSONObject().put("version",v).put("digest",digest).put("size",-1)
                    .put("url",BASE+v+"/Perch-android-v"+v+".apk");
        }
        JSONObject r = new JSONObject(out.toString("UTF-8"));
        String tag = r.getString("tag_name");
        if (r.getBoolean("draft") || r.getBoolean("prerelease") || !tag.matches("v"+SEMVER)) throw new IOException();
        String version = tag.substring(1);
        String name = "Perch-android-" + tag + ".apk";
        JSONArray assets = r.getJSONArray("assets");
        for (int i=0; i<assets.length(); i++) {
            JSONObject a = assets.getJSONObject(i);
            String url = BASE + version + "/" + name;
            if (name.equals(a.getString("name")) && url.equals(a.getString("browser_download_url"))
                    && a.optString("digest").matches("sha256:[a-f0-9]{64}"))
                return new JSONObject().put("version",version).put("url",url)
                        .put("digest",a.getString("digest").substring(7)).put("size",a.getLong("size"));
        }
        throw new IOException();
    }

    synchronized JSONObject handle(JSONObject request) throws Exception {
        String action = request.optString("action");
        boolean off = prefs.getBoolean("off",false);
        String ignored = prefs.getString("ignored","");
        String version = prefs.getString("latest","");
        String expected = request.optString("version","");
        long now = System.currentTimeMillis(), age = now - prefs.getLong("at",0);
        String error = prefs.getString("error","");
        String note = "";
        if ("off".equals(action)) off = true;
        else if ("on".equals(action)) { off = false; ignored = ""; }
        else if ("ignore".equals(action) && !off && newer(version,current) && expected.equals(version)) ignored = version;
        else if (!"check".equals(action) && !"auto".equals(action) && !"install".equals(action)
                 && !"status".equals(action)) throw new IllegalArgumentException("版本已变化，请重新检查");
        if (!prefs.edit().putBoolean("off",off).putString("ignored",ignored).commit()) throw new IOException();
        boolean manual = "check".equals(action) || "on".equals(action);
        boolean install = "install".equals(action);
        boolean due = age < 0 || age >= (error.isEmpty() ? 21600000L : 900000L);
        if (off && install) throw new IllegalArgumentException("请先重新开启软件更新");
        if (!off && (manual || install || ("auto".equals(action) && due))) {
            JSONObject release = null;
            try { release = latest(); version = release.getString("version"); error = ""; }
            catch (Exception e) { error = "暂时无法从 GitHub 获取正式版，请稍后重试。"; }
            prefs.edit().putString("latest",version).putLong("at",now).putString("error",error).commit();
            if (install && release != null) {
                if (!expected.equals(version) || !newer(version,current)) note = "版本已变化，请确认后再更新。";
                else note = install(release);
            }
        }
        return new JSONObject().put("ok",true).put("current",current).put("latest",version)
                .put("newer",newer(version,current)).put("ignored",version.equals(ignored))
                .put("off",off).put("error",error).put("note",note).put("android",true);
    }

    @SuppressWarnings("deprecation")
    private String install(JSONObject release) throws Exception {
        File apk = UpdateProvider.file(app);
        MessageDigest md = MessageDigest.getInstance("SHA-256");
        try (FileOutputStream out = new FileOutputStream(apk)) {
            fetch(release.getString("url"), out, 128 * 1024 * 1024, md);
        } catch (Exception e) { apk.delete(); return "下载中断，原应用未改动，请重试。"; }
        StringBuilder hex = new StringBuilder();
        for (byte b : md.digest()) hex.append(String.format(Locale.US,"%02x",b & 255));
        PackageManager pm = app.getPackageManager();
        PackageInfo me = pm.getPackageInfo(app.getPackageName(), PackageManager.GET_SIGNATURES);
        PackageInfo next = pm.getPackageArchiveInfo(apk.getAbsolutePath(), PackageManager.GET_SIGNATURES);
        if ((release.getLong("size") >= 0 && apk.length()!=release.getLong("size")) || !hex.toString().equals(release.getString("digest"))
                || next==null || !me.packageName.equals(next.packageName) || next.versionCode<=me.versionCode
                || !release.getString("version").equals(next.versionName) || me.signatures==null
                || me.signatures.length==0 || !java.util.Arrays.equals(me.signatures,next.signatures)) {
            apk.delete(); return "安装包校验未通过，已取消更新。";
        }
        MainActivity a = activity;
        if (a == null || a.isFinishing()) return "请返回 Perch 后再试。";
        a.runOnUiThread(a::requestInstall);
        return "已验证安装包，请在系统页面确认安装。";
    }
}
