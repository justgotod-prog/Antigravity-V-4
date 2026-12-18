
package com.example.niftylive;

import android.content.Context;
import android.util.Log;


import com.chaquo.python.Python;
import com.chaquo.python.android.AndroidPlatform;

import java.net.InetSocketAddress;
import java.net.Socket;

public final class PythonBackend {

    private static final String TAG = "NiftyBackend";

    private static final String HOST = "127.0.0.1";
    private static final int PORT = 50001;

    private static final int STARTUP_TIMEOUT_MS = 30000;
    private static final int CONNECT_TIMEOUT_MS = 1000;
    private static final int RETRY_INTERVAL_MS = 250;

    private static boolean initialized = false;

    private PythonBackend() {
    }

    /**
     * Starts Python and Flask, then waits until port 50001
     * accepts a local TCP connection.
     *
     * Call this method from a background thread.
     */
    public static synchronized String start(
            Context context,
            String token
    ) {

        try {
            Context app = context.getApplicationContext();

            // Start Chaquopy.
            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(app));
            }

            Python py = Python.getInstance();

            // Start the embedded Python backend.
            String result = py.getModule("android_server")
                    .callAttr(
                            "start_server",
                            app.getFilesDir().getAbsolutePath(),
                            token == null ? "" : token
                    )
                    .toString();

            Log.i(TAG, "Python startup result: " + result);

            if (result == null || result.startsWith("error:")) {
                initialized = false;

                return "error: Python backend startup failed: "
                        + result;
            }

            // Wait until Flask is actually listening.
            boolean ready = waitForServer();

            if (!ready) {
                initialized = false;

                return "error: Flask did not become available on "
                        + HOST + ":" + PORT
                        + " within "
                        + STARTUP_TIMEOUT_MS / 1000
                        + " seconds";
            }

            initialized = true;

            Log.i(
                    TAG,
                    "Flask server is ready at http://"
                            + HOST + ":" + PORT
            );

            return "started";

        } catch (Throwable error) {

            initialized = false;

            Log.e(
                    TAG,
                    "Python backend startup failed",
                    error
            );

            return "error: " + error.getMessage();
        }
    }

    /**
     * Checks whether the local Flask server accepts connections.
     */
    private static boolean waitForServer() {

        long deadline = System.currentTimeMillis()
                + STARTUP_TIMEOUT_MS;

        while (System.currentTimeMillis() < deadline) {

            try (Socket socket = new Socket()) {

                socket.connect(
                        new InetSocketAddress(HOST, PORT),
                        CONNECT_TIMEOUT_MS
                );

                if (socket.isConnected()) {
                    Log.i(TAG, "Port " + PORT + " is accepting connections");
                    return true;
                }

            } catch (Exception e) {
                // Server is not ready yet. Retry.
            }

            try {
                Thread.sleep(RETRY_INTERVAL_MS);

            } catch (InterruptedException e) {

                Thread.currentThread().interrupt();

                Log.e(TAG, "Server readiness check interrupted");

                return false;
            }
        }

        return false;
    }

    /**
     * Updates the Upstox access token.
     */
    public static synchronized void setToken(
            Context context,
            String token
    ) {

        try {
            Context app = context.getApplicationContext();

            if (!Python.isStarted()) {
                Python.start(new AndroidPlatform(app));
            }

            Python.getInstance()
                    .getModule("android_server")
                    .callAttr(
                            "set_access_token",
                            token == null ? "" : token
                    );

            Log.i(TAG, "Access token updated");

        } catch (Throwable error) {

            Log.e(
                    TAG,
                    "Access token update failed",
                    error
            );
        }
    }

    /**
     * Updates alarm configuration in the Python backend.
     */
    public static synchronized void updateAlarmConfig(
            Context context,
            String json
    ) {

        try {
            Context app = context.getApplicationContext();

            // Ensure the Python backend is started.
            String startup = start(
                    app,
                    readStoredToken(app)
            );

            if (startup == null || startup.startsWith("error:")) {
                Log.e(TAG, "Cannot update alarm config: " + startup);
                return;
            }

            Python.getInstance()
                    .getModule("app")
                    .callAttr(
                            "set_alarm_config_json",
                            json == null ? "{}" : json
                    );

            Log.i(TAG, "Alarm configuration updated");

        } catch (Throwable error) {

            Log.e(
                    TAG,
                    "Alarm config update failed",
                    error
            );
        }
    }

    /**
     * Forwards the latest dashboard metrics/alarm state to the Flask backend.
     */
    public static synchronized void updateServiceMetrics(
            Context context,
            String json
    ) {
        try {
            Context app = context.getApplicationContext();
            if (!initialized) {
                String startup = start(app, readStoredToken(app));
                if (startup == null || startup.startsWith("error:")) {
                    Log.e(TAG, "Cannot update service metrics: " + startup);
                    return;
                }
            }
            Python.getInstance()
                    .getModule("app")
                    .callAttr("set_service_metrics_json", json == null ? "{}" : json);
        } catch (Throwable error) {
            Log.e(TAG, "Service metrics update failed", error);
        }
    }

    /**
     * Reads the saved Upstox token.
     */
    public static String readStoredToken(Context context) {
        return SecureTokenStore.getToken(context);
    }

    /**
     * Returns whether the backend startup check succeeded.
     */
    public static synchronized boolean isInitialized() {
        return initialized;
    }
}
