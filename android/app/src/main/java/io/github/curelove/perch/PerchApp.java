package io.github.curelove.perch;

import android.app.Application;
import android.app.job.JobInfo;
import android.app.job.JobScheduler;
import android.content.ComponentName;
import android.content.Context;

public final class PerchApp extends Application {
    private static PerchApp instance;
    public PerchDb db;
    public BiliClient bili;
    public AndroidNotifier notifier;
    public ScannerEngine scanner;
    public LocalHttpServer httpServer;

    public static PerchApp get() { return instance; }

    @Override
    public void onCreate() {
        super.onCreate();
        instance = this;
        db = new PerchDb(this);
        bili = new BiliClient(this);
        notifier = new AndroidNotifier(this);
        scanner = new ScannerEngine(db, bili, notifier);
        httpServer = new LocalHttpServer(this, db, bili, scanner, notifier);
        try {
            httpServer.start();
        } catch (Exception ignored) {}
        scheduleBackgroundPoll(this);
    }

    public static void scheduleBackgroundPoll(Context ctx) {
        try {
            JobScheduler js = (JobScheduler) ctx.getSystemService(Context.JOB_SCHEDULER_SERVICE);
            if (js == null) return;
            ComponentName cn = new ComponentName(ctx, PerchPollJobService.class);
            JobInfo info = new JobInfo.Builder(2001, cn)
                    .setRequiredNetworkType(JobInfo.NETWORK_TYPE_ANY)
                    .setPeriodic(15 * 60 * 1000L)
                    .setPersisted(true)
                    .build();
            js.schedule(info);
        } catch (Exception ignored) {}
    }
}
