package xyz.tidez.pocketdex;

import android.content.Context;

import com.jcraft.jsch.HostKey;
import com.jcraft.jsch.HostKeyRepository;
import com.jcraft.jsch.JSch;
import com.jcraft.jsch.JSchException;
import com.jcraft.jsch.Session;
import com.jcraft.jsch.UserInfo;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.util.Locale;

/**
 * Optional built-in SSH tunnel for PocketDex servers that are not reachable directly
 * (campus network, firewall, jump host).
 *
 * The app logs into the SSH gateway with the dedicated restricted key from
 * `pocketdex ssh-pair` (or a user-supplied password) and forwards a local loopback port
 * to 127.0.0.1:8790 on the PocketDex server, so the WebView can keep using
 * http://127.0.0.1:&lt;port&gt;. The server-side key is restricted to port forwarding only.
 */
final class SshTunnel {
    static final int REMOTE_PORT = 8790;
    private static final int CONNECT_TIMEOUT_MS = 15000;
    private static final int SERVER_ALIVE_INTERVAL_MS = 15000;
    private static final int SERVER_ALIVE_COUNT_MAX = 3;

    private static Session session;
    private static int localPort = -1;
    private static String signature = "";

    private SshTunnel() {}

    static synchronized boolean isConnected() {
        return session != null && session.isConnected();
    }

    static synchronized int getLocalPort() {
        return localPort;
    }

    /** Closes the tunnel (if any) and frees the local port. Safe to call from any thread. */
    static synchronized void stop() {
        Session old = session;
        session = null;
        localPort = -1;
        signature = "";
        if (old != null) {
            try {
                old.disconnect();
            } catch (Exception ignored) {
                // Already closed.
            }
        }
    }

    /**
     * Makes sure a tunnel to host:port is up, reusing the current session when the
     * connection parameters did not change. Blocking: call from a background thread.
     *
     * @return the local port forwarded to the server's PocketDex port
     */
    static synchronized int ensureStarted(Context context, String host, int port, String user,
                                          String password, String privateKeyPem, int preferredLocalPort)
            throws JSchException {
        Context app = context.getApplicationContext();
        String sig = host + "|" + port + "|" + user + "|" + preferredLocalPort + "|"
                + sha256Hex(((password == null ? "" : password) + "\n" + (privateKeyPem == null ? "" : privateKeyPem))
                .getBytes(StandardCharsets.UTF_8));
        if (session != null && session.isConnected() && sig.equals(signature) && localPort == preferredLocalPort) {
            return localPort;
        }
        stop();

        JSch jsch = new JSch();
        if (privateKeyPem != null && !privateKeyPem.trim().isEmpty()) {
            jsch.addIdentity("pocketdex", privateKeyPem.getBytes(StandardCharsets.UTF_8), null, null);
        }
        Session next = jsch.getSession(user, host, port);
        if (privateKeyPem != null && !privateKeyPem.trim().isEmpty()) {
            next.setConfig("PreferredAuthentications", "publickey");
        } else {
            next.setPassword(password == null ? "" : password);
            next.setConfig("PreferredAuthentications", "password,keyboard-interactive");
        }
        next.setHostKeyRepository(new TofuHostKeyRepository(app, host));
        next.setConfig("StrictHostKeyChecking", "yes");
        next.setServerAliveInterval(SERVER_ALIVE_INTERVAL_MS);
        next.setServerAliveCountMax(SERVER_ALIVE_COUNT_MAX);
        next.setDaemonThread(true);
        try {
            next.connect(CONNECT_TIMEOUT_MS);
            next.setPortForwardingL("127.0.0.1", preferredLocalPort, "127.0.0.1", REMOTE_PORT);
        } catch (JSchException error) {
            try {
                next.disconnect();
            } catch (Exception ignored) {
                // Nothing to clean up.
            }
            throw error;
        }
        session = next;
        localPort = preferredLocalPort;
        signature = sig;
        return localPort;
    }

    /** Extracts the JSch port-forwarding local port from a configured base URL's port. */
    static int localPortFromUrl(String baseUrl, int fallback) {
        try {
            android.net.Uri uri = android.net.Uri.parse(baseUrl);
            int port = uri.getPort();
            if (port >= 1024 && port <= 65535) return port;
        } catch (Exception ignored) {
            // Fall through to the default.
        }
        return fallback;
    }

    /** User-facing Chinese explanation for the most common SSH failures. */
    static String describeError(Throwable error) {
        String message = error.getMessage() == null ? error.getClass().getSimpleName() : error.getMessage();
        String lower = message.toLowerCase(Locale.ROOT);
        if (lower.contains("hostkey") || lower.contains("host key")) {
            return "SSH 主机密钥与首次连接时不一致，已拒绝连接（如确认安全可清除应用数据后重新配对）";
        }
        if (lower.contains("auth") || lower.contains("userauth")) {
            return "SSH 认证失败，请检查用户名、密码或配对链接是否来自同一台服务器";
        }
        if (lower.contains("timeout") || lower.contains("timed out")) {
            return "连接 SSH 网关超时，请确认手机能访问该网关地址（例如连接同一校园网）";
        }
        if (lower.contains("refused")) {
            return "SSH 网关拒绝连接，请检查网关地址与端口";
        }
        if (lower.contains("unknownhost") || lower.contains("unknown host")) {
            return "找不到 SSH 网关主机，请检查网关地址";
        }
        if (lower.contains("forward") && (lower.contains("bind") || lower.contains("port"))) {
            return "手机本地端口被占用，请关闭占用该端口的应用后重试（" + message + "）";
        }
        return "SSH 通道连接失败：" + message;
    }

    /**
     * Trust-on-first-use host key check: the first key seen for a gateway is remembered
     * (SHA-256 fingerprint in private SharedPreferences); later changes are rejected.
     */
    private static final class TofuHostKeyRepository implements HostKeyRepository {
        private final Context context;
        private final String host;

        TofuHostKeyRepository(Context context, String host) {
            this.context = context.getApplicationContext();
            this.host = host;
        }

        @Override
        public int check(String host, byte[] key) {
            if (key == null) return NOT_INCLUDED;
            String fingerprint = sha256Hex(key);
            String stored = ServerConfig.getSshHostKey(context, this.host);
            if (stored.isEmpty()) {
                ServerConfig.setSshHostKey(context, this.host, fingerprint);
                return OK;
            }
            return stored.equalsIgnoreCase(fingerprint) ? OK : CHANGED;
        }

        @Override
        public void add(HostKey hostkey, UserInfo ui) {
            // check() already recorded the fingerprint on first sight (trust on first use).
        }

        @Override
        public void remove(String host, String type) {
            ServerConfig.setSshHostKey(context, this.host, "");
        }

        @Override
        public void remove(String host, String type, byte[] key) {
            ServerConfig.setSshHostKey(context, this.host, "");
        }

        @Override
        public String getKnownHostsRepositoryID() {
            return "pocketdex-tofu";
        }

        @Override
        public HostKey[] getHostKey() {
            return new HostKey[0];
        }

        @Override
        public HostKey[] getHostKey(String host, String type) {
            return new HostKey[0];
        }
    }

    private static String sha256Hex(byte[] data) {
        try {
            byte[] digest = MessageDigest.getInstance("SHA-256").digest(data);
            StringBuilder sb = new StringBuilder(digest.length * 2);
            for (byte b : digest) sb.append(String.format(Locale.ROOT, "%02x", b));
            return sb.toString();
        } catch (Exception e) {
            return "";
        }
    }
}