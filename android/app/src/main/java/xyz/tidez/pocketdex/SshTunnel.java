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
 * Single hop: log into the PocketDex server itself and forward a local loopback port to
 * 127.0.0.1:8790 on that server.
 *
 * Two hops (ProxyJump style): log into the jump host, open a direct-tcpip channel from the
 * jump host to the target server's sshd, open a second SSH session through that channel,
 * then forward the local loopback port to 127.0.0.1:8790 on the target server. The same
 * restricted key (or password) is used for both hops; the jump host only needs permission
 * to forward to the target's sshd, and the target only to its own PocketDex port.
 *
 * The WebView keeps using http://127.0.0.1:&lt;localPort&gt;.
 */
final class SshTunnel {
    static final int REMOTE_PORT = 8790;
    private static final int CONNECT_TIMEOUT_MS = 15000;
    private static final int SERVER_ALIVE_INTERVAL_MS = 15000;
    private static final int SERVER_ALIVE_COUNT_MAX = 3;

    private static Session session;      // session to the host serving PocketDex (gateway or target)
    private static Session jumpSession;  // optional jump host session
    private static int localPort = -1;
    private static String signature = "";

    private SshTunnel() {}

    static synchronized boolean isConnected() {
        return session != null && session.isConnected()
                && (jumpSession == null || jumpSession.isConnected());
    }

    static synchronized int getLocalPort() {
        return localPort;
    }

    /** Closes the tunnel (if any) and frees the local port. Safe to call from any thread. */
    static synchronized void stop() {
        Session oldTarget = session;
        Session oldJump = jumpSession;
        session = null;
        jumpSession = null;
        localPort = -1;
        signature = "";
        disconnectQuietly(oldTarget);
        disconnectQuietly(oldJump);
    }

    /**
     * Makes sure a tunnel is up, reusing the current session when the connection parameters
     * did not change. Blocking: call from a background thread.
     *
     * @param host         SSH gateway / jump host
     * @param port         SSH gateway port
     * @param user         SSH user on the gateway
     * @param targetHost   optional final target sshd host reachable from the gateway ("" = single hop)
     * @param targetPort   optional final target sshd port
     * @param targetUser   SSH user on the target (blank = same as gateway user)
     * @return the local port forwarded to the server's PocketDex port
     */
    static synchronized int ensureStarted(Context context, String host, int port, String user,
                                          String targetHost, int targetPort, String targetUser,
                                          String password, String privateKeyPem, int preferredLocalPort)
            throws JSchException {
        Context app = context.getApplicationContext();
        String cleanTargetHost = targetHost == null ? "" : targetHost.trim();
        boolean hasTarget = !cleanTargetHost.isEmpty() && targetPort > 0;
        String cleanTargetUser = targetUser == null ? "" : targetUser.trim();
        if (hasTarget && cleanTargetUser.isEmpty()) cleanTargetUser = user;
        String sig = host + "|" + port + "|" + user + "|"
                + (hasTarget ? cleanTargetHost + "|" + targetPort + "|" + cleanTargetUser : "-") + "|"
                + preferredLocalPort + "|"
                + sha256Hex(((password == null ? "" : password) + "\n" + (privateKeyPem == null ? "" : privateKeyPem))
                .getBytes(StandardCharsets.UTF_8));
        boolean sameShape = hasTarget
                ? (jumpSession != null && jumpSession.isConnected())
                : (jumpSession == null);
        if (session != null && session.isConnected() && sameShape
                && sig.equals(signature) && localPort == preferredLocalPort) {
            return localPort;
        }
        stop();

        Session jump = null;
        Session endpoint = null;
        try {
            if (hasTarget) {
                jump = openSession(app, host, port, user, password, privateKeyPem, host);
                // Local loopback port on the phone whose traffic is forwarded by the jump host
                // to the target's sshd; port 0 lets JSch pick a free ephemeral port.
                int bridgePort = jump.setPortForwardingL("127.0.0.1", 0, cleanTargetHost, targetPort);
                endpoint = openSession(app, "127.0.0.1", bridgePort, cleanTargetUser,
                        password, privateKeyPem, cleanTargetHost);
            } else {
                endpoint = openSession(app, host, port, user, password, privateKeyPem, host);
            }
            endpoint.setPortForwardingL("127.0.0.1", preferredLocalPort, "127.0.0.1", REMOTE_PORT);
        } catch (Exception error) {
            disconnectQuietly(endpoint);
            disconnectQuietly(jump);
            if (error instanceof JSchException) throw (JSchException) error;
            throw new JSchException(error.getMessage() == null
                    ? error.getClass().getSimpleName() : error.getMessage());
        }
        session = endpoint;
        jumpSession = jump;
        localPort = preferredLocalPort;
        signature = sig;
        return localPort;
    }

    private static Session openSession(Context app, String connectHost, int connectPort, String user,
                                       String password, String privateKeyPem, String hostKeyId)
            throws JSchException {
        JSch jsch = new JSch();
        boolean useKey = privateKeyPem != null && !privateKeyPem.trim().isEmpty();
        if (useKey) {
            jsch.addIdentity("pocketdex", privateKeyPem.getBytes(StandardCharsets.UTF_8), null, null);
        }
        Session next = jsch.getSession(user, connectHost, connectPort);
        if (useKey) {
            next.setConfig("PreferredAuthentications", "publickey");
        } else {
            next.setPassword(password == null ? "" : password);
            next.setConfig("PreferredAuthentications", "password,keyboard-interactive");
        }
        next.setHostKeyRepository(new TofuHostKeyRepository(app, hostKeyId));
        next.setConfig("StrictHostKeyChecking", "yes");
        next.setServerAliveInterval(SERVER_ALIVE_INTERVAL_MS);
        next.setServerAliveCountMax(SERVER_ALIVE_COUNT_MAX);
        next.setDaemonThread(true);
        try {
            next.connect(CONNECT_TIMEOUT_MS);
        } catch (JSchException error) {
            disconnectQuietly(next);
            throw error;
        }
        return next;
    }

    private static void disconnectQuietly(Session target) {
        if (target == null) return;
        try {
            target.disconnect();
        } catch (Exception ignored) {
            // Already closed.
        }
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
        if (lower.contains("administratively prohibited") || lower.contains("open failed")) {
            return "SSH 网关拒绝了端口转发（请确认跳板机已授权转发到目标服务器）";
        }
        return "SSH 通道连接失败：" + message;
    }

    /**
     * Trust-on-first-use host key check: the first key seen for a host is remembered
     * (SHA-256 fingerprint in private SharedPreferences); later changes are rejected.
     */
    private static final class TofuHostKeyRepository implements HostKeyRepository {
        private final Context context;
        private final String hostKeyId;

        TofuHostKeyRepository(Context context, String hostKeyId) {
            this.context = context.getApplicationContext();
            this.hostKeyId = hostKeyId;
        }

        @Override
        public int check(String host, byte[] key) {
            if (key == null) return NOT_INCLUDED;
            String fingerprint = sha256Hex(key);
            String stored = ServerConfig.getSshHostKey(context, hostKeyId);
            if (stored.isEmpty()) {
                ServerConfig.setSshHostKey(context, hostKeyId, fingerprint);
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
            ServerConfig.setSshHostKey(context, hostKeyId, "");
        }

        @Override
        public void remove(String host, String type, byte[] key) {
            ServerConfig.setSshHostKey(context, hostKeyId, "");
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