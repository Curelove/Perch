package io.github.curelove.perch;

import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.content.Context;
import android.content.Intent;
import android.os.Build;
import java.util.concurrent.atomic.AtomicInteger;

/** Native Android NotificationChannel dispatcher for video updates and private message matches. */
public final class AndroidNotifier {
    public static final String CH_VIDEO = "perch_video_updates";
    public static final String CH_PM = "perch_pm_updates";
    private final Context ctx;
    private final NotificationManager nm;
    private final AtomicInteger nid = new AtomicInteger(1000);

    public AndroidNotifier(Context ctx) {
        this.ctx = ctx.getApplicationContext();
        this.nm = (NotificationManager) this.ctx.getSystemService(Context.NOTIFICATION_SERVICE);
        ensureChannels();
    }

    private void ensureChannels() {
        if (nm == null || Build.VERSION.SDK_INT < Build.VERSION_CODES.O) return;
        NotificationChannel chVid = new NotificationChannel(CH_VIDEO, "B 站蹲更提醒", NotificationManager.IMPORTANCE_HIGH);
        chVid.setDescription("蹲守的视频/动态有新置顶、简介修改或 UP 回复时提醒");
        NotificationChannel chPm = new NotificationChannel(CH_PM, "B 站私信提醒", NotificationManager.IMPORTANCE_HIGH);
        chPm.setDescription("收到符合筛选条件的 B 站私信或指定对象回复时提醒");
        nm.createNotificationChannel(chVid);
        nm.createNotificationChannel(chPm);
    }

    public void notifyVideoUpdate(String targetKey, String title, int count, String jumpUrl) {
        post(CH_VIDEO, "Perch · 蹲到 " + count + " 条新更新", "《" + title + "》有新动静，点此查看", targetKey, "", jumpUrl);
    }

    public void notifyPmMatch(String ruleId, String senderName, String content, String jumpUrl) {
        post(CH_PM, "私信 · " + senderName, content, "", ruleId, jumpUrl);
    }

    public void notifyTest() {
        post(CH_VIDEO, "Perch · 测试提醒", "安卓端本地通知通道已连通！点一下可直达 Perch。", "", "", "");
    }

    private void post(String channelId, String title, String body, String targetKey, String pmRuleId, String jumpUrl) {
        if (nm == null) return;
        try {
            Intent intent = new Intent(ctx, MainActivity.class);
            intent.addFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
            if (targetKey != null && !targetKey.isEmpty()) intent.putExtra("focus", targetKey);
            if (pmRuleId != null && !pmRuleId.isEmpty()) intent.putExtra("pm_rule", pmRuleId);
            if (jumpUrl != null && !jumpUrl.isEmpty()) intent.putExtra("jump_url", jumpUrl);
            int flags = PendingIntent.FLAG_UPDATE_CURRENT | (Build.VERSION.SDK_INT >= 23 ? PendingIntent.FLAG_IMMUTABLE : 0);
            PendingIntent pi = PendingIntent.getActivity(ctx, nid.incrementAndGet(), intent, flags);

            Notification.Builder b = Build.VERSION.SDK_INT >= 26
                    ? new Notification.Builder(ctx, channelId)
                    : new Notification.Builder(ctx);
            b.setSmallIcon(ctx.getApplicationInfo().icon)
                    .setContentTitle(title)
                    .setContentText(body)
                    .setStyle(new Notification.BigTextStyle().bigText(body))
                    .setAutoCancel(true)
                    .setContentIntent(pi);
            nm.notify(nid.incrementAndGet(), b.build());
        } catch (Exception ignored) {}
    }
}
