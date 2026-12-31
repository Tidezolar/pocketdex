package xyz.tidez.podex;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.net.Uri;

import java.util.Locale;
import java.util.Map;
import java.util.Set;

/** Small SharedPreferences wrapper for the Podex server address and pending pair code. */
final class ServerConfig {
    private static final String PREFS = "podex";
    private static final String LEGACY_PREFS = "pocketdex";
    private static final String KEY_BASE_URL = "base_url";
    private static final String KEY_PENDING_CODE = "pending_pair_code";
    private static final String KEY_LAST_VERSION = "last_version";
    private static final String KEY_SSH_ENABLED = "ssh_enabled";
    private static final String KEY_SSH_HOST = "ssh_host";
    private static final String KEY_SSH_PORT = "ssh_port";
    private static final String KEY_SSH_USER = "ssh_user";
    private static final String KEY_SSH_PASSWORD = "ssh_password";
    private static final String KEY_SSH_KEY = "ssh_key";
    private static final String KEY_SSH_LOCAL_PORT = "ssh_local_port";
    private static final String KEY_SSH_TARGET_HOST = "ssh_target_host";
    private static final String KEY_SSH_TARGET_PORT = "ssh_target_port";
    private static final String KEY_SSH_TARGET_USER = "ssh_target_user";
    private static final String KEY_SSH_HOST_KEY_PREFIX = "ssh_host_key_";
    private static final String KEY_AUTH_TOKEN = "auth_token";
    private static final String KEY_NATIVE_NOTIFY_ENABLED = "native_notify_enabled";

    static final int DEFAULT_SSH_PORT = 22;
    static final int DEFAULT_SSH_LOCAL_PORT = 18790;

    private ServerConfig() {}

    static String getBaseUrl(Context context) {
        String url = prefs(context).getString(KEY_BASE_URL, "");
        return url == null ? "" : url;
    }

    static void setBaseUrl(Context context, String url) {
        prefs(context).edit().putString(KEY_BASE_URL, url).commit();
    }

    static void clearBaseUrl(Context context) {
        prefs(context).edit().remove(KEY_BASE_URL).commit();
    }

    static void setPendingPairCode(Context context, String code) {
        String value = code == null ? "" : code.trim().toUpperCase(Locale.ROOT);
        if (value.isEmpty()) prefs(context).edit().remove(KEY_PENDING_CODE).commit();
        else prefs(context).edit().putString(KEY_PENDING_CODE, value).commit();
    }

    /** Returns the stored pair code (consumed once) or an empty string. */
    static String consumePendingPairCode(Context context) {
        SharedPreferences p = prefs(context);
        String value = p.getString(KEY_PENDING_CODE, "");
        if (value != null && !value.isEmpty()) {
            p.edit().remove(KEY_PENDING_CODE).commit();
        }
        return value == null ? "" : value;
    }

    // -- SSH tunnel config (for servers behind a campus network / jump host) -----

    static boolean isSshEnabled(Context context) {
        SharedPreferences p = prefs(context);
        boolean enabled = p.getBoolean(KEY_SSH_ENABLED, false);
        String host = p.getString(KEY_SSH_HOST, "");
        String user = p.getString(KEY_SSH_USER, "");
        return enabled && host != null && !host.isEmpty() && user != null && !user.isEmpty();
    }

    static String getSshHost(Context context) {
        String value = prefs(context).getString(KEY_SSH_HOST, "");
        return value == null ? "" : value;
    }

    static int getSshPort(Context context) {
        return prefs(context).getInt(KEY_SSH_PORT, DEFAULT_SSH_PORT);
    }

    static String getSshUser(Context context) {
        String value = prefs(context).getString(KEY_SSH_USER, "");
        return value == null ? "" : value;
    }

    static String getSshPassword(Context context) {
        String value = prefs(context).getString(KEY_SSH_PASSWORD, "");
        return value == null ? "" : value;
    }

    static String getSshPrivateKey(Context context) {
        String value = prefs(context).getString(KEY_SSH_KEY, "");
        return value == null ? "" : value;
    }

    static int getSshLocalPort(Context context) {
        return prefs(context).getInt(KEY_SSH_LOCAL_PORT, DEFAULT_SSH_LOCAL_PORT);
    }

    /** Optional second hop: target sshd host reachable from the jump host ("" = single hop). */
    static String getSshTargetHost(Context context) {
        String value = prefs(context).getString(KEY_SSH_TARGET_HOST, "");
        return value == null ? "" : value;
    }

    static int getSshTargetPort(Context context) {
        return prefs(context).getInt(KEY_SSH_TARGET_PORT, 0);
    }

    static String getSshTargetUser(Context context) {
        String value = prefs(context).getString(KEY_SSH_TARGET_USER, "");
        return value == null ? "" : value;
    }

    static void saveSshConfig(Context context, boolean enabled, String host, int port, String user,
                              String targetHost, int targetPort, String targetUser,
                              String password, String privateKeyPem, int localPort) {
        prefs(context).edit()
                .putBoolean(KEY_SSH_ENABLED, enabled)
                .putString(KEY_SSH_HOST, host == null ? "" : host.trim())
                .putInt(KEY_SSH_PORT, port)
                .putString(KEY_SSH_USER, user == null ? "" : user.trim())
                .putString(KEY_SSH_TARGET_HOST, targetHost == null ? "" : targetHost.trim())
                .putInt(KEY_SSH_TARGET_PORT, targetPort)
                .putString(KEY_SSH_TARGET_USER, targetUser == null ? "" : targetUser.trim())
                .putString(KEY_SSH_PASSWORD, password == null ? "" : password)
                .putString(KEY_SSH_KEY, privateKeyPem == null ? "" : privateKeyPem)
                .putInt(KEY_SSH_LOCAL_PORT, localPort)
                .commit();
    }

    static void setSshEnabled(Context context, boolean enabled) {
        prefs(context).edit().putBoolean(KEY_SSH_ENABLED, enabled).commit();
    }

    /** Trust-on-first-use SSH host key fingerprint (SHA-256 hex) for host:port. */
    static String getSshHostKey(Context context, String endpoint) {
        String value = prefs(context).getString(KEY_SSH_HOST_KEY_PREFIX + endpoint, "");
        return value == null ? "" : value;
    }

    static void setSshHostKey(Context context, String endpoint, String fingerprint) {
        prefs(context).edit().putString(KEY_SSH_HOST_KEY_PREFIX + endpoint, fingerprint).commit();
    }

    // -- native lockscreen notifications ---------------------------------

    /** Device bearer token mirrored from the WebView's localStorage for the background WebSocket. */
    static String getAuthToken(Context context) {
        String value = prefs(context).getString(KEY_AUTH_TOKEN, "");
        return value == null ? "" : value;
    }

    static void setAuthToken(Context context, String token) {
        prefs(context).edit().putString(KEY_AUTH_TOKEN, token == null ? "" : token.trim()).commit();
    }

    /** Native lockscreen notifications are enabled by default once the app is installed/updated. */
    static boolean isNativeNotifyEnabled(Context context) {
        return prefs(context).getBoolean(KEY_NATIVE_NOTIFY_ENABLED, true);
    }

    static void setNativeNotifyEnabled(Context context, boolean enabled) {
        prefs(context).edit().putBoolean(KEY_NATIVE_NOTIFY_ENABLED, enabled).commit();
    }

    static String appVersion(Context context) {
        try {
            PackageInfo info = context.getPackageManager().getPackageInfo(context.getPackageName(), 0);
            return info.versionName == null ? "" : info.versionName;
        } catch (Exception e) {
            return "";
        }
    }

    /** True the first time the app runs after being updated. */
    static boolean isNewVersion(Context context) {
        String current = appVersion(context);
        String last = prefs(context).getString(KEY_LAST_VERSION, "");
        return !current.isEmpty() && !current.equals(last);
    }

    static void markVersionSeen(Context context) {
        prefs(context).edit().putString(KEY_LAST_VERSION, appVersion(context)).commit();
    }

    /**
     * Normalizes user input like "192.168.1.10:8790" or "dex.example.com/" into an
     * http(s) base URL without a trailing slash. Throws IllegalArgumentException with a
     * user-facing Chinese message when the input is unusable.
     */
    static String normalizeBaseUrl(String raw) {
        String text = raw == null ? "" : raw.trim();
        if (text.isEmpty()) throw new IllegalArgumentException("请输入服务器地址");
        if (!text.matches("(?i)^[a-z][a-z0-9+.-]*://.*")) {
            text = "http://" + text;
        }
        Uri uri;
        try {
            uri = Uri.parse(text);
        } catch (Exception e) {
            throw new IllegalArgumentException("服务器地址格式不正确");
        }
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        if (!scheme.equals("http") && !scheme.equals("https")) {
            throw new IllegalArgumentException("仅支持 http:// 或 https:// 地址");
        }
        String host = uri.getHost();
        if (host == null || host.trim().isEmpty()) {
            throw new IllegalArgumentException("服务器地址缺少主机名");
        }
        int port = uri.getPort();
        if (port == 0 || port > 65535) throw new IllegalArgumentException("端口号无效");
        StringBuilder sb = new StringBuilder();
        sb.append(scheme).append("://").append(host);
        if (port > 0) sb.append(':').append(port);
        String path = uri.getPath();
        if (path != null) {
            while (path.endsWith("/")) path = path.substring(0, path.length() - 1);
            if (!path.isEmpty()) {
                throw new IllegalArgumentException("请填写服务器根地址（不要包含 / 路径）");
            }
        }
        return sb.toString();
    }

    /** scheme://host[:port] with default ports normalized, for same-origin checks. */
    static String originOf(Uri uri) {
        if (uri == null) return "";
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        String host = uri.getHost() == null ? "" : uri.getHost().toLowerCase(Locale.ROOT);
        int port = uri.getPort();
        if (port <= 0) port = scheme.equals("https") ? 443 : (scheme.equals("http") ? 80 : -1);
        return scheme + "://" + host + ":" + port;
    }

    static String originOf(String url) {
        try {
            return originOf(Uri.parse(url));
        } catch (Exception e) {
            return "";
        }
    }

    private static SharedPreferences prefs(Context context) {
        Context app = context.getApplicationContext();
        SharedPreferences current = app.getSharedPreferences(PREFS, Context.MODE_PRIVATE);
        if (current.getAll().isEmpty()) migrateLegacyPrefs(app, current);
        return current;
    }

    /** Copies server URL, SSH tunnel settings and token from the PocketDex preferences file once. */
    private static void migrateLegacyPrefs(Context app, SharedPreferences current) {
        SharedPreferences legacy = app.getSharedPreferences(LEGACY_PREFS, Context.MODE_PRIVATE);
        Map<String, ?> all = legacy.getAll();
        if (all.isEmpty()) return;
        SharedPreferences.Editor editor = current.edit();
        for (Map.Entry<String, ?> entry : all.entrySet()) {
            String key = entry.getKey();
            Object value = entry.getValue();
            if (value instanceof String) editor.putString(key, (String) value);
            else if (value instanceof Boolean) editor.putBoolean(key, (Boolean) value);
            else if (value instanceof Integer) editor.putInt(key, (Integer) value);
            else if (value instanceof Long) editor.putLong(key, (Long) value);
            else if (value instanceof Float) editor.putFloat(key, (Float) value);
            else if (value instanceof Set<?>) {
                @SuppressWarnings("unchecked")
                Set<String> strings = (Set<String>) value;
                editor.putStringSet(key, strings);
            }
        }
        editor.commit();
    }
}