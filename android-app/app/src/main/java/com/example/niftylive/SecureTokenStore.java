package com.example.niftylive;

import android.content.Context;
import android.content.SharedPreferences;
import android.security.keystore.KeyGenParameterSpec;
import android.security.keystore.KeyProperties;
import android.util.Base64;
import android.util.Log;

import androidx.security.crypto.EncryptedSharedPreferences;
import androidx.security.crypto.MasterKey;

import java.nio.ByteBuffer;
import java.nio.charset.StandardCharsets;
import java.security.KeyStore;
import javax.crypto.Cipher;
import javax.crypto.KeyGenerator;
import javax.crypto.SecretKey;
import javax.crypto.spec.GCMParameterSpec;

/** Stores broker credentials encrypted with a non-exportable Android Keystore key. */
public final class SecureTokenStore {
    private static final String TAG = "NiftyTokenStore";
    private static final String KEY_ALIAS = "nifty_upstox_token_aes_gcm_v1";
    private static final String STORE = "nifty_secure_keystore_v1";
    private static final String TOKEN_KEY = "upstox_token_ciphertext";
    private static final int IV_BYTES = 12;

    private SecureTokenStore() {}

    public static synchronized String getToken(Context context) {
        Context app = context.getApplicationContext();
        SharedPreferences prefs = app.getSharedPreferences(STORE, Context.MODE_PRIVATE);
        String encoded = prefs.getString(TOKEN_KEY, "");
        if (encoded != null && !encoded.isEmpty()) {
            try { return decrypt(encoded); }
            catch (Exception e) {
                Log.e(TAG, "Unable to decrypt saved token; refusing plaintext fallback", e);
                return "";
            }
        }

        // One-time migration from previous app versions. The old encrypted store is
        // tried first; the old plaintext fallback is read only for migration and is
        // deleted immediately after successful encryption with Android Keystore.
        String legacy = readLegacyEncrypted(app);
        if (legacy == null || legacy.isEmpty()) {
            legacy = readLegacyPlaintextFallback(app);
        }
        if (legacy != null && !legacy.isEmpty()) {
            if (setToken(app, legacy)) {
                try { app.deleteSharedPreferences("nifty_secure"); } catch (Exception ignored) {}
                try { app.deleteSharedPreferences("nifty_secure_fallback"); } catch (Exception ignored) {}
                return legacy;
            }
            Log.e(TAG, "Legacy token migration failed; token was not copied to plaintext storage");
        }
        return "";
    }

    public static synchronized boolean setToken(Context context, String token) {
        Context app = context.getApplicationContext();
        String value = token == null ? "" : token.trim();
        SharedPreferences prefs = app.getSharedPreferences(STORE, Context.MODE_PRIVATE);
        if (value.isEmpty()) return prefs.edit().remove(TOKEN_KEY).commit();
        try {
            String encrypted = encrypt(value);
            return prefs.edit().putString(TOKEN_KEY, encrypted).commit();
        } catch (Exception e) {
            Log.e(TAG, "Secure token encryption failed", e);
            return false;
        }
    }

    private static String readLegacyEncrypted(Context app) {
        try {
            MasterKey key = new MasterKey.Builder(app)
                    .setKeyScheme(MasterKey.KeyScheme.AES256_GCM).build();
            SharedPreferences old = EncryptedSharedPreferences.create(
                    app, "nifty_secure", key,
                    EncryptedSharedPreferences.PrefKeyEncryptionScheme.AES256_SIV,
                    EncryptedSharedPreferences.PrefValueEncryptionScheme.AES256_GCM);
            return old.getString("upstox_access_token", "");
        } catch (Exception e) {
            Log.w(TAG, "Previous encrypted preferences unavailable; checking migration-only legacy store");
            return "";
        }
    }

    private static String readLegacyPlaintextFallback(Context app) {
        try {
            return app.getSharedPreferences("nifty_secure_fallback", Context.MODE_PRIVATE)
                    .getString("upstox_access_token", "");
        } catch (Exception e) {
            Log.w(TAG, "Legacy fallback store could not be read", e);
            return "";
        }
    }

    private static SecretKey getOrCreateKey() throws Exception {
        KeyStore keyStore = KeyStore.getInstance("AndroidKeyStore");
        keyStore.load(null);
        java.security.Key existing = keyStore.getKey(KEY_ALIAS, null);
        if (existing instanceof SecretKey) return (SecretKey) existing;

        KeyGenerator generator = KeyGenerator.getInstance(KeyProperties.KEY_ALGORITHM_AES, "AndroidKeyStore");
        KeyGenParameterSpec spec = new KeyGenParameterSpec.Builder(KEY_ALIAS,
                KeyProperties.PURPOSE_ENCRYPT | KeyProperties.PURPOSE_DECRYPT)
                .setBlockModes(KeyProperties.BLOCK_MODE_GCM)
                .setEncryptionPaddings(KeyProperties.ENCRYPTION_PADDING_NONE)
                .setRandomizedEncryptionRequired(true)
                .build();
        generator.init(spec);
        return generator.generateKey();
    }

    private static String encrypt(String plain) throws Exception {
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.ENCRYPT_MODE, getOrCreateKey());
        byte[] iv = cipher.getIV();
        byte[] ciphertext = cipher.doFinal(plain.getBytes(StandardCharsets.UTF_8));
        ByteBuffer payload = ByteBuffer.allocate(1 + iv.length + ciphertext.length);
        payload.put((byte) iv.length).put(iv).put(ciphertext);
        return Base64.encodeToString(payload.array(), Base64.NO_WRAP);
    }

    private static String decrypt(String encoded) throws Exception {
        byte[] payload = Base64.decode(encoded, Base64.NO_WRAP);
        ByteBuffer buffer = ByteBuffer.wrap(payload);
        int ivLength = buffer.get() & 0xff;
        if (ivLength != IV_BYTES || buffer.remaining() <= ivLength) throw new IllegalArgumentException("Invalid encrypted token payload");
        byte[] iv = new byte[ivLength];
        buffer.get(iv);
        byte[] ciphertext = new byte[buffer.remaining()];
        buffer.get(ciphertext);
        Cipher cipher = Cipher.getInstance("AES/GCM/NoPadding");
        cipher.init(Cipher.DECRYPT_MODE, getOrCreateKey(), new GCMParameterSpec(128, iv));
        return new String(cipher.doFinal(ciphertext), StandardCharsets.UTF_8);
    }
}
