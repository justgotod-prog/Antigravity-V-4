
package com.example.niftylive;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Color;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.view.Gravity;
import android.webkit.JavascriptInterface;
import android.webkit.WebChromeClient;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.LinearLayout;
import android.widget.Toast;

import androidx.core.app.ActivityCompat;
import androidx.core.content.ContextCompat;

public class MainActivity extends Activity {

    private WebView webView;
    private boolean screenOn = true;
    private boolean alarmSoundOn = true;

    @Override
    public void onCreate(Bundle state) {
        super.onCreate(state);

        LinearLayout root = new LinearLayout(this);
        root.setOrientation(LinearLayout.VERTICAL);
        root.setBackgroundColor(Color.rgb(15, 23, 42));

        // Top controls
        LinearLayout controls = new LinearLayout(this);
        controls.setOrientation(LinearLayout.HORIZONTAL);
        controls.setGravity(Gravity.CENTER_VERTICAL);
        controls.setPadding(4, 2, 4, 2);

        Button token = button("Upstox Token");
        controls.addView(token);
        token.setOnClickListener(v -> showTokenDialog());

        Button screen = button("Screen: ON");
        controls.addView(screen);

        screen.setOnClickListener(v -> {
            screenOn = !screenOn;
            getWindow().getDecorView().setKeepScreenOn(screenOn);
            screen.setText("Screen: " + (screenOn ? "ON" : "OFF"));
        });

        alarmSoundOn = getSharedPreferences(
                "nifty_settings",
                MODE_PRIVATE
        ).getBoolean("alarm_sound_enabled", true);

        Button sound = button(
                "Alarm Sound: " + (alarmSoundOn ? "ON" : "OFF")
        );
        controls.addView(sound);

        sound.setOnClickListener(v -> {
            alarmSoundOn = !alarmSoundOn;

            getSharedPreferences("nifty_settings", MODE_PRIVATE)
                    .edit()
                    .putBoolean("alarm_sound_enabled", alarmSoundOn)
                    .apply();

            sound.setText(
                    "Alarm Sound: " + (alarmSoundOn ? "ON" : "OFF")
            );

            if (!alarmSoundOn) {
                LiveMonitorService.stopToneOnly();
            }

            if (webView != null) {
                webView.evaluateJavascript(
                        "if(window.setAlarmSoundMuted)window.setAlarmSoundMuted("
                                + (!alarmSoundOn) + ");",
                        null
                );
            }
        });

        root.addView(controls);

        // WebView
        webView = new WebView(this);
        webView.setBackgroundColor(Color.rgb(15, 23, 42));
        webView.setVisibility(WebView.INVISIBLE);

        WebSettings ws = webView.getSettings();
        ws.setJavaScriptEnabled(true);
        ws.setDomStorageEnabled(true);
        ws.setDatabaseEnabled(true);
        // The dashboard is served from the trusted loopback Flask origin.
        // It does not need file://, content://, or mixed HTTP/HTTPS access.
        ws.setAllowFileAccess(false);
        ws.setAllowContentAccess(false);
        ws.setAllowFileAccessFromFileURLs(false);
        ws.setAllowUniversalAccessFromFileURLs(false);
        ws.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        ws.setJavaScriptCanOpenWindowsAutomatically(false);
        ws.setSupportMultipleWindows(false);
        ws.setMediaPlaybackRequiresUserGesture(false);

        webView.setWebChromeClient(new WebChromeClient());

        webView.setWebViewClient(new WebViewClient() {

            private boolean isTrustedLocalUrl(String value) {
                try {
                    Uri uri = Uri.parse(value);
                    return "http".equalsIgnoreCase(uri.getScheme())
                            && "127.0.0.1".equalsIgnoreCase(uri.getHost())
                            && uri.getPort() == 50001;
                } catch (Exception ignored) {
                    return false;
                }
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, String url) {
                // Never let a page outside the local backend origin load while
                // AndroidBridge is attached to this WebView.
                return !isTrustedLocalUrl(url);
            }

            @Override
            public boolean shouldOverrideUrlLoading(WebView view, android.webkit.WebResourceRequest request) {
                if (request == null || request.getUrl() == null) return true;
                return !isTrustedLocalUrl(request.getUrl().toString());
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                view.evaluateJavascript(
                        "if(window.setAlarmSoundMuted)window.setAlarmSoundMuted("
                                + (!alarmSoundOn) + ");",
                        null
                );
            }
        });

        webView.addJavascriptInterface(
                new AndroidBridge(),
                "AndroidBridge"
        );

        root.addView(
                webView,
                new LinearLayout.LayoutParams(
                        LinearLayout.LayoutParams.MATCH_PARENT,
                        0,
                        1
                )
        );

        setContentView(root);
        getWindow().getDecorView().setKeepScreenOn(true);

        // Notification permission
        if (Build.VERSION.SDK_INT >= 33
                && checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                != PackageManager.PERMISSION_GRANTED) {

            ActivityCompat.requestPermissions(
                    this,
                    new String[]{
                            Manifest.permission.POST_NOTIFICATIONS
                    },
                    41
            );
        }

        // Start foreground monitoring service
        startMonitorService();

        // Start Python backend BEFORE loading WebView
        String tokenValue = SecureTokenStore.getToken(this);

        final String savedToken = tokenValue;

        new Thread(() -> {

            String startup;

            try {
                startup = PythonBackend.start(
                        MainActivity.this,
                        savedToken
                );

            } catch (Exception e) {
                startup = "error: " + e.getMessage();
            }

            final String result = startup;

            runOnUiThread(() -> {

                if (isFinishing() || isDestroyed()) {
                    return;
                }

                if (result == null || result.startsWith("error:")) {

                    Toast.makeText(
                            MainActivity.this,
                            "Local engine: "
                                    + (result == null
                                    ? "Unknown startup error"
                                    : result),
                            Toast.LENGTH_LONG
                    ).show();

                } else {

                    Toast.makeText(
                            MainActivity.this,
                            "Local engine started",
                            Toast.LENGTH_SHORT
                    ).show();
                }

                // Load dashboard after backend startup returns
                webView.setVisibility(WebView.VISIBLE);
                // Serve the dashboard from the embedded Flask backend. Loading it
                // from file:// gives the page a file origin, so fetch('/api/...')
                // cannot reliably reach the local AI and dashboard API endpoints.
                webView.loadUrl(
                        "http://127.0.0.1:50001/"
                );

                if (savedToken.isEmpty()) {
                    webView.postDelayed(
                            MainActivity.this::showTokenDialog,
                            1200
                    );
                }
            });

        }, "NiftyPythonStartup").start();
    }

    private Button button(String text) {
        Button b = new Button(this);
        b.setText(text);
        b.setTextSize(10);
        b.setAllCaps(false);
        return b;
    }

    private void showTokenDialog() {

        EditText input = new EditText(this);
        input.setSingleLine(true);
        input.setHint("Paste Upstox access token");

        input.setInputType(
                InputType.TYPE_CLASS_TEXT
                        | InputType.TYPE_TEXT_VARIATION_PASSWORD
        );

        input.setText(
                SecureTokenStore.getToken(this)
        );

        new AlertDialog.Builder(this)
                .setTitle("Upstox access token")
                .setMessage(
                        "Token is stored on this phone and passed only "
                                + "to the embedded local engine."
                )
                .setView(input)
                .setNegativeButton("Cancel", null)
                .setPositiveButton("Save", (d, which) -> {

                    String value = input.getText()
                            .toString()
                            .trim();

                    if (!SecureTokenStore.setToken(MainActivity.this, value)) {
                        Toast.makeText(MainActivity.this,
                                "Could not securely save token. Token was not stored.",
                                Toast.LENGTH_LONG).show();
                        return;
                    }

                    Toast.makeText(
                            this,
                            value.isEmpty()
                                    ? "Token cleared"
                                    : "Token saved on this phone",
                            Toast.LENGTH_SHORT
                    ).show();

                    new Thread(() -> {
                        PythonBackend.setToken(MainActivity.this, value);
                        runOnUiThread(() -> {
                            if (webView != null && !isFinishing() && !isDestroyed()) {
                                webView.evaluateJavascript(
                                        "if(window.loadExpiries){"
                                                + "loadExpiries().then(function(){"
                                                + "if(window.fetchData)fetchData();"
                                                + "});"
                                                + "}",
                                        null
                                );
                            }
                        });
                    }, "NiftyTokenUpdate").start();
                })
                .show();
    }

    private void startMonitorService() {

        Intent i = new Intent(
                this,
                LiveMonitorService.class
        );

        if (Build.VERSION.SDK_INT >= 26) {
            ContextCompat.startForegroundService(this, i);
        } else {
            startService(i);
        }
    }

    @Override
    protected void onResume() {
        super.onResume();

        SharedPreferences prefs = getSharedPreferences("nifty_settings", MODE_PRIVATE);
        boolean ackedFromNotif = prefs.getBoolean("alarm_acked_from_notif", false);
        prefs.edit()
                .putBoolean("dashboard_visible", true)
                .putBoolean("alarm_acked_from_notif", false)
                .apply();
        if (ackedFromNotif && webView != null) {
            webView.evaluateJavascript(
                    "if(window.stopAlarm&&window.alarmActive)window.stopAlarm(false);",
                    null
            );
        }
    }

    @Override
    protected void onPause() {

        getSharedPreferences("nifty_settings", MODE_PRIVATE)
                .edit()
                .putBoolean("dashboard_visible", false)
                .apply();

        super.onPause();
    }

    @Override
    public void onBackPressed() {

        if (webView != null && webView.canGoBack()) {
            webView.goBack();
        } else {
            super.onBackPressed();
        }
    }

    public class AndroidBridge {

        @JavascriptInterface
        public String getServerUrl() {
            return "http://127.0.0.1:50001";
        }

        @JavascriptInterface
        public void saveAccessToken(String token) {

            if (!SecureTokenStore.setToken(MainActivity.this, token)) {
                // @JavascriptInterface methods run on a WebView background thread.
                // Toasts must be created and shown on the Android UI thread.
                runOnUiThread(() -> Toast.makeText(
                        MainActivity.this,
                        "Could not securely save token. Token was not stored.",
                        Toast.LENGTH_LONG
                ).show());
                return;
            }

            new Thread(
                    () -> PythonBackend.setToken(
                            MainActivity.this,
                            token
                    ),
                    "NiftyTokenUpdate"
            ).start();
        }

        @JavascriptInterface
        public void openTokenDialog() {
            runOnUiThread(
                    MainActivity.this::showTokenDialog
            );
        }

        @JavascriptInterface
        public void setScreenOn(boolean enabled) {

            runOnUiThread(() -> {
                screenOn = enabled;
                getWindow().getDecorView()
                        .setKeepScreenOn(enabled);
            });
        }

        @JavascriptInterface
        public boolean isAlarmSoundEnabled() {
            return alarmSoundOn;
        }

        @JavascriptInterface
        public void setAlarmSoundEnabled(boolean enabled) {

            alarmSoundOn = enabled;

            getSharedPreferences("nifty_settings", MODE_PRIVATE)
                    .edit()
                    .putBoolean("alarm_sound_enabled", enabled)
                    .apply();

            if (!enabled) {
                LiveMonitorService.stopToneOnly();
            }
        }

        @JavascriptInterface
        public void onAlarmSoundMuted(boolean muted) {

            alarmSoundOn = !muted;

            getSharedPreferences("nifty_settings", MODE_PRIVATE)
                    .edit()
                    .putBoolean("alarm_sound_enabled", alarmSoundOn)
                    .apply();

            if (muted) {
                LiveMonitorService.stopToneOnly();
            }
        }

        @JavascriptInterface
        public void onAlarmStarted() {
            // WebView handles foreground sound.
            // Native service handles background alerts.
            startMonitorService();
        }

        @JavascriptInterface
        public void onAlarmStopped() {
            LiveMonitorService.acknowledgeAlarm(
                    MainActivity.this
            );
        }

        @JavascriptInterface
        public void notifyAlarm(String message) {
            LiveMonitorService.showAlarmNotification(
                    MainActivity.this,
                    message
            );
        }

        @JavascriptInterface
        public void updateAlarmConfig(String json) {
            PythonBackend.updateAlarmConfig(
                    MainActivity.this,
                    json
            );
        }

        @JavascriptInterface
        public void updateServiceMetrics(String json) {
            PythonBackend.updateServiceMetrics(
                    MainActivity.this,
                    json
            );
        }

        @JavascriptInterface
        public void startMonitorService() {
            MainActivity.this.startMonitorService();
        }

        @JavascriptInterface
        public void stopMonitorService() {
            stopService(
                    new Intent(
                            MainActivity.this,
                            LiveMonitorService.class
                    )
            );
        }
    }
}
