package com.example.niftylive;

import android.app.*;
import android.content.*;
import android.media.AudioManager;
import android.media.ToneGenerator;
import android.os.*;
import androidx.core.app.NotificationCompat;
import java.io.OutputStream;
import java.net.HttpURLConnection;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.Executors;
import java.util.concurrent.ScheduledExecutorService;
import java.util.concurrent.TimeUnit;
import org.json.JSONObject;

/** Keeps the embedded Python market stream and alarm evaluator alive without a WebView. */
public class LiveMonitorService extends Service {
    private static final String CHANNEL = "nifty_live_monitor";
    private static final String ALARM_CHANNEL = "nifty_alarm";
    private static final String ACTION_STOP_ALARM = "com.example.niftylive.STOP_ALARM";
    private static final int FOREGROUND_ID = 7001;
    private static final int ALARM_ID = 7002;
    private static ToneGenerator tone;
    private static Handler toneHandler;
    private static Runnable beeper;
    private ScheduledExecutorService monitor;
    private volatile String lastEventKey = "";
    private volatile boolean wasAlarmActive;
    private PowerManager.WakeLock wakeLock;

    @Override public void onCreate() {
        super.onCreate();
        createChannels();
        lastEventKey = getSharedPreferences("nifty_settings", MODE_PRIVATE).getString("last_alarm_event_key", "");
        PowerManager pm = (PowerManager) getSystemService(POWER_SERVICE);
        wakeLock = pm.newWakeLock(PowerManager.PARTIAL_WAKE_LOCK, "NiftyLive:MarketMonitor");
        wakeLock.setReferenceCounted(false);
        try { wakeLock.acquire(); } catch (Exception ignored) { }
    }

    @Override public int onStartCommand(Intent intent, int flags, int startId) {
        Notification n = new NotificationCompat.Builder(this, CHANNEL)
            .setSmallIcon(android.R.drawable.ic_dialog_info)
            .setContentTitle("NIFTY Live Monitor")
            .setContentText("Background market stream and alarms are active")
            .setOngoing(true).build();
        startForeground(FOREGROUND_ID, n);
        new Thread(() -> {
            String result = PythonBackend.start(this, PythonBackend.readStoredToken(this));
            android.util.Log.i("NiftyMonitor", "Embedded engine: " + result);
        }, "NiftyServiceBackend").start();
        startPolling();
        if (intent != null && ACTION_STOP_ALARM.equals(intent.getAction())) {
            getSharedPreferences("nifty_settings", MODE_PRIVATE)
                .edit().putBoolean("alarm_acked_from_notif", true).apply();
            acknowledgeAlarm(this);
        }
        return START_STICKY;
    }

    private void startPolling() {
        if (monitor != null) return;
        monitor = Executors.newSingleThreadScheduledExecutor(r -> {
            Thread t = new Thread(r, "NiftyAlarmMonitor"); t.setDaemon(true); return t;
        });
        monitor.scheduleWithFixedDelay(this::checkAlarmState, 1, 1, TimeUnit.SECONDS);
    }

    private void checkAlarmState() {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("http://127.0.0.1:50001/api/alarm-state").openConnection();
            c.setConnectTimeout(800); c.setReadTimeout(800); c.setRequestMethod("GET");
            if (c.getResponseCode() != 200) return;
            java.io.ByteArrayOutputStream buffer = new java.io.ByteArrayOutputStream();
            byte[] chunk = new byte[2048]; int count;
            while ((count = c.getInputStream().read(chunk)) != -1) buffer.write(chunk, 0, count);
            JSONObject state = new JSONObject(new String(buffer.toByteArray(), StandardCharsets.UTF_8));
            boolean active = state.optBoolean("active", false);
            if (!active) {
                if (wasAlarmActive) {
                    wasAlarmActive = false;
                    stopToneOnly();
                }
                return;
            }
            wasAlarmActive = true;
            JSONObject event = state.optJSONObject("event");
            if (event == null) return;
            long id = event.optLong("id", 0);
            String createdAt = event.optString("created_at", "");
            String eventKey = createdAt + "#" + id;
            if (id > 0 && !eventKey.equals(lastEventKey)) {
                lastEventKey = eventKey;
                getSharedPreferences("nifty_settings", MODE_PRIVATE).edit().putString("last_alarm_event_key", eventKey).apply();
                String message = event.optString("message", "NIFTY alarm triggered");
                showAlarmNotification(this, message);
            }
            boolean soundEnabled = getSharedPreferences("nifty_settings", MODE_PRIVATE).getBoolean("alarm_sound_enabled", true);
            boolean dashboardVisible = getSharedPreferences("nifty_settings", MODE_PRIVATE).getBoolean("dashboard_visible", false);
            if (!soundEnabled || dashboardVisible) stopToneOnly();
            else startToneLoop();
        } catch (Exception ignored) {
            // The backend may still be starting or Android may temporarily suspend networking.
        } finally { if (c != null) c.disconnect(); }
    }

    private static synchronized void startToneLoop() {
        if (tone != null) return;
        toneHandler = new Handler(Looper.getMainLooper());
        tone = new ToneGenerator(AudioManager.STREAM_ALARM, 90);
        beeper = new Runnable() {
            @Override public void run() {
                if (tone != null && toneHandler != null) {
                    try {
                        tone.startTone(ToneGenerator.TONE_CDMA_ALERT_CALL_GUARD, 300);
                    } catch (RuntimeException ignored) { }
                    toneHandler.postDelayed(this, 900);
                }
            }
        };
        toneHandler.post(beeper);
    }

    public static synchronized void startAlarm(Context context) {
        startToneLoop();
        showAlarmNotification(context, "NIFTY price alarm triggered");
    }

    public static synchronized void stopToneOnly() {
        if (toneHandler != null && beeper != null) toneHandler.removeCallbacks(beeper);
        toneHandler = null; beeper = null;
        if (tone != null) { tone.stopTone(); tone.release(); tone = null; }
    }

    public static synchronized void stopAlarm(Context context) {
        stopToneOnly();
        context.getSystemService(NotificationManager.class).cancel(ALARM_ID);
    }

    public static void acknowledgeAlarm(Context context) {
        stopAlarm(context);
        new Thread(() -> postAcknowledge(), "NiftyAlarmAck").start();
    }

    private static void postAcknowledge() {
        HttpURLConnection c = null;
        try {
            c = (HttpURLConnection) new URL("http://127.0.0.1:50001/api/alarm-ack").openConnection();
            c.setConnectTimeout(1000); c.setReadTimeout(1000); c.setRequestMethod("POST"); c.setDoOutput(true);
            c.setRequestProperty("Content-Type", "application/json");
            try (OutputStream out = c.getOutputStream()) { out.write("{}".getBytes(StandardCharsets.UTF_8)); }
            c.getResponseCode();
        } catch (Exception ignored) { } finally { if (c != null) c.disconnect(); }
    }

    public static void showAlarmNotification(Context context, String message) {
        Intent stop = new Intent(context, LiveMonitorService.class).setAction(ACTION_STOP_ALARM);
        PendingIntent stopPending = PendingIntent.getService(context, 7003, stop,
            PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE);
        Notification n = new NotificationCompat.Builder(context, ALARM_CHANNEL)
            .setSmallIcon(android.R.drawable.ic_dialog_alert)
            .setContentTitle("NIFTY Alert").setContentText(message)
            .setStyle(new NotificationCompat.BigTextStyle().bigText(message))
            .setPriority(NotificationCompat.PRIORITY_MAX).setCategory(NotificationCompat.CATEGORY_ALARM)
            .setOngoing(true).addAction(android.R.drawable.ic_media_pause, "Stop alarm", stopPending).build();
        context.getSystemService(NotificationManager.class).notify(ALARM_ID, n);
    }

    private void createChannels() {
        if (Build.VERSION.SDK_INT >= 26) {
            NotificationManager nm = getSystemService(NotificationManager.class);
            nm.createNotificationChannel(new NotificationChannel(CHANNEL, "NIFTY Live Monitor", NotificationManager.IMPORTANCE_LOW));
            nm.createNotificationChannel(new NotificationChannel(ALARM_CHANNEL, "NIFTY Alarms", NotificationManager.IMPORTANCE_HIGH));
        }
    }

    @Override public void onTaskRemoved(Intent rootIntent) {
        // The foreground service intentionally remains active when the task is swiped away.
        super.onTaskRemoved(rootIntent);
    }

    @Override public void onDestroy() {
        // Stop the repeating alarm tone and remove its main-thread callbacks before
        // the service is torn down, so ToneGenerator cannot outlive this service.
        stopToneOnly();
        if (monitor != null) { monitor.shutdownNow(); monitor = null; }
        if (wakeLock != null && wakeLock.isHeld()) wakeLock.release();
        super.onDestroy();
    }

    @Override public IBinder onBind(Intent intent) { return null; }
}
