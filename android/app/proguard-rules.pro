# Keep the JavaScript bridge available to WebView pages.
-keepclassmembers class xyz.tidez.pocketdex.MainActivity$Bridge {
    @android.webkit.JavascriptInterface <methods>;
}