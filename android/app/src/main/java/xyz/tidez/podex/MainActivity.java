package xyz.tidez.podex;

import android.Manifest;
import android.annotation.SuppressLint;
import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Intent;
import android.content.pm.PackageManager;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Insets;
import android.net.Uri;
import android.os.Build;
import android.os.Bundle;
import android.provider.Settings;
import android.view.View;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.webkit.JavascriptInterface;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.ProgressBar;
import android.widget.TextView;
import android.widget.Toast;

import java.util.ArrayList;
import java.util.List;
import java.util.Locale;

/**
 * Hosts the Podex PWA served by the user's own server inside a configured WebView.
 *
 * The native layer adds the things a browser tab cannot: remembered server address,
 * native error/retry screen, image picker for &lt;input type=file&gt;, deep links,
 * back-button history, edge-to-edge insets and a tiny JS bridge (PodexAndroid)
 * so the PWA Settings page can offer "change server".
 */
@SuppressWarnings("deprecation")
public class MainActivity extends Activity {
    static final String EXTRA_THREAD_ID = "podex_thread_id";
    private static final int REQUEST_FILE = 1001;
    private static final int REQUEST_SETUP = 1002;
    private static final int REQUEST_NOTIFICATIONS = 1003;
    private static volatile boolean activityAlive = false;

    private WebView webView;
    private View contentRoot;
    private View errorView;
    private TextView errorTitle;
    private TextView errorDetail;
    private ProgressBar progressBar;
    private String baseUrl = "";
    private String errorUrl = "";
    private String pendingThreadId = "";
    private ValueCallback<Uri[]> pendingFileCallback;
    private boolean connectingTunnel;
    private boolean resumedOnce;
    private boolean askedNotificationPermission;

    static boolean isActivityAlive() {
        return activityAlive;
    }

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        activityAlive = true;
        baseUrl = ServerConfig.getBaseUrl(this);
        pendingThreadId = threadIdFromIntent(getIntent());
        if (baseUrl.isEmpty()) {
            startActivity(new Intent(this, SetupActivity.class));
            finish();
            return;
        }
        setContentView(R.layout.activity_main);
        contentRoot = findViewById(R.id.content_root);
        webView = findViewById(R.id.webview);
        errorView = findViewById(R.id.error_view);
        errorTitle = findViewById(R.id.error_title);
        errorDetail = findViewById(R.id.error_detail);
        progressBar = findViewById(R.id.progress);

        applyInsets();
        applySystemBarAppearance();
        setupWebView();

        Button retryBtn = findViewById(R.id.error_retry);
        retryBtn.setOnClickListener(v -> retryConnection());
        Button changeBtn = findViewById(R.id.error_change);
        changeBtn.setOnClickListener(v -> openServerSetup());

        loadStartUrl();
    }

    @Override
    protected void onNewIntent(Intent intent) {
        super.onNewIntent(intent);
        setIntent(intent);
        baseUrl = ServerConfig.getBaseUrl(this);
        String threadId = threadIdFromIntent(intent);
        if (!baseUrl.isEmpty() && webView != null) {
            if (!threadId.isEmpty()) {
                pendingThreadId = threadId;
                if (ServerConfig.isSshEnabled(this) && !SshTunnel.isConnected() && !connectingTunnel) {
                    startTunnel(true);
                } else {
                    loadThreadUrl();
                }
            } else {
                loadStartUrl();
            }
        } else if (!threadId.isEmpty()) {
            pendingThreadId = threadId;
        }
    }

    @Override
    protected void onResume() {
        super.onResume();
        activityAlive = true;
        if (webView != null) {
            webView.onResume();
            // Dispatch both names: Podex for current assets, pocketdex for cached older shells.
            webView.evaluateJavascript(
                    "window.dispatchEvent(new Event('podex:visible'));"
                            + "window.dispatchEvent(new Event('pocketdex:visible'))", null);
        }
        boolean first = !resumedOnce;
        resumedOnce = true;
        if (!first && webView != null && ServerConfig.isSshEnabled(this)
                && !SshTunnel.isConnected() && !connectingTunnel) {
            // Android may have torn down the SSH session while we were in the background.
            if (errorView.getVisibility() == View.VISIBLE) startTunnel(true);
            else startTunnel(false);
        }
        if (ServerConfig.isNativeNotifyEnabled(this)) {
            if (!ServerConfig.getAuthToken(this).isEmpty()) NotificationService.start(this);
            if (!askedNotificationPermission && Build.VERSION.SDK_INT >= 33
                    && !NotificationService.canPostNotifications(this)) {
                askedNotificationPermission = true;
                requestNotificationPermission();
            }
        }
    }

    @Override
    protected void onPause() {
        if (webView != null) webView.onPause();
        super.onPause();
    }

    @Override
    protected void onDestroy() {
        if (pendingFileCallback != null) {
            pendingFileCallback.onReceiveValue(null);
            pendingFileCallback = null;
        }
        if (webView != null) {
            webView.stopLoading();
            webView.destroy();
            webView = null;
        }
        if (isFinishing()) {
            activityAlive = false;
            if (!NotificationService.isRunning()) SshTunnel.stop();
        }
        super.onDestroy();
    }

    @Override
    public void onConfigurationChanged(Configuration newConfig) {
        super.onConfigurationChanged(newConfig);
        applySystemBarAppearance();
        int bg = getColor(R.color.bg);
        if (contentRoot != null) contentRoot.setBackgroundColor(bg);
        if (errorView != null) errorView.setBackgroundColor(bg);
        if (webView != null) webView.setBackgroundColor(bg);
    }

    @Override
    public void onBackPressed() {
        if (webView != null && webView.canGoBack()) {
            webView.goBack();
            return;
        }
        super.onBackPressed();
    }

    // -- webview ---------------------------------------------------------

    @SuppressLint({"SetJavaScriptEnabled", "AddJavascriptInterface"})
    private void setupWebView() {
        WebSettings s = webView.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setDatabaseEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setSupportMultipleWindows(false);
        s.setJavaScriptCanOpenWindowsAutomatically(true);
        s.setUseWideViewPort(true);
        s.setLoadWithOverviewMode(false);
        s.setAllowFileAccess(false);
        s.setAllowContentAccess(false);
        s.setCacheMode(WebSettings.LOAD_DEFAULT);
        s.setUserAgentString(s.getUserAgentString() + " PodexAndroid/" + ServerConfig.appVersion(this));
        if (Build.VERSION.SDK_INT >= 33) {
            s.setAlgorithmicDarkeningAllowed(false);
        } else if (Build.VERSION.SDK_INT >= 29) {
            s.setForceDark(WebSettings.FORCE_DARK_OFF);
        }
        webView.setBackgroundColor(getColor(R.color.bg));
        webView.setOverScrollMode(View.OVER_SCROLL_NEVER);
        Bridge bridge = new Bridge();
        webView.addJavascriptInterface(bridge, "PodexAndroid");
        // Older cached web assets look for the pre-rename bridge name.
        webView.addJavascriptInterface(bridge, "PocketDexAndroid");

        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                return handleUri(request.getUrl());
            }

            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                if (errorView.getVisibility() != View.VISIBLE) progressBar.setVisibility(View.VISIBLE);
            }

            @Override
            public void onPageFinished(WebView view, String url) {
                progressBar.setVisibility(View.GONE);
            }

            @Override
            public void onReceivedError(WebView view, WebResourceRequest request, WebResourceError error) {
                if (request.isForMainFrame()) {
                    showError(request.getUrl().toString(), "无法连接到服务器",
                            String.valueOf(error.getDescription()));
                }
            }

            @Override
            public void onReceivedHttpError(WebView view, WebResourceRequest request, WebResourceResponse errorResponse) {
                if (request.isForMainFrame() && errorResponse.getStatusCode() >= 400) {
                    showError(request.getUrl().toString(), "服务器返回错误",
                            "HTTP " + errorResponse.getStatusCode() + " " + errorResponse.getReasonPhrase());
                }
            }

            @Override
            public boolean onRenderProcessGone(WebView view, RenderProcessGoneDetail detail) {
                // The renderer died; rebuild the activity with a fresh WebView.
                recreate();
                return true;
            }
        });

        webView.setWebChromeClient(new WebChromeClient() {
            @Override
            public void onProgressChanged(WebView view, int newProgress) {
                progressBar.setProgress(newProgress);
                if (newProgress >= 100) progressBar.setVisibility(View.GONE);
            }

            @Override
            public boolean onShowFileChooser(WebView view, ValueCallback<Uri[]> callback,
                                             FileChooserParams params) {
                if (pendingFileCallback != null) {
                    pendingFileCallback.onReceiveValue(null);
                    pendingFileCallback = null;
                }
                pendingFileCallback = callback;
                Intent intent;
                try {
                    intent = params.createIntent();
                } catch (Exception e) {
                    intent = null;
                }
                if (intent == null) {
                    intent = new Intent(Intent.ACTION_GET_CONTENT);
                    intent.addCategory(Intent.CATEGORY_OPENABLE);
                }
                // Respect the page's accept attribute; without one, allow any file.
                java.util.ArrayList<String> mimeTypes = new java.util.ArrayList<>();
                String[] acceptTypes = params.getAcceptTypes();
                if (acceptTypes != null) {
                    for (String raw : acceptTypes) {
                        if (raw == null) continue;
                        for (String part : raw.split(",")) {
                            String value = part.trim();
                            if (value.isEmpty()) continue;
                            if (value.startsWith(".")) {
                                String mapped = android.webkit.MimeTypeMap.getSingleton()
                                        .getMimeTypeFromExtension(value.substring(1).toLowerCase());
                                if (mapped != null) value = mapped;
                            }
                            if (!mimeTypes.contains(value)) mimeTypes.add(value);
                        }
                    }
                }
                if (mimeTypes.isEmpty()) {
                    intent.setType("*/*");
                } else if (mimeTypes.size() == 1) {
                    intent.setType(mimeTypes.get(0));
                } else {
                    intent.setType("*/*");
                    intent.putExtra(Intent.EXTRA_MIME_TYPES, mimeTypes.toArray(new String[0]));
                }
                intent.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, params.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE);
                try {
                    startActivityForResult(Intent.createChooser(intent, "选择文件"), REQUEST_FILE);
                    return true;
                } catch (ActivityNotFoundException e) {
                    pendingFileCallback = null;
                    callback.onReceiveValue(null);
                    return false;
                }
            }
        });

        webView.setDownloadListener((url, userAgent, contentDisposition, mimetype, contentLength) ->
                openExternal(Uri.parse(url)));
    }

    private void loadStartUrl() {
        if (ServerConfig.isSshEnabled(this)) {
            startTunnel(true);
            return;
        }
        SshTunnel.stop();
        loadWebStartUrl();
    }

    /**
     * Starts (or reuses) the built-in SSH tunnel in the background. When reloadOnSuccess
     * is true the WebView is pointed at the local forwarded address afterwards.
     */
    private void startTunnel(boolean reloadOnSuccess) {
        if (connectingTunnel) return;
        connectingTunnel = true;
        hideError();
        progressBar.setVisibility(View.VISIBLE);
        final String host = ServerConfig.getSshHost(this);
        final int port = ServerConfig.getSshPort(this);
        final String user = ServerConfig.getSshUser(this);
        final String targetHost = ServerConfig.getSshTargetHost(this);
        final int targetPort = ServerConfig.getSshTargetPort(this);
        final String targetUser = ServerConfig.getSshTargetUser(this);
        final String password = ServerConfig.getSshPassword(this);
        final String keyPem = ServerConfig.getSshPrivateKey(this);
        final int localPort = ServerConfig.getSshLocalPort(this);
        new Thread(() -> {
            try {
                SshTunnel.ensureStarted(getApplicationContext(), host, port, user,
                        targetHost, targetPort, targetUser, password, keyPem, localPort);
                runOnUiThread(() -> {
                    connectingTunnel = false;
                    if (isFinishing() || isDestroyed()) return;
                    if (reloadOnSuccess) loadWebStartUrl();
                    else if (errorView.getVisibility() == View.VISIBLE) loadWebStartUrl();
                });
            } catch (Exception error) {
                runOnUiThread(() -> {
                    connectingTunnel = false;
                    if (isFinishing() || isDestroyed()) return;
                    showError(baseUrl + "/", "SSH 通道连接失败", SshTunnel.describeError(error));
                });
            }
        }, "podex-ssh").start();
    }

    private void loadWebStartUrl() {
        String url = baseUrl + "/";
        String code = ServerConfig.consumePendingPairCode(this);
        String threadId = pendingThreadId;
        pendingThreadId = "";
        if (!code.isEmpty()) url = baseUrl + "/#/pair?code=" + Uri.encode(code);
        else if (!threadId.isEmpty()) url = baseUrl + "/#/chat?id=" + Uri.encode(threadId);
        hideError();
        progressBar.setVisibility(View.VISIBLE);
        webView.loadUrl(url);
    }

    private void loadThreadUrl() {
        String threadId = pendingThreadId;
        pendingThreadId = "";
        if (threadId.isEmpty()) return;
        hideError();
        progressBar.setVisibility(View.VISIBLE);
        webView.loadUrl(baseUrl + "/#/chat?id=" + Uri.encode(threadId));
    }

    private static String threadIdFromIntent(Intent intent) {
        if (intent == null) return "";
        String value = intent.getStringExtra(EXTRA_THREAD_ID);
        return value == null ? "" : value.trim();
    }

    // -- notification permission -----------------------------------------

    private void requestNotificationPermission() {
        if (Build.VERSION.SDK_INT >= 33 && !NotificationService.canPostNotifications(this)) {
            requestPermissions(new String[]{Manifest.permission.POST_NOTIFICATIONS}, REQUEST_NOTIFICATIONS);
        }
    }

    private void requestNotificationPermissionFromUser() {
        if (NotificationService.canPostNotifications(this)) return;
        if (Build.VERSION.SDK_INT >= 33) {
            if (askedNotificationPermission && !shouldShowRequestPermissionRationale(Manifest.permission.POST_NOTIFICATIONS)) {
                openNotificationSettings();
                return;
            }
            askedNotificationPermission = true;
            requestNotificationPermission();
        } else {
            openNotificationSettings();
        }
    }

    private void openNotificationSettings() {
        try {
            Intent intent = new Intent(Settings.ACTION_APP_NOTIFICATION_SETTINGS);
            intent.putExtra(Settings.EXTRA_APP_PACKAGE, getPackageName());
            startActivity(intent);
        } catch (Exception error) {
            try {
                Intent fallback = new Intent(Settings.ACTION_APPLICATION_DETAILS_SETTINGS,
                        Uri.parse("package:" + getPackageName()));
                startActivity(fallback);
            } catch (Exception ignored) {
                Toast.makeText(this, "无法打开系统通知设置", Toast.LENGTH_SHORT).show();
            }
        }
    }

    @Override
    public void onRequestPermissionsResult(int requestCode, String[] permissions, int[] grantResults) {
        super.onRequestPermissionsResult(requestCode, permissions, grantResults);
        if (requestCode == REQUEST_NOTIFICATIONS) {
            if (ServerConfig.isNativeNotifyEnabled(this) && !ServerConfig.getAuthToken(this).isEmpty()) {
                NotificationService.start(this);
            }
            if (webView != null) {
                webView.evaluateJavascript(
                        "window.dispatchEvent(new CustomEvent('podex:notify-permission'));"
                                + "window.dispatchEvent(new CustomEvent('pocketdex:notify-permission'))", null);
            }
        }
    }

    private void retryConnection() {
        if (ServerConfig.isSshEnabled(this)) {
            SshTunnel.stop();
            startTunnel(true);
            return;
        }
        String target = errorUrl != null && !errorUrl.isEmpty() ? errorUrl : (baseUrl + "/");
        hideError();
        progressBar.setVisibility(View.VISIBLE);
        webView.loadUrl(target);
    }

    private void showError(String failedUrl, String title, String detail) {
        errorUrl = failedUrl;
        errorTitle.setText(title);
        StringBuilder text = new StringBuilder(detail).append("\n").append(baseUrl);
        if (ServerConfig.isSshEnabled(this)) {
            text.append("\nSSH 网关: ").append(ServerConfig.getSshUser(this)).append("@")
                    .append(ServerConfig.getSshHost(this)).append(":").append(ServerConfig.getSshPort(this));
            String targetHost = ServerConfig.getSshTargetHost(this);
            if (!targetHost.isEmpty() && ServerConfig.getSshTargetPort(this) > 0) {
                String targetUser = ServerConfig.getSshTargetUser(this);
                if (targetUser.isEmpty()) targetUser = ServerConfig.getSshUser(this);
                text.append("\n目标服务器: ").append(targetUser).append("@")
                        .append(targetHost).append(":").append(ServerConfig.getSshTargetPort(this));
            }
        }
        errorDetail.setText(text.toString());
        progressBar.setVisibility(View.GONE);
        webView.setVisibility(View.GONE);
        errorView.setVisibility(View.VISIBLE);
    }

    private void hideError() {
        errorView.setVisibility(View.GONE);
        webView.setVisibility(View.VISIBLE);
    }

    private void openServerSetup() {
        Intent intent = new Intent(this, SetupActivity.class);
        intent.putExtra(SetupActivity.EXTRA_CHANGE, true);
        startActivityForResult(intent, REQUEST_SETUP);
    }

    /**
     * Routes navigations: the configured origin stays inside the WebView, podex:// (and
     * legacy pocketdex://) links go to the native setup flow, everything else opens in
     * the system browser.
     */
    private boolean handleUri(Uri uri) {
        if (uri == null) return false;
        String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
        if (scheme.equals("podex") || scheme.equals("pocketdex")) {
            Intent intent = new Intent(this, SetupActivity.class);
            intent.setAction(Intent.ACTION_VIEW);
            intent.setData(uri);
            startActivityForResult(intent, REQUEST_SETUP);
            return true;
        }
        if (scheme.equals("http") || scheme.equals("https")) {
            if (ServerConfig.originOf(uri).equals(ServerConfig.originOf(baseUrl))) return false;
            openExternal(uri);
            return true;
        }
        try {
            startActivity(new Intent(Intent.ACTION_VIEW, uri));
        } catch (ActivityNotFoundException ignored) {
            // Unknown scheme without a handler: ignore.
        }
        return true;
    }

    private void openExternal(Uri uri) {
        if (uri == null) return;
        try {
            Intent intent = new Intent(Intent.ACTION_VIEW, uri);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            startActivity(intent);
        } catch (ActivityNotFoundException e) {
            Toast.makeText(this, "没有可打开此链接的应用", Toast.LENGTH_SHORT).show();
        }
    }

    @Override
    protected void onActivityResult(int requestCode, int resultCode, Intent data) {
        if (requestCode == REQUEST_FILE) {
            if (pendingFileCallback == null) return;
            Uri[] results = null;
            if (resultCode == RESULT_OK && data != null) {
                if (data.getClipData() != null) {
                    List<Uri> uris = new ArrayList<>();
                    int count = data.getClipData().getItemCount();
                    for (int i = 0; i < count; i++) {
                        Uri item = data.getClipData().getItemAt(i).getUri();
                        if (item != null) uris.add(item);
                    }
                    if (!uris.isEmpty()) results = uris.toArray(new Uri[0]);
                } else if (data.getData() != null) {
                    results = new Uri[]{data.getData()};
                }
            }
            pendingFileCallback.onReceiveValue(results);
            pendingFileCallback = null;
            return;
        }
        if (requestCode == REQUEST_SETUP) {
            if (resultCode == RESULT_OK && webView != null) {
                String updated = ServerConfig.getBaseUrl(this);
                if (!updated.isEmpty()) baseUrl = updated;
                loadStartUrl();
            }
            return;
        }
        super.onActivityResult(requestCode, resultCode, data);
    }

    // -- system bars -----------------------------------------------------

    private void applyInsets() {
        if (Build.VERSION.SDK_INT < 30) return;
        getWindow().setDecorFitsSystemWindows(false);
        contentRoot.setOnApplyWindowInsetsListener((v, insets) -> {
            Insets bars = insets.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
            Insets ime = insets.getInsets(WindowInsets.Type.ime());
            v.setPadding(bars.left, bars.top, bars.right, Math.max(bars.bottom, ime.bottom));
            return WindowInsets.CONSUMED;
        });
    }

    private void applySystemBarAppearance() {
        boolean dark = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK)
                == Configuration.UI_MODE_NIGHT_YES;
        if (Build.VERSION.SDK_INT >= 30) {
            WindowInsetsController controller = getWindow().getInsetsController();
            if (controller != null) {
                int mask = WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS
                        | WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
                controller.setSystemBarsAppearance(dark ? 0 : mask, mask);
            }
        } else {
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

    // -- JS bridge -------------------------------------------------------

    /** Exposed to the PWA as window.PodexAndroid. */
    public class Bridge {
        @JavascriptInterface
        public boolean isAndroidApp() {
            return true;
        }

        @JavascriptInterface
        public String getVersion() {
            return ServerConfig.appVersion(MainActivity.this);
        }

        @JavascriptInterface
        public String getServerUrl() {
            return baseUrl;
        }

        @JavascriptInterface
        public void openServerSettings() {
            runOnUiThread(() -> {
                if (webView != null) openServerSetup();
            });
        }

        @JavascriptInterface
        public void reload() {
            runOnUiThread(() -> {
                if (webView != null) webView.reload();
            });
        }

        @JavascriptInterface
        public void openExternalUrl(String url) {
            if (url == null || url.isEmpty()) return;
            Uri uri = Uri.parse(url);
            String scheme = uri.getScheme() == null ? "" : uri.getScheme().toLowerCase(Locale.ROOT);
            if (!scheme.equals("http") && !scheme.equals("https")) return;
            runOnUiThread(() -> openExternal(uri));
        }

        // -- native lockscreen notifications -----------------------------

        @JavascriptInterface
        public void setAuthToken(String token) {
            final String clean = token == null ? "" : token.trim();
            final String previous = ServerConfig.getAuthToken(MainActivity.this);
            ServerConfig.setAuthToken(MainActivity.this, clean);
            runOnUiThread(() -> {
                if (clean.isEmpty()) {
                    NotificationService.stop(MainActivity.this);
                    return;
                }
                if (!clean.equals(previous) && NotificationService.isRunning()) {
                    NotificationService.stop(MainActivity.this);
                }
                if (ServerConfig.isNativeNotifyEnabled(MainActivity.this)) {
                    NotificationService.start(MainActivity.this);
                }
            });
        }

        @JavascriptInterface
        public boolean getNativeNotificationsEnabled() {
            return ServerConfig.isNativeNotifyEnabled(MainActivity.this);
        }

        @JavascriptInterface
        public void setNativeNotificationsEnabled(boolean enabled) {
            ServerConfig.setNativeNotifyEnabled(MainActivity.this, enabled);
            runOnUiThread(() -> {
                if (enabled) {
                    if (!ServerConfig.getAuthToken(MainActivity.this).isEmpty()) {
                        NotificationService.start(MainActivity.this);
                    }
                    requestNotificationPermissionFromUser();
                } else {
                    NotificationService.stop(MainActivity.this);
                }
            });
        }

        @JavascriptInterface
        public boolean areNativeNotificationsPermitted() {
            return NotificationService.canPostNotifications(MainActivity.this);
        }

        @JavascriptInterface
        public void requestNativeNotificationPermission() {
            runOnUiThread(MainActivity.this::requestNotificationPermissionFromUser);
        }

        @JavascriptInterface
        public boolean testNativeNotification() {
            return NotificationService.showTestNotification(MainActivity.this);
        }
    }
}