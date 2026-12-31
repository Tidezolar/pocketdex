package xyz.tidez.podex;

import android.Manifest;
import android.app.Notification;
import android.app.NotificationChannel;
import android.app.NotificationManager;
import android.app.PendingIntent;
import android.app.Service;
import android.content.Context;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.pm.ServiceInfo;
import android.net.Uri;
import android.os.Build;
import android.os.IBinder;
import android.util.Base64;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.EOFException;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.InetSocketAddress;
import java.net.Socket;
import java.net.SocketTimeoutException;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.SecureRandom;
import java.util.Locale;
import java.util.concurrent.atomic.AtomicInteger;

import javax.net.ssl.SSLContext;
import javax.net.ssl.SSLParameters;
import javax.net.ssl.SSLSocket;

/**
 * Keeps a lightweight Podex event WebSocket alive while the app is in the background
 * (through the built-in SSH tunnel when configured) and turns the server's {@code notify}
 * events into Android system notifications. This gives lockscreen notifications with no
 * third-party push app or external service.
 */
public class NotificationService extends Service {
    // Keep the original channel ids so existing installs retain their notification settings.
    static final String CHANNEL_SERVICE = "pocketdex_service";
    static final String CHANNEL_COMPLETION = "pocketdex_completion";
    static final int SERVICE_NOTIFICATION_ID = 8801;
    static final int TEST_NOTIFICATION_ID = 8899;
    static final String ACTION_TEST_NOTIFY = "xyz.tidez.podex.action.TEST_NOTIFY";

    private static final int CONNECT_TIMEOUT_MS = 15000;
    private static final int READ_TIMEOUT_MS = 35000;
    private static final int DEAD_AFTER_MS = 80000;
    private static final int MAX_FRAME_BYTES = 4 * 1024 * 1024;
    private static final String WS_GUID = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11";

    private static final AtomicInteger notifySeq = new AtomicInteger(1000);
    private static final SecureRandom random = new SecureRandom();
    private static volatile boolean running = false;

    private volatile boolean stopped = false;
    private volatile Socket currentSocket = null;
    private Thread worker = null;

    static boolean isRunning() {
        return running;
    }

    /** Starts the foreground notification service if native notifications are enabled. */
    static void start(Context context) {
        Context app = context.getApplicationContext();
        if (!ServerConfig.isNativeNotifyEnabled(app)) return;
        try {
            Intent intent = new Intent(app, NotificationService.class);
            if (Build.VERSION.SDK_INT >= 26) app.startForegroundService(intent);
            else app.startService(intent);
        } catch (Exception ignored) {
            // Background start restrictions; next Activity resume will try again.
        }
    }

    static void stop(Context context) {
        try {
            context.getApplicationContext().stopService(new Intent(context, NotificationService.class));
        } catch (Exception ignored) {
            // Already stopped.
        }
    }

    static boolean canPostNotifications(Context context) {
        Context app = context.getApplicationContext();
        if (Build.VERSION.SDK_INT >= 33) {
            return app.checkSelfPermission(Manifest.permission.POST_NOTIFICATIONS)
                    == PackageManager.PERMISSION_GRANTED;
        }
        NotificationManager nm = (NotificationManager) app.getSystemService(Context.NOTIFICATION_SERVICE);
        return nm != null && nm.areNotificationsEnabled();
    }

    static void ensureChannels(Context context) {
        NotificationManager nm = (NotificationManager) context.getApplicationContext()
                .getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        NotificationChannel service = new NotificationChannel(
                CHANNEL_SERVICE, "Podex 后台通知", NotificationManager.IMPORTANCE_LOW);
        service.setDescription("保持后台连接以接收任务完成通知");
        service.setShowBadge(false);
        service.setSound(null, null);
        service.enableVibration(false);
        service.setLockscreenVisibility(Notification.VISIBILITY_SECRET);
        nm.createNotificationChannel(service);

        NotificationChannel done = new NotificationChannel(
                CHANNEL_COMPLETION, "任务完成通知", NotificationManager.IMPORTANCE_HIGH);
        done.setDescription("Codex 任务完成、失败或中断时提醒");
        done.enableVibration(true);
        done.setShowBadge(true);
        done.setLockscreenVisibility(Notification.VISIBILITY_PUBLIC);
        nm.createNotificationChannel(done);
    }

    private static PendingIntent contentIntent(Context context, String threadId) {
        Intent intent = new Intent(context, MainActivity.class);
        intent.setFlags(Intent.FLAG_ACTIVITY_SINGLE_TOP | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        if (threadId != null && !threadId.isEmpty()) {
            intent.putExtra(MainActivity.EXTRA_THREAD_ID, threadId);
        }
        int requestCode = 0;
        if (threadId != null && !threadId.isEmpty()) requestCode = threadId.hashCode();
        int flags = PendingIntent.FLAG_UPDATE_CURRENT | PendingIntent.FLAG_IMMUTABLE;
        return PendingIntent.getActivity(context, requestCode, intent, flags);
    }

    private static Notification buildOngoing(Context context) {
        Notification.Builder builder = new Notification.Builder(context, CHANNEL_SERVICE)
                .setSmallIcon(R.drawable.ic_stat_podex)
                .setContentTitle("Podex")
                .setContentText("后台通知已开启")
                .setContentIntent(contentIntent(context, null))
                .setOngoing(true)
                .setShowWhen(false)
                .setGroup("podex.service")
                .setCategory(Notification.CATEGORY_SERVICE);
        if (Build.VERSION.SDK_INT >= 31) {
            builder.setForegroundServiceBehavior(Notification.FOREGROUND_SERVICE_IMMEDIATE);
        }
        return builder.build();
    }

    /** Posts a local test notification immediately (used by Settings → 发送测试通知). */
    static boolean showTestNotification(Context context) {
        Context app = context.getApplicationContext();
        ensureChannels(app);
        if (!canPostNotifications(app)) return false;
        postCompletion(app, "Podex 测试通知", "原生锁屏通知工作正常。", "", TEST_NOTIFICATION_ID);
        return true;
    }

    private static void postCompletion(Context context, String title, String body, String threadId,
                                       int notificationId) {
        Context app = context.getApplicationContext();
        ensureChannels(app);
        if (!canPostNotifications(app)) return;
        NotificationManager nm = (NotificationManager) app.getSystemService(Context.NOTIFICATION_SERVICE);
        if (nm == null) return;
        String safeTitle = (title == null || title.isEmpty()) ? "Podex" : title;
        String safeBody = body == null ? "" : body;
        Notification.Builder builder = new Notification.Builder(app, CHANNEL_COMPLETION)
                .setSmallIcon(R.drawable.ic_stat_podex)
                .setContentTitle(safeTitle)
                .setContentText(safeBody)
                .setStyle(new Notification.BigTextStyle().bigText(safeBody))
                .setSubText("Podex")
                .setContentIntent(contentIntent(app, threadId))
                .setAutoCancel(true)
                .setCategory(Notification.CATEGORY_MESSAGE)
                .setPriority(Notification.PRIORITY_HIGH)
                .setVisibility(Notification.VISIBILITY_PUBLIC)
                .setShowWhen(true)
                .setWhen(System.currentTimeMillis());
        String tag = (threadId == null || threadId.isEmpty()) ? "podex-test" : threadId;
        builder.setGroup("podex.task." + tag);
        int id = notificationId > 0 ? notificationId : notifySeq.incrementAndGet();
        try {
            nm.notify(tag, id, builder.build());
        } catch (SecurityException ignored) {
            // Permission was revoked between check and notify.
        }
    }

    @Override
    public void onCreate() {
        super.onCreate();
        running = true;
        ensureChannels(this);
    }

    @Override
    public int onStartCommand(Intent intent, int flags, int startId) {
        running = true;
        ensureChannels(this);
        startAsForeground();
        if (intent != null && ACTION_TEST_NOTIFY.equals(intent.getAction())) {
            showTestNotification(this);
        }
        if (worker == null || !worker.isAlive()) {
            stopped = false;
            worker = new Thread(this::runLoop, "podex-notify");
            worker.start();
        }
        return START_STICKY;
    }

    private void startAsForeground() {
        Notification ongoing = buildOngoing(this);
        try {
            if (Build.VERSION.SDK_INT >= 34) {
                startForeground(SERVICE_NOTIFICATION_ID, ongoing,
                        ServiceInfo.FOREGROUND_SERVICE_TYPE_REMOTE_MESSAGING);
            } else {
                startForeground(SERVICE_NOTIFICATION_ID, ongoing);
            }
        } catch (Exception error) {
            try {
                startForeground(SERVICE_NOTIFICATION_ID, ongoing);
            } catch (Exception ignored) {
                // If the system refused foreground promotion, stop and retry later from the UI.
                stopSelf();
            }
        }
    }

    @Override
    public void onDestroy() {
        stopped = true;
        running = false;
        closeSocket();
        Thread current = worker;
        worker = null;
        if (current != null) current.interrupt();
        // The tunnel is shared with the WebView; only tear it down when no Activity is alive.
        if (!MainActivity.isActivityAlive()) SshTunnel.stop();
        super.onDestroy();
    }

    @Override
    public IBinder onBind(Intent intent) {
        return null;
    }

    // -- background event connection -------------------------------------

    private void runLoop() {
        int failures = 0;
        while (!stopped) {
            if (!ServerConfig.isNativeNotifyEnabled(this)) {
                stopSelf();
                return;
            }
            String token = ServerConfig.getAuthToken(this);
            String baseUrl = ServerConfig.getBaseUrl(this);
            if (token.isEmpty() || baseUrl.isEmpty()) {
                sleepQuietly(1200);
                continue;
            }
            Endpoint endpoint;
            try {
                endpoint = resolveEndpoint(baseUrl);
            } catch (Exception error) {
                failures++;
                sleepQuietly(backoffMs(failures));
                continue;
            }
            try {
                connectAndRead(endpoint, token);
                failures = 0;
            } catch (Exception error) {
                failures++;
            } finally {
                closeSocket();
            }
            if (!stopped) sleepQuietly(backoffMs(failures));
        }
    }

    private Endpoint resolveEndpoint(String baseUrl) throws Exception {
        if (ServerConfig.isSshEnabled(this)) {
            int localPort = SshTunnel.ensureStarted(
                    getApplicationContext(),
                    ServerConfig.getSshHost(this),
                    ServerConfig.getSshPort(this),
                    ServerConfig.getSshUser(this),
                    ServerConfig.getSshTargetHost(this),
                    ServerConfig.getSshTargetPort(this),
                    ServerConfig.getSshTargetUser(this),
                    ServerConfig.getSshPassword(this),
                    ServerConfig.getSshPrivateKey(this),
                    ServerConfig.getSshLocalPort(this));
            return new Endpoint("127.0.0.1", localPort, "/api/ws", false);
        }
        Uri uri = Uri.parse(baseUrl);
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        boolean tls = scheme.equals("https");
        String host = uri.getHost();
        if (host == null || host.isEmpty()) throw new IOException("服务器地址无效");
        int port = uri.getPort();
        if (port <= 0) port = tls ? 443 : 80;
        String path = uri.getPath();
        if (path == null) path = "";
        while (path.endsWith("/")) path = path.substring(0, path.length() - 1);
        return new Endpoint(host, port, path + "/api/ws", tls);
    }

    private void connectAndRead(Endpoint endpoint, String token) throws Exception {
        Socket socket = new Socket();
        socket.connect(new InetSocketAddress(endpoint.host, endpoint.port), CONNECT_TIMEOUT_MS);
        socket.setSoTimeout(READ_TIMEOUT_MS);
        Socket active = socket;
        if (endpoint.tls) {
            SSLContext sslContext = SSLContext.getInstance("TLS");
            sslContext.init(null, null, null);
            SSLSocket ssl = (SSLSocket) sslContext.getSocketFactory()
                    .createSocket(socket, endpoint.host, endpoint.port, true);
            SSLParameters params = ssl.getSSLParameters();
            params.setEndpointIdentificationAlgorithm("HTTPS");
            ssl.setSSLParameters(params);
            ssl.setSoTimeout(READ_TIMEOUT_MS);
            ssl.startHandshake();
            active = ssl;
        }
        currentSocket = active;
        InputStream in = active.getInputStream();
        OutputStream out = active.getOutputStream();

        byte[] nonce = new byte[16];
        random.nextBytes(nonce);
        String key = Base64.encodeToString(nonce, Base64.NO_WRAP);
        String hostHeader = endpoint.host + ":" + endpoint.port;
        String request = "GET " + endpoint.path + " HTTP/1.1\r\n"
                + "Host: " + hostHeader + "\r\n"
                + "Upgrade: websocket\r\n"
                + "Connection: Upgrade\r\n"
                + "Sec-WebSocket-Key: " + key + "\r\n"
                + "Sec-WebSocket-Version: 13\r\n"
                + "Sec-WebSocket-Protocol: podex.v1, token." + token + "\r\n"
                + "\r\n";
        out.write(request.getBytes(StandardCharsets.UTF_8));
        out.flush();

        String statusLine = readHttpLine(in);
        if (statusLine == null || !statusLine.contains(" 101 ")) {
            throw new IOException("WebSocket 握手失败: " + (statusLine == null ? "EOF" : statusLine));
        }
        String expectedAccept = Base64.encodeToString(
                MessageDigest.getInstance("SHA-1")
                        .digest((key + WS_GUID).getBytes(StandardCharsets.UTF_8)),
                Base64.NO_WRAP);
        boolean acceptChecked = false;
        while (true) {
            String line = readHttpLine(in);
            if (line == null) throw new EOFException("握手响应提前结束");
            if (line.isEmpty()) break;
            int colon = line.indexOf(':');
            if (colon > 0) {
                String name = line.substring(0, colon).trim().toLowerCase(Locale.ROOT);
                String value = line.substring(colon + 1).trim();
                if (name.equals("sec-websocket-accept")) {
                    acceptChecked = true;
                    if (!value.equals(expectedAccept)) throw new IOException("WebSocket accept 校验失败");
                }
            }
        }
        if (!acceptChecked) throw new IOException("WebSocket 响应缺少 Sec-WebSocket-Accept");

        long lastData = System.currentTimeMillis();
        while (!stopped) {
            int first;
            try {
                first = in.read();
            } catch (SocketTimeoutException timeout) {
                if (System.currentTimeMillis() - lastData > DEAD_AFTER_MS) {
                    throw new IOException("WebSocket 心跳超时");
                }
                sendTextFrame(out, "{\"type\":\"ping\"}");
                continue;
            }
            if (first < 0) throw new EOFException("WebSocket 已关闭");
            lastData = System.currentTimeMillis();

            int second = readByte(in);
            boolean masked = (second & 0x80) != 0;
            int opcode = first & 0x0f;
            long length = second & 0x7f;
            if (length == 126) {
                length = (readByte(in) << 8) | readByte(in);
            } else if (length == 127) {
                length = 0;
                for (int i = 0; i < 8; i++) length = (length << 8) | readByte(in);
            }
            if (length < 0 || length > MAX_FRAME_BYTES) throw new IOException("WebSocket 帧过大");
            byte[] mask = null;
            if (masked) {
                mask = new byte[4];
                readFully(in, mask);
            }
            byte[] payload = new byte[(int) length];
            readFully(in, payload);
            if (masked) {
                for (int i = 0; i < payload.length; i++) payload[i] ^= mask[i & 3];
            }
            if (opcode == 0x9) {
                sendFrame(out, 0xA, payload);
            } else if (opcode == 0xA) {
                // Pong keepalive.
            } else if (opcode == 0x8) {
                sendFrame(out, 0x8, new byte[0]);
                break;
            } else if (opcode == 0x1) {
                handleEventText(new String(payload, StandardCharsets.UTF_8));
            }
        }
    }

    private void handleEventText(String text) {
        try {
            JSONObject event = new JSONObject(text);
            if (!"notify".equals(event.optString("type", ""))) return;
            String title = event.optString("title", "Podex");
            String body = event.optString("body", "");
            String threadId = event.optString("thread_id", "");
            postCompletion(this, title, body, threadId, 0);
        } catch (Exception ignored) {
            // Ignore malformed frames / unknown events.
        }
    }

    private static long backoffMs(int failures) {
        int shift = Math.max(0, Math.min(failures - 1, 4));
        return Math.min(15000, 1000L * (1L << shift));
    }

    private static void sleepQuietly(long millis) {
        try {
            Thread.sleep(millis);
        } catch (InterruptedException ignored) {
            Thread.currentThread().interrupt();
        }
    }

    private void closeSocket() {
        Socket socket = currentSocket;
        currentSocket = null;
        if (socket != null) {
            try {
                socket.close();
            } catch (IOException ignored) {
                // Already closed.
            }
        }
    }

    // -- minimal RFC 6455 framing (text + ping/pong/close) ----------------

    private static final class Endpoint {
        final String host;
        final int port;
        final String path;
        final boolean tls;

        Endpoint(String host, int port, String path, boolean tls) {
            this.host = host;
            this.port = port;
            this.path = path;
            this.tls = tls;
        }
    }

    private static String readHttpLine(InputStream in) throws IOException {
        ByteArrayOutputStream line = new ByteArrayOutputStream();
        while (line.size() < 16384) {
            int b = in.read();
            if (b < 0) return line.size() == 0 ? null : line.toString("UTF-8");
            if (b == '\n') break;
            if (b != '\r') line.write(b);
        }
        return line.toString("UTF-8");
    }

    private static int readByte(InputStream in) throws IOException {
        int b = in.read();
        if (b < 0) throw new EOFException("WebSocket 帧提前结束");
        return b;
    }

    private static void readFully(InputStream in, byte[] buffer) throws IOException {
        int offset = 0;
        while (offset < buffer.length) {
            int read = in.read(buffer, offset, buffer.length - offset);
            if (read < 0) throw new EOFException("WebSocket 帧提前结束");
            offset += read;
        }
    }

    private static void sendTextFrame(OutputStream out, String text) throws IOException {
        sendFrame(out, 0x1, text.getBytes(StandardCharsets.UTF_8));
    }

    private static synchronized void sendFrame(OutputStream out, int opcode, byte[] payload)
            throws IOException {
        int length = payload.length;
        out.write(0x80 | (opcode & 0x0f));
        if (length < 126) {
            out.write(0x80 | length);
        } else if (length <= 0xffff) {
            out.write(0x80 | 126);
            out.write((length >> 8) & 0xff);
            out.write(length & 0xff);
        } else {
            out.write(0x80 | 127);
            for (int i = 7; i >= 0; i--) out.write((int) ((length >> (8 * i)) & 0xff));
        }
        byte[] mask = new byte[4];
        random.nextBytes(mask);
        out.write(mask);
        byte[] masked = new byte[length];
        for (int i = 0; i < length; i++) masked[i] = (byte) (payload[i] ^ mask[i & 3]);
        out.write(masked);
        out.flush();
    }
}
