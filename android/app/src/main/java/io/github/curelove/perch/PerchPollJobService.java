package io.github.curelove.perch;

import android.app.job.JobParameters;
import android.app.job.JobService;

/** Periodic background polling service (15-min JobScheduler cadence when network is connected). */
public final class PerchPollJobService extends JobService {
    private volatile Thread worker;

    @Override
    public boolean onStartJob(final JobParameters params) {
        worker = new Thread(() -> {
            try {
                PerchApp app = PerchApp.get();
                if (app != null && !app.db.getSettings().optBoolean("scheduler_paused", false)) {
                    app.scanner.syncEnabledFavFolders();
                    app.scanner.pollAllWatching();
                    if (app.bili.getLoggedInUid() > 0) {
                        app.scanner.pollPmRules("");
                    }
                }
            } catch (Exception ignored) {
            } finally {
                jobFinished(params, false);
            }
        }, "perch-bg-job");
        worker.start();
        return true;
    }

    @Override
    public boolean onStopJob(JobParameters params) {
        Thread w = worker;
        if (w != null) w.interrupt();
        return true;
    }
}
