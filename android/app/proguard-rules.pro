# Keep the JavaScript bridge available to WebView pages.
-keepclassmembers class xyz.tidez.podex.MainActivity$Bridge {
    @android.webkit.JavascriptInterface <methods>;
}