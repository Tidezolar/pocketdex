package xyz.tidez.podex;

import android.app.Activity;
import android.content.ClipData;
import android.content.ClipboardManager;
import android.content.Context;
import android.content.Intent;
import android.graphics.Color;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.text.InputType;
import android.util.Base64;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.ProgressBar;
import android.widget.TextView;

import org.json.JSONObject;

import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.ConnectException;
import java.net.HttpURLConnection;
import java.net.MalformedURLException;
import java.net.SocketTimeoutException;
import java.net.URL;
import java.net.UnknownHostException;
import java.nio.charset.StandardCharsets;
import java.util.Locale;

/**
 * First-run and "change server" screen: asks for the Podex server URL (and an optional
 * pairing code), checks GET /api/health, then persists the address and hands over to
 * {@link MainActivity}.
 *
 * Also the launcher entry and the handler for podex://setup and podex://pair links.
 */
public class SetupActivity extends Activity {
    public static final String EXTRA_CHANGE = "xyz.tidez.podex.extra.CHANGE";

    private EditText urlInput;
    private EditText codeInput;
    private Button connectBtn;
    private ProgressBar progress;
    private TextView statusText;
    private boolean connecting;
    private boolean fromApp;

    private CheckBox sshToggle;
    private View sshFields;
    private EditText sshHostInput;
    private EditText sshPortInput;
    private EditText sshUserInput;
    private EditText sshTargetHostInput;
    private EditText sshTargetPortInput;
    private EditText sshTargetUserInput;
    private EditText sshPasswordInput;
    private TextView sshKeyState;
    /** PEM private key currently loaded (from an ssh-pair link or saved config); empty when using password auth. */
    private String pendingSshKey = "";
    private String lastDirectUrl = "";

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        fromApp = getCallingActivity() != null;

        Intent intent = getIntent();
        Uri data = intent != null ? intent.getData() : null;
        boolean deepSetup = data != null && isDeepLinkScheme(data.getScheme()) && "setup".equalsIgnoreCase(data.getHost());
        boolean deepPair = data != null && isDeepLinkScheme(data.getScheme()) && "pair".equalsIgnoreCase(data.getHost());
        boolean changeMode = intent != null && intent.getBooleanExtra(EXTRA_CHANGE, false);
        String saved = ServerConfig.getBaseUrl(this);

        // Plain launcher tap with a configured server -> straight into the app.
        if (!fromApp && !changeMode && !deepSetup && !deepPair && !saved.isEmpty()) {
            startMain(false);
            finish();
            return;
        }

        setContentView(R.layout.activity_setup);
        applyInsets();
        applySystemBarAppearance();

        urlInput = findViewById(R.id.setup_url);
        codeInput = findViewById(R.id.setup_code);
        connectBtn = findViewById(R.id.setup_connect);
        progress = findViewById(R.id.setup_progress);
        statusText = findViewById(R.id.setup_status);
        TextView pasteBtn = findViewById(R.id.setup_paste);
        TextView footer = findViewById(R.id.setup_footer);
        sshToggle = findViewById(R.id.setup_ssh_toggle);
        sshFields = findViewById(R.id.setup_ssh_fields);
        sshHostInput = findViewById(R.id.setup_ssh_host);
        sshPortInput = findViewById(R.id.setup_ssh_port);
        sshUserInput = findViewById(R.id.setup_ssh_user);
        sshTargetHostInput = findViewById(R.id.setup_ssh_target_host);
        sshTargetPortInput = findViewById(R.id.setup_ssh_target_port);
        sshTargetUserInput = findViewById(R.id.setup_ssh_target_user);
        sshPasswordInput = findViewById(R.id.setup_ssh_password);
        sshKeyState = findViewById(R.id.setup_ssh_key_state);

        // Restore any previously used SSH gateway settings (fields stay hidden unless SSH mode is on).
        String savedSshHost = ServerConfig.getSshHost(this);
        if (!savedSshHost.isEmpty()) {
            sshHostInput.setText(savedSshHost);
            sshPortInput.setText(String.valueOf(ServerConfig.getSshPort(this)));
            sshUserInput.setText(ServerConfig.getSshUser(this));
            sshPasswordInput.setText(ServerConfig.getSshPassword(this));
            String savedTargetHost = ServerConfig.getSshTargetHost(this);
            if (!savedTargetHost.isEmpty()) {
                sshTargetHostInput.setText(savedTargetHost);
                sshTargetPortInput.setText(String.valueOf(ServerConfig.getSshTargetPort(this)));
                sshTargetUserInput.setText(ServerConfig.getSshTargetUser(this));
            }
            pendingSshKey = ServerConfig.getSshPrivateKey(this);
            updateSshKeyState();
        }

        String version = ServerConfig.appVersion(this);
        footer.setText(version.isEmpty()
                ? getString(R.string.setup_footer)
                : getString(R.string.setup_footer_version, version));

        pasteBtn.setOnClickListener(v -> pasteFromClipboard());
        connectBtn.setOnClickListener(v -> attemptConnect());
        codeInput.setOnEditorActionListener((v, actionId, event) -> {
            attemptConnect();
            return true;
        });
        sshToggle.setOnCheckedChangeListener((buttonView, isChecked) -> applySshMode(isChecked));

        if (!saved.isEmpty()) {
            urlInput.setText(saved);
            urlInput.setSelection(saved.length());
            codeInput.requestFocus();
        }
        if (ServerConfig.isSshEnabled(this)) {
            sshToggle.setChecked(true);
        }

        if (deepPair) {
            applyPairLink(data.toString());
            attemptConnect();
        } else if (deepSetup) {
            String url = data.getQueryParameter("url");
            if (url != null && !url.trim().isEmpty()) urlInput.setText(url.trim());
        }
    }

    /** Shows/hides the SSH gateway fields and keeps the server address in sync with SSH mode. */
    private void applySshMode(boolean enabled) {
        sshFields.setVisibility(enabled ? View.VISIBLE : View.GONE);
        urlInput.setEnabled(!enabled);
        String current = urlInput.getText().toString().trim();
        if (enabled) {
            if (!current.isEmpty() && !isLoopbackUrl(current)) lastDirectUrl = current;
            if (current.isEmpty() || !isLoopbackUrl(current)) {
                String local = "http://127.0.0.1:" + ServerConfig.DEFAULT_SSH_LOCAL_PORT;
                urlInput.setText(local);
                urlInput.setSelection(local.length());
            }
            updateSshKeyState();
        } else {
            if (isLoopbackUrl(current)) {
                String restore = lastDirectUrl;
                urlInput.setText(restore);
                if (!restore.isEmpty()) urlInput.setSelection(restore.length());
            }
            lastDirectUrl = "";
        }
    }

    private static boolean isLoopbackUrl(String value) {
        return value.startsWith("http://127.0.0.1") || value.startsWith("https://127.0.0.1")
                || value.startsWith("http://localhost") || value.startsWith("https://localhost");
    }

    private void updateSshKeyState() {
        boolean hasKey = pendingSshKey != null && !pendingSshKey.trim().isEmpty();
        sshKeyState.setText(hasKey ? R.string.setup_ssh_key_loaded : R.string.setup_ssh_key_none);
        sshKeyState.setTextColor(getColor(hasKey ? R.color.text2 : R.color.text3));
    }

    private static String decodeSshKey(String encoded) {
        try {
            byte[] raw = Base64.decode(encoded, Base64.URL_SAFE | Base64.NO_PADDING | Base64.NO_WRAP);
            String pem = new String(raw, StandardCharsets.UTF_8);
            return pem.contains("PRIVATE KEY") ? pem : null;
        } catch (Exception error) {
            return null;
        }
    }

    private void pasteFromClipboard() {
        ClipboardManager cm = (ClipboardManager) getSystemService(Context.CLIPBOARD_SERVICE);
        if (cm == null || !cm.hasPrimaryClip()) return;
        ClipData clip = cm.getPrimaryClip();
        if (clip == null || clip.getItemCount() == 0) return;
        CharSequence text = clip.getItemAt(0).coerceToText(this);
        if (text == null) return;
        String value = text.toString().trim();
        if (value.isEmpty()) return;
        if (applyPairLink(value)) {
            showStatus("已识别配对链接，正在连接…", false);
            attemptConnect();
            return;
        }
        urlInput.setText(value);
        urlInput.setSelection(urlInput.getText().length());
    }

    /**
     * Recognizes pairing links printed by `podex pair` / `podex ssh-pair`:
     *   podex://pair?url=http%3A%2F%2Fhost%3A8790&code=ABCD1234
     *   podex://pair?url=http%3A%2F%2F127.0.0.1%3A18790&code=ABCD1234&ssh_host=...&ssh_port=...&ssh_user=...&ssh_key=...
     *   http://host:8790/#/pair?code=ABCD1234
     * and fills the server address, pairing code and (when present) the SSH gateway fields.
     */
    private static boolean isDeepLinkScheme(String scheme) {
        return "podex".equalsIgnoreCase(scheme) || "pocketdex".equalsIgnoreCase(scheme);
    }

    private boolean applyPairLink(String text) {
        Uri uri;
        try {
            uri = Uri.parse(text);
        } catch (Exception e) {
            return false;
        }
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        if (isDeepLinkScheme(scheme) && "pair".equalsIgnoreCase(uri.getHost())) {
            String url = uri.getQueryParameter("url");
            String code = uri.getQueryParameter("code");
            String sshHost = uri.getQueryParameter("ssh_host");
            if (sshHost != null && !sshHost.trim().isEmpty()) {
                // SSH tunnel pairing link generated by `podex ssh-pair`.
                sshHostInput.setText(sshHost.trim());
                int port = ServerConfig.DEFAULT_SSH_PORT;
                String portText = uri.getQueryParameter("ssh_port");
                if (portText != null && !portText.trim().isEmpty()) {
                    try {
                        int parsed = Integer.parseInt(portText.trim());
                        if (parsed > 0 && parsed <= 65535) port = parsed;
                    } catch (NumberFormatException ignored) {
                        // Keep the default SSH port.
                    }
                }
                sshPortInput.setText(String.valueOf(port));
                String sshUser = uri.getQueryParameter("ssh_user");
                if (sshUser != null && !sshUser.trim().isEmpty()) sshUserInput.setText(sshUser.trim());
                // Optional second hop: gateway is a jump host and the target sshd sits behind it.
                String sshTargetHost = uri.getQueryParameter("ssh_target_host");
                if (sshTargetHost != null && !sshTargetHost.trim().isEmpty()) {
                    sshTargetHostInput.setText(sshTargetHost.trim());
                    int targetPort = ServerConfig.DEFAULT_SSH_PORT;
                    String targetPortText = uri.getQueryParameter("ssh_target_port");
                    if (targetPortText != null && !targetPortText.trim().isEmpty()) {
                        try {
                            int parsed = Integer.parseInt(targetPortText.trim());
                            if (parsed > 0 && parsed <= 65535) targetPort = parsed;
                        } catch (NumberFormatException ignored) {
                            // Keep the default SSH port.
                        }
                    }
                    sshTargetPortInput.setText(String.valueOf(targetPort));
                    String sshTargetUser = uri.getQueryParameter("ssh_target_user");
                    sshTargetUserInput.setText(sshTargetUser == null ? "" : sshTargetUser.trim());
                } else {
                    sshTargetHostInput.setText("");
                    sshTargetPortInput.setText("");
                    sshTargetUserInput.setText("");
                }
                String sshKey = uri.getQueryParameter("ssh_key");
                pendingSshKey = "";
                if (sshKey != null && !sshKey.trim().isEmpty()) {
                    String pem = decodeSshKey(sshKey.trim());
                    if (pem != null) pendingSshKey = pem;
                }
                if (url != null && !url.trim().isEmpty()) urlInput.setText(url.trim());
                if (code != null && !code.trim().isEmpty()) codeInput.setText(code.trim().toUpperCase(Locale.ROOT));
                updateSshKeyState();
                lastDirectUrl = "";
                if (!sshToggle.isChecked()) sshToggle.setChecked(true);
                else applySshMode(true);
                return url != null && !url.trim().isEmpty();
            }
            // Direct pairing link: leave SSH mode so the remote URL stays editable.
            if (sshToggle.isChecked()) sshToggle.setChecked(false);
            if (url != null && !url.trim().isEmpty()) urlInput.setText(url.trim());
            if (code != null && !code.trim().isEmpty()) codeInput.setText(code.trim().toUpperCase(Locale.ROOT));
            return url != null && !url.trim().isEmpty();
        }
        if (scheme.equals("http") || scheme.equals("https")) {
            String code = uri.getQueryParameter("code");
            if ((code == null || code.trim().isEmpty()) && uri.getFragment() != null) {
                String fragment = uri.getFragment();
                int index = fragment.indexOf("code=");
                if (index >= 0) {
                    code = fragment.substring(index + 5);
                    int amp = code.indexOf('&');
                    if (amp >= 0) code = code.substring(0, amp);
                }
            }
            if (code == null || code.trim().isEmpty()) return false;
            if (sshToggle.isChecked()) sshToggle.setChecked(false);
            String base = uri.getScheme() + "://" + uri.getEncodedAuthority();
            urlInput.setText(base);
            codeInput.setText(code.trim().toUpperCase(Locale.ROOT));
            return true;
        }
        return false;
    }

    private void attemptConnect() {
        if (connecting) return;
        String raw = urlInput.getText().toString();
        String code = codeInput.getText().toString().replaceAll("\\s+", "").toUpperCase(Locale.ROOT);
        boolean sshMode = sshToggle != null && sshToggle.isChecked();
        String sshHost = "";
        int sshPort = 0;
        String sshUser = "";
        String sshTargetHost = "";
        int sshTargetPort = 0;
        String sshTargetUser = "";
        String sshPassword = "";
        String sshKey = "";
        int sshLocalPort = 0;
        final String base;
        if (sshMode) {
            sshHost = sshHostInput.getText().toString().trim();
            if (sshHost.isEmpty()) {
                showStatus(getString(R.string.setup_ssh_invalid_host), true);
                sshHostInput.requestFocus();
                return;
            }
            String portText = sshPortInput.getText().toString().trim();
            int parsedPort = -1;
            try {
                parsedPort = Integer.parseInt(portText);
            } catch (NumberFormatException ignored) {
                // Reported below.
            }
            if (parsedPort < 1 || parsedPort > 65535) {
                showStatus(getString(R.string.setup_ssh_invalid_port), true);
                sshPortInput.requestFocus();
                return;
            }
            sshPort = parsedPort;
            sshUser = sshUserInput.getText().toString().trim();
            if (sshUser.isEmpty()) {
                showStatus(getString(R.string.setup_ssh_invalid_user), true);
                sshUserInput.requestFocus();
                return;
            }
            // Optional second hop (gateway is a jump host; target sshd is reached from it).
            sshTargetHost = sshTargetHostInput.getText().toString().trim();
            String targetPortText = sshTargetPortInput.getText().toString().trim();
            if (!sshTargetHost.isEmpty()) {
                int parsedTargetPort = 22;
                if (!targetPortText.isEmpty()) {
                    try {
                        parsedTargetPort = Integer.parseInt(targetPortText);
                    } catch (NumberFormatException ignored) {
                        parsedTargetPort = -1;
                    }
                }
                if (parsedTargetPort < 1 || parsedTargetPort > 65535) {
                    showStatus(getString(R.string.setup_ssh_invalid_target_port), true);
                    sshTargetPortInput.requestFocus();
                    return;
                }
                sshTargetPort = parsedTargetPort;
                sshTargetUser = sshTargetUserInput.getText().toString().trim();
                if (sshTargetUser.isEmpty()) sshTargetUser = sshUser;
            } else if (!targetPortText.isEmpty()) {
                showStatus(getString(R.string.setup_ssh_invalid_target_host), true);
                sshTargetHostInput.requestFocus();
                return;
            }
            sshPassword = sshPasswordInput.getText().toString();
            sshKey = pendingSshKey == null ? "" : pendingSshKey;
            if (sshKey.isEmpty() && sshPassword.isEmpty()) {
                showStatus(getString(R.string.setup_ssh_invalid_credentials), true);
                sshPasswordInput.requestFocus();
                return;
            }
            sshLocalPort = ServerConfig.DEFAULT_SSH_LOCAL_PORT;
            try {
                String candidate = raw.trim();
                if (candidate.isEmpty()) candidate = "http://127.0.0.1:" + ServerConfig.DEFAULT_SSH_LOCAL_PORT;
                if (!candidate.matches("(?i)^[a-z][a-z0-9+.-]*://.*")) candidate = "http://" + candidate;
                int parsedLocal = Uri.parse(candidate).getPort();
                if (parsedLocal >= 1024 && parsedLocal <= 65535) sshLocalPort = parsedLocal;
            } catch (Exception ignored) {
                // Keep the default local forwarding port.
            }
            base = "http://127.0.0.1:" + sshLocalPort;
        } else {
            try {
                base = ServerConfig.normalizeBaseUrl(raw);
            } catch (IllegalArgumentException error) {
                showStatus(error.getMessage(), true);
                urlInput.requestFocus();
                return;
            }
        }
        if (!code.isEmpty() && code.length() != 8) {
            showStatus("配对码为 8 位字符，请检查后重试（也可以留空稍后在应用内输入）", true);
            codeInput.requestFocus();
            return;
        }
        final String fSshHost = sshHost;
        final int fSshPort = sshPort;
        final String fSshUser = sshUser;
        final String fSshTargetHost = sshTargetHost;
        final int fSshTargetPort = sshTargetPort;
        final String fSshTargetUser = sshTargetUser;
        final String fSshPassword = sshPassword;
        final String fSshKey = sshKey;
        final int fSshLocalPort = sshLocalPort;
        final boolean fSshMode = sshMode;
        if (!fSshMode) SshTunnel.stop();
        setConnecting(true);
        showStatus(fSshMode ? getString(R.string.setup_ssh_connecting) : "正在连接 " + base + " …", false);

        new Thread(() -> {
            if (fSshMode) {
                try {
                    SshTunnel.ensureStarted(getApplicationContext(), fSshHost, fSshPort, fSshUser,
                            fSshTargetHost, fSshTargetPort, fSshTargetUser,
                            fSshPassword, fSshKey, fSshLocalPort);
                } catch (Exception error) {
                    String message = SshTunnel.describeError(error);
                    runOnUiThread(() -> {
                        if (isFinishing() || isDestroyed()) return;
                        setConnecting(false);
                        showStatus(message, true);
                    });
                    return;
                }
            }
            ProbeResult result = probe(base);
            // Keep the tunnel open on success: MainActivity reuses this SSH session right away.
            if (!result.ok) SshTunnel.stop();
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                setConnecting(false);
                if (!result.ok) {
                    showStatus(result.error, true);
                    return;
                }
                if (fSshMode) {
                    ServerConfig.saveSshConfig(this, true, fSshHost, fSshPort, fSshUser,
                            fSshTargetHost, fSshTargetPort, fSshTargetUser,
                            fSshPassword, fSshKey, fSshLocalPort);
                } else {
                    ServerConfig.setSshEnabled(this, false);
                }
                ServerConfig.setBaseUrl(this, base);
                ServerConfig.setPendingPairCode(this, code);
                String detail = "已连接" + (result.version.isEmpty() ? "" : " · Podex v" + result.version)
                        + (fSshMode ? (fSshTargetHost.isEmpty() ? "（SSH 通道）" : "（SSH 通道 · 经跳板机）") : "");
                if (!result.appServerConnected) detail += "（Codex app-server 暂未连接，进入应用后可在设置页刷新状态）";
                showStatus(detail, false);
                if (fromApp) {
                    setResult(RESULT_OK, new Intent().putExtra("base_url", base));
                    finish();
                } else {
                    startMain(true);
                    finish();
                }
            });
        }, "podex-probe").start();
    }

    private void setConnecting(boolean value) {
        connecting = value;
        connectBtn.setEnabled(!value);
        connectBtn.setText(value ? R.string.setup_connecting : R.string.setup_connect);
        progress.setVisibility(value ? View.VISIBLE : View.GONE);
    }

    private void showStatus(String message, boolean error) {
        statusText.setVisibility(View.VISIBLE);
        statusText.setText(message);
        statusText.setTextColor(getColor(error ? R.color.red : R.color.text2));
    }

    private void startMain(boolean bringToFront) {
        Intent intent = new Intent(this, MainActivity.class);
        if (bringToFront) {
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TOP);
        }
        startActivity(intent);
    }

    private static final class ProbeResult {
        boolean ok;
        String version = "";
        boolean appServerConnected;
        String error = "";
    }

    private ProbeResult probe(String base) {
        ProbeResult result = new ProbeResult();
        HttpURLConnection conn = null;
        try {
            URL url = new URL(base + "/api/health");
            conn = (HttpURLConnection) url.openConnection();
            conn.setConnectTimeout(6000);
            conn.setReadTimeout(8000);
            conn.setInstanceFollowRedirects(false);
            conn.setRequestMethod("GET");
            conn.setRequestProperty("Accept", "application/json");
            conn.setRequestProperty("User-Agent", "PodexAndroid/" + ServerConfig.appVersion(this));
            int status = conn.getResponseCode();
            InputStream stream = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String body = stream == null ? "" : readAll(stream);
            if (status != 200) {
                result.error = "服务器返回 HTTP " + status + "，请确认地址是 Podex 服务";
                return result;
            }
            JSONObject obj = new JSONObject(body);
            if (obj.has("ok") && !obj.optBoolean("ok", false)) {
                result.error = "服务器报告不健康，请检查服务日志";
                return result;
            }
            result.version = obj.optString("version", "");
            JSONObject appServer = obj.optJSONObject("app_server");
            result.appServerConnected = appServer != null && appServer.optBoolean("connected", false);
            result.ok = true;
            return result;
        } catch (MalformedURLException e) {
            result.error = "服务器地址格式不正确";
        } catch (SocketTimeoutException e) {
            result.error = "连接超时，请检查地址、端口与网络（是否在同一 Tailscale / VPN 或代理后）";
        } catch (UnknownHostException e) {
            result.error = "找不到主机，请检查服务器地址是否正确";
        } catch (ConnectException e) {
            result.error = "无法建立连接，请确认服务已启动且端口可访问";
        } catch (Exception e) {
            result.error = "连接失败：" + e.getClass().getSimpleName() + (e.getMessage() == null ? "" : " · " + e.getMessage());
        } finally {
            if (conn != null) conn.disconnect();
        }
        return result;
    }

    private static String readAll(InputStream stream) throws Exception {
        try (InputStream in = stream; ByteArrayOutputStream out = new ByteArrayOutputStream()) {
            byte[] buffer = new byte[4096];
            int read;
            while ((read = in.read(buffer)) != -1) out.write(buffer, 0, read);
            return out.toString(StandardCharsets.UTF_8.name());
        }
    }

    private void applyInsets() {
        if (Build.VERSION.SDK_INT < 30) return;
        getWindow().setDecorFitsSystemWindows(false);
        View root = findViewById(R.id.setup_root);
        final int padLeft = root.getPaddingLeft();
        final int padTop = root.getPaddingTop();
        final int padRight = root.getPaddingRight();
        final int padBottom = root.getPaddingBottom();
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            Insets ime = insets.getInsets(WindowInsets.Type.ime());
            v.setPadding(padLeft + bars.left, padTop + bars.top, padRight + bars.right,
                    padBottom + Math.max(bars.bottom, ime.bottom));
            return WindowInsets.CONSUMED;
        });
    }

    private void applySystemBarAppearance() {
        boolean dark = (getResources().getConfiguration().uiMode & android.content.res.Configuration.UI_MODE_NIGHT_MASK)
                == android.content.res.Configuration.UI_MODE_NIGHT_YES;
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController controller = getWindow().getInsetsController();
            if (controller != null) {
                int mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                controller.setSystemBarsAppearance(dark ? 0 : mask, mask);
            }
        } else {
            if (Build.VERSION.SDK_INT >= 28) {
                getWindow().setStatusBarColor(getColor(R.color.bg));
                getWindow().setNavigationBarColor(getColor(R.color.bg));
            }
            View decor = getWindow().getDecorView();
            int flags = decor.getSystemUiVisibility();
            if (!dark) {
                flags |= View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR;
                if (Build.VERSION.SDK_INT >= 27) flags |= View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR;
            } else {
                flags &= ~(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
            }
            decor.setSystemUiVisibility(flags);
        }
    }
}