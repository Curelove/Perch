package io.github.curelove.perch;

import android.Manifest;
import android.app.Activity;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.view.View;
import android.view.Window;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.FrameLayout;
import android.widget.Toast;
import org.json.JSONObject;
import java.net.URLEncoder;

public final class MainActivity extends Activity {
    private WebView webView;
    private int serverPort = 0;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);

        Window win = getWindow();
        win.setStatusBarColor(Color.parseColor("#F5F0E7"));
        if (Build.VERSION.SDK_INT >= 23) {
            win.getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR);
        }

        if (Build.VERSION.SDK_INT >= 33) {
            if (checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS) != PackageManager.PERMISSION_GRANTED) {
                requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, 101);
            }
        }

        PerchApp app = PerchApp.get();
        try {
            serverPort = app.httpServer.start();
            app.httpServer.updates.attach(this);
        } catch (Exception e) {
            Toast.makeText(this, "本地服务启动失败：" + e.getMessage(), Toast.LENGTH_LONG).show();
            finish();
            return;
        }

        FrameLayout root = new FrameLayout(this);
        root.setBackgroundColor(Color.parseColor("#F5F0E7"));
        root.setFitsSystemWindows(true);

        webView = new WebView(this);
        webView.setBackgroundColor(Color.parseColor("#F5F0E7"));
        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        ws.setBuiltInZoomControls(false);
        ws.setDisplayZoomControls(false);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);

        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                String host = uri.getHost() != null ? uri.getHost() : "";
                if ("127.0.0.1".equals(host) || "localhost".equals(host)) return false;
                try {
                    startActivity(new Intent(Intent.ACTION_VIEW, uri));
                } catch (Exception ignored) {}
                return true;
            }
        });

        root.addView(webView, new FrameLayout.LayoutParams(
                FrameLayout.LayoutParams.MATCH_PARENT, FrameLayout.LayoutParams.MATCH_PARENT));
        setContentView(root);

        handleIntent(getIntent(), true);
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        handleIntent(intent, false);
    }

    private void handleIntent(Intent intent, boolean initialLoad) {
        String base = "http://127.0.0.1:" + serverPort + "/";
        if (intent != null && Intent.ACTION_SEND.equals(intent.getAction()) && "text/plain".equals(intent.getType())) {
            String shared = intent.getStringExtra(Intent.EXTRA_TEXT);
            if (shared != null && !shared.trim().isEmpty()) {
                if (initialLoad) webView.loadUrl(base);
                Toast.makeText(this, "正在添加分享的 B 站链接到 Perch…", Toast.LENGTH_SHORT).show();
                new Thread(() -> {
                    try {
                        JSONObject res = PerchApp.get().scanner.addTarget(shared, "");
                        String tk = res.optString("target_key", "");
                        String title = res.optJSONObject("target") != null ? res.optJSONObject("target").optString("title", tk) : tk;
                        runOnUiThread(() -> {
                            Toast.makeText(MainActivity.this, "已开蹲：" + title, Toast.LENGTH_SHORT).show();
                            try {
                                webView.loadUrl(base + "?focus=" + URLEncoder.encode(tk, "UTF-8"));
                            } catch (Exception e) {
                                webView.reload();
                            }
                        });
                    } catch (Exception e) {
                        runOnUiThread(() -> Toast.makeText(MainActivity.this, "添加失败：" + e.getMessage(), Toast.LENGTH_LONG).show());
                    }
                }).start();
                return;
            }
        }

        if (intent != null) {
            String focus = intent.getStringExtra("focus");
            String pmRule = intent.getStringExtra("pm_rule");
            try {
                if (pmRule != null && !pmRule.isEmpty()) {
                    webView.loadUrl(base + "?tab=pm&pm_rule=" + URLEncoder.encode(pmRule, "UTF-8"));
                    return;
                }
                if (focus != null && !focus.isEmpty()) {
                    webView.loadUrl(base + "?focus=" + URLEncoder.encode(focus, "UTF-8"));
                    return;
                }
            } catch (Exception ignored) {}
        }
        if (initialLoad) webView.loadUrl(base);
    }

    private boolean pendingInstall;

    void requestInstall() {
        try {
            if (!getPackageManager().canRequestPackageInstalls()) {
                pendingInstall = true;
                startActivityForResult(new Intent(android.provider.Settings.ACTION_MANAGE_UNKNOWN_APP_SOURCES,
                        Uri.parse("package:" + getPackageName())), 102);
                return;
            }
            startActivity(new Intent(Intent.ACTION_VIEW).setDataAndType(UpdateProvider.URI,UpdateProvider.MIME)
                    .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION));
        } catch (Exception e) {
            pendingInstall = false;
            Toast.makeText(this,"无法打开系统安装器，请从 GitHub 下载。",Toast.LENGTH_LONG).show();
        }
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        super.onActivityResult(code,result,data);
        if (code==102 && pendingInstall) {
            pendingInstall=false;
            if (getPackageManager().canRequestPackageInstalls()) requestInstall();
            else Toast.makeText(this,"已取消安装，当前版本仍可使用。",Toast.LENGTH_SHORT).show();
        }
    }

    @Override protected void onDestroy() {
        PerchApp.get().httpServer.updates.detach(this);
        super.onDestroy();
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }
}
