package xyz.tidez.pocketdex;

import android.content.Context;
import android.content.SharedPreferences;
import android.content.pm.PackageInfo;
import android.net.Uri;

import java.util.Locale;

/** Small SharedPreferences wrapper for the PocketDex server address and pending pair code. */
final class ServerConfig {
    private static final String PREFS = "pocketdex";
    private static final String KEY_BASE_URL = "base_url";
    private static final String KEY_PENDING_CODE = "pending_pair_code";
    private static final String KEY_LAST_VERSION = "last_version";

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
        return context.getApplicationContext().getSharedPreferences(PREFS, Context.MODE_PRIVATE);
    }
}