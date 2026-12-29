package xyz.tidez.pocketdex;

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
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.widget.Button;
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
 * First-run and "change server" screen: asks for the PocketDex server URL (and an optional
 * pairing code), checks GET /api/health, then persists the address and hands over to
 * {@link MainActivity}.
 *
 * Also the launcher entry and the handler for pocketdex://setup and pocketdex://pair links.
 */
public class SetupActivity extends Activity {
    public static final String EXTRA_CHANGE = "xyz.tidez.pocketdex.extra.CHANGE";

    private EditText urlInput;
    private EditText codeInput;
    private Button connectBtn;
    private ProgressBar progress;
    private TextView statusText;
    private boolean connecting;
    private boolean fromApp;

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        fromApp = getCallingActivity() != null;

        Intent intent = getIntent();
        Uri data = intent != null ? intent.getData() : null;
        boolean deepSetup = data != null && "pocketdex".equalsIgnoreCase(data.getScheme()) && "setup".equalsIgnoreCase(data.getHost());
        boolean deepPair = data != null && "pocketdex".equalsIgnoreCase(data.getScheme()) && "pair".equalsIgnoreCase(data.getHost());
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

        if (!saved.isEmpty()) {
            urlInput.setText(saved);
            urlInput.setSelection(saved.length());
            codeInput.requestFocus();
        }

        if (deepPair) {
            String url = data.getQueryParameter("url");
            String code = data.getQueryParameter("code");
            if (url != null && !url.trim().isEmpty()) urlInput.setText(url.trim());
            if (code != null && !code.trim().isEmpty()) codeInput.setText(code.trim().toUpperCase(Locale.ROOT));
            attemptConnect();
        } else if (deepSetup) {
            String url = data.getQueryParameter("url");
            if (url != null && !url.trim().isEmpty()) urlInput.setText(url.trim());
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
     * Recognizes pairing links printed by `pocketdex pair`:
     *   pocketdex://pair?url=http%3A%2F%2Fhost%3A8790&code=ABCD1234
     *   http://host:8790/#/pair?code=ABCD1234
     * and fills the server address and pairing code fields.
     */
    private boolean applyPairLink(String text) {
        Uri uri;
        try {
            uri = Uri.parse(text);
        } catch (Exception e) {
            return false;
        }
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        if (scheme.equals("pocketdex") && "pair".equalsIgnoreCase(uri.getHost())) {
            String url = uri.getQueryParameter("url");
            String code = uri.getQueryParameter("code");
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
        final String base;
        try {
            base = ServerConfig.normalizeBaseUrl(raw);
        } catch (IllegalArgumentException error) {
            showStatus(error.getMessage(), true);
            urlInput.requestFocus();
            return;
        }
        if (!code.isEmpty() && code.length() != 8) {
            showStatus("配对码为 8 位字符，请检查后重试（也可以留空稍后在应用内输入）", true);
            codeInput.requestFocus();
            return;
        }
        setConnecting(true);
        showStatus("正在连接 " + base + " …", false);

        new Thread(() -> {
            ProbeResult result = probe(base);
            runOnUiThread(() -> {
                if (isFinishing() || isDestroyed()) return;
                setConnecting(false);
                if (!result.ok) {
                    showStatus(result.error, true);
                    return;
                }
                ServerConfig.setBaseUrl(this, base);
                ServerConfig.setPendingPairCode(this, code);
                String detail = "已连接" + (result.version.isEmpty() ? "" : " · PocketDex v" + result.version);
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
        }, "pocketdex-probe").start();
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
            conn.setRequestProperty("User-Agent", "PocketDexAndroid/" + ServerConfig.appVersion(this));
            int status = conn.getResponseCode();
            InputStream stream = status >= 400 ? conn.getErrorStream() : conn.getInputStream();
            String body = stream == null ? "" : readAll(stream);
            if (status != 200) {
                result.error = "服务器返回 HTTP " + status + "，请确认地址是 PocketDex 服务";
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