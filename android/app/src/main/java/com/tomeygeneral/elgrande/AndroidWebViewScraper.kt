package com.tomeygeneral.elgrande

import android.annotation.SuppressLint
import android.content.Context
import android.os.Handler
import android.os.Looper
import android.util.Log
import android.view.View
import android.webkit.CookieManager
import android.webkit.WebResourceError
import android.webkit.WebResourceRequest
import android.webkit.WebSettings
import android.webkit.WebView
import android.webkit.WebViewClient
import org.json.JSONArray
import org.json.JSONObject
import java.net.URLEncoder
import java.util.concurrent.CountDownLatch
import java.util.concurrent.TimeUnit
import java.util.concurrent.atomic.AtomicReference

/**
 * Native Android Chromium WebView scraper for Google Maps.
 *
 * Uses Android's built-in Chromium WebView off-screen with a desktop viewport and
 * desktop Chrome user-agent so Google Maps serves the exact same DOM structure as
 * desktop Playwright (`div[role="feed"]`, `a[href*="/maps/place/"]`, `h1`,
 * `button[data-item-id^="phone:"]`, `a[data-item-id="authority"]`), without shipping
 * a 300 MB external browser binary.
 */
object AndroidWebViewScraper {
    private const val TAG = "ElGrandeScraper"
    private const val DESKTOP_UA =
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"

    @Volatile
    private var appContext: Context? = null

    private val mainHandler = Handler(Looper.getMainLooper())
    private val scrapeLock = Any()

    @Volatile
    private var sharedWebView: WebView? = null

    @JvmStatic
    fun init(context: Context) {
        appContext = context.applicationContext
    }

    @JvmStatic
    fun isAvailable(): Boolean = appContext != null

    @SuppressLint("SetJavaScriptEnabled")
    private fun ensureWebViewOnMain(): WebView {
        sharedWebView?.let { return it }
        val ctx = appContext ?: throw IllegalStateException("AndroidWebViewScraper not initialized")
        val wv = WebView(ctx)
        wv.settings.apply {
            javaScriptEnabled = true
            domStorageEnabled = true
            databaseEnabled = true
            userAgentString = DESKTOP_UA
            loadsImagesAutomatically = false
            blockNetworkImage = true
            useWideViewPort = true
            loadWithOverviewMode = true
            cacheMode = WebSettings.LOAD_DEFAULT
            mixedContentMode = WebSettings.MIXED_CONTENT_COMPATIBILITY_MODE
            mediaPlaybackRequiresUserGesture = true
        }
        try {
            val cm = CookieManager.getInstance()
            cm.setAcceptCookie(true)
            cm.setAcceptThirdPartyCookies(wv, true)
        } catch (_: Throwable) {
        }
        val widthSpec = View.MeasureSpec.makeMeasureSpec(1280, View.MeasureSpec.EXACTLY)
        val heightSpec = View.MeasureSpec.makeMeasureSpec(900, View.MeasureSpec.EXACTLY)
        wv.measure(widthSpec, heightSpec)
        wv.layout(0, 0, 1280, 900)
        wv.webViewClient = object : WebViewClient() {
            override fun shouldOverrideUrlLoading(view: WebView?, request: WebResourceRequest?): Boolean {
                val u = request?.url?.toString() ?: return false
                // Stay inside HTTP/HTTPS pages only; block intent:// or maps:// redirects
                return !(u.startsWith("https://") || u.startsWith("http://"))
            }

            override fun onReceivedError(
                view: WebView?,
                request: WebResourceRequest?,
                error: WebResourceError?
            ) {
                if (request?.isForMainFrame == true) {
                    Log.w(TAG, "WebView frame error: ${error?.description}")
                }
            }
        }
        sharedWebView = wv
        return wv
    }

    private fun runOnMainSync(timeoutSec: Long = 10L, block: () -> Unit) {
        if (Looper.myLooper() == Looper.getMainLooper()) {
            block()
            return
        }
        val latch = CountDownLatch(1)
        val err = AtomicReference<Throwable?>(null)
        mainHandler.post {
            try {
                block()
            } catch (t: Throwable) {
                err.set(t)
            } finally {
                latch.countDown()
            }
        }
        latch.await(timeoutSec, TimeUnit.SECONDS)
        err.get()?.let { throw it }
    }

    private fun loadUrlSync(url: String) {
        runOnMainSync(12L) {
            val wv = ensureWebViewOnMain()
            wv.stopLoading()
            wv.loadUrl(url)
        }
    }

    private fun evalJsJson(script: String, timeoutSec: Long = 8L): String {
        val resultRef = AtomicReference<String>("")
        val latch = CountDownLatch(1)
        mainHandler.post {
            try {
                val wv = ensureWebViewOnMain()
                wv.evaluateJavascript(script) { value ->
                    resultRef.set(value ?: "")
                    latch.countDown()
                }
            } catch (t: Throwable) {
                Log.w(TAG, "evaluateJavascript failed: ${t.message}")
                latch.countDown()
            }
        }
        latch.await(timeoutSec, TimeUnit.SECONDS)
        val raw = resultRef.get().trim()
        if (raw.isEmpty() || raw == "null" || raw == "undefined") return ""
        return try {
            // evaluateJavascript returns a JSON-encoded string when JS returns a string
            if (raw.startsWith("\"") && raw.endsWith("\"")) {
                JSONObject("{\"v\":$raw}").getString("v")
            } else {
                raw
            }
        } catch (_: Throwable) {
            raw
        }
    }

    private fun sleepQuiet(ms: Long) {
        try {
            Thread.sleep(ms)
        } catch (_: InterruptedException) {
            Thread.currentThread().interrupt()
        }
    }

    private val CHECK_PAGE_STATE_JS = """
        (function() {
          try {
            var href = String(location.href || '');
            var body = (document.body && document.body.innerText) ? document.body.innerText : '';
            var low = body.toLowerCase();
            if (href.indexOf('consent.google') >= 0 || low.indexOf('before you continue to google') >= 0) {
              var btns = document.querySelectorAll('button, input[type="submit"]');
              for (var i = 0; i < btns.length; i++) {
                var t = (btns[i].innerText || btns[i].value || btns[i].getAttribute('aria-label') || '').toLowerCase();
                if (t.indexOf('accept all') >= 0 || t.indexOf('i agree') >= 0 || t.indexOf('reject all') >= 0) {
                  btns[i].click();
                  return JSON.stringify({state: 'consent_clicked', url: href});
                }
              }
            }
            if (href.indexOf('/sorry/') >= 0 || low.indexOf('unusual traffic from your computer') >= 0 || low.indexOf('detect unusual traffic') >= 0) {
              return JSON.stringify({state: 'blocked', url: href});
            }
            var feed = document.querySelector('div[role="feed"]');
            var placeLinks = document.querySelectorAll('a[href*="/maps/place/"]');
            if (feed || placeLinks.length > 0) {
              return JSON.stringify({state: 'list', count: placeLinks.length, url: href});
            }
            var h1 = document.querySelector('h1');
            if (href.indexOf('/maps/place/') >= 0 && h1 && (h1.textContent || '').trim().length > 0) {
              return JSON.stringify({state: 'single', url: href});
            }
            if (low.indexOf("can't find") >= 0 || low.indexOf('no results found') >= 0) {
              return JSON.stringify({state: 'empty', url: href});
            }
            return JSON.stringify({state: 'loading', url: href});
          } catch (e) {
            return JSON.stringify({state: 'error', error: String(e)});
          }
        })();
    """.trimIndent()

    private val HARVEST_AND_SCROLL_JS = """
        (function() {
          try {
            var items = [];
            var seen = {};
            var anchors = document.querySelectorAll('a[href*="/maps/place/"]');
            for (var i = 0; i < anchors.length; i++) {
              var a = anchors[i];
              var href = a.href || a.getAttribute('href') || '';
              if (href.indexOf('/maps/place/') < 0) continue;
              if (seen[href]) continue;
              seen[href] = true;
              var label = (a.getAttribute('aria-label') || a.textContent || '').trim();
              items.push({name: label || 'Unnamed business', url: href});
            }
            var feed = document.querySelector('div[role="feed"]');
            var reachedEnd = false;
            if (feed) {
              feed.scrollTop = feed.scrollHeight;
              var txt = (feed.innerText || '').toLowerCase();
              if (txt.indexOf("you've reached the end of the list") >= 0) {
                reachedEnd = true;
              }
            }
            return JSON.stringify({items: items, reachedEnd: reachedEnd});
          } catch (e) {
            return JSON.stringify({items: [], reachedEnd: true, error: String(e)});
          }
        })();
    """.trimIndent()

    private val CARD_READ_JS = """
        (function() {
          try {
            var href = String(location.href || '');
            var bodyLow = ((document.body && document.body.innerText) || '').toLowerCase();
            if (href.indexOf('/sorry/') >= 0 || bodyLow.indexOf('unusual traffic from your computer') >= 0) {
              return JSON.stringify({blocked: true, url: href});
            }
            var txt = function(sel) {
              var el = document.querySelector(sel);
              return el ? (el.textContent || '').trim() : '';
            };
            var h1 = txt('h1');
            if (!h1) {
              return JSON.stringify({ready: false, url: href});
            }
            var phoneBtn = document.querySelector('button[data-item-id^="phone:tel:"]') ||
                           document.querySelector('button[data-item-id^="phone:"]');
            var phoneId = phoneBtn ? (phoneBtn.getAttribute('data-item-id') || '') : '';
            var phoneText = phoneBtn ? (phoneBtn.textContent || '').trim() : '';
            var addrBtn = document.querySelector('button[data-item-id="address"]');
            var siteLink = document.querySelector('a[data-item-id="authority"]');
            var catBtn = document.querySelector('button[jsaction*="category"]');
            var ratingEl = document.querySelector('div.F7nice');
            var openEl = document.querySelector('span[aria-label*="Open"], span[aria-label*="Closed"]');
            return JSON.stringify({
              ready: true,
              blocked: false,
              name: h1,
              category: catBtn ? (catBtn.textContent || '').trim() : '',
              address: addrBtn ? (addrBtn.textContent || '').trim() : '',
              phone_text: phoneText,
              phone_id: phoneId,
              website: siteLink ? (siteLink.getAttribute('href') || '').trim() : '',
              rating_blob: ratingEl ? (ratingEl.textContent || '').trim() : '',
              open_label: openEl ? (openEl.getAttribute('aria-label') || openEl.textContent || '').trim() : '',
              maps_url: href
            });
          } catch (e) {
            return JSON.stringify({ready: false, error: String(e)});
          }
        })();
    """.trimIndent()

    private fun extractPlaceSync(url: String, fallbackName: String): JSONObject? {
        loadUrlSync(url)
        val deadline = System.currentTimeMillis() + 12_000L
        var lastParsed: JSONObject? = null
        while (System.currentTimeMillis() < deadline) {
            sleepQuiet(600L)
            val raw = evalJsJson(CARD_READ_JS)
            if (raw.isBlank()) continue
            try {
                val obj = JSONObject(raw)
                if (obj.optBoolean("blocked", false)) {
                    return obj
                }
                if (obj.optBoolean("ready", false)) {
                    // Wait one extra beat for authority/phone buttons to finish hydrating
                    lastParsed = obj
                    val hasDetails = obj.optString("website").isNotBlank() ||
                        obj.optString("phone_text").isNotBlank() ||
                        obj.optString("address").isNotBlank()
                    if (hasDetails) {
                        break
                    }
                    sleepQuiet(700L)
                    val retryRaw = evalJsJson(CARD_READ_JS)
                    if (retryRaw.isNotBlank()) {
                        val obj2 = JSONObject(retryRaw)
                        if (obj2.optBoolean("ready", false)) {
                            lastParsed = obj2
                        }
                    }
                    break
                }
            } catch (_: Throwable) {
            }
        }
        val finalObj = lastParsed ?: return null
        if (finalObj.optString("name").isBlank()) {
            finalObj.put("name", fallbackName)
        }
        if (finalObj.optString("maps_url").isBlank()) {
            finalObj.put("maps_url", url)
        }
        return finalObj
    }

    @JvmStatic
    fun scrapeMapsPlace(url: String): String {
        val cleanUrl = url.trim()
        if (cleanUrl.isEmpty()) {
            return JSONObject().put("ok", false).put("outcome", "empty").toString()
        }
        synchronized(scrapeLock) {
            return try {
                val card = extractPlaceSync(cleanUrl, "Maps listing")
                runOnMainSync(5L) { sharedWebView?.loadUrl("about:blank") }
                if (card == null) {
                    JSONObject().put("ok", false).put("outcome", "empty").toString()
                } else if (card.optBoolean("blocked", false)) {
                    JSONObject().put("ok", false).put("outcome", "blocked").toString()
                } else {
                    JSONObject()
                        .put("ok", true)
                        .put("outcome", "ok")
                        .put("listing", card)
                        .toString()
                }
            } catch (t: Throwable) {
                Log.e(TAG, "scrapeMapsPlace error", t)
                JSONObject().put("ok", false).put("outcome", "error").put("error", t.message ?: "error").toString()
            }
        }
    }

    @JvmStatic
    fun scrapeMapsQuery(query: String, limit: Int): String {
        val cleanQuery = query.trim()
        val maxItems = limit.coerceIn(1, 60)
        if (cleanQuery.isEmpty()) {
            return JSONObject().put("ok", false).put("outcome", "empty").put("listings", JSONArray()).toString()
        }
        synchronized(scrapeLock) {
            return try {
                val encoded = URLEncoder.encode(cleanQuery, "UTF-8")
                val searchUrl = "https://www.google.com/maps/search/$encoded/"
                Log.i(TAG, "Scraping Google Maps query: $cleanQuery (limit=$maxItems)")
                loadUrlSync(searchUrl)

                var outcome = "empty"
                var currentUrl = searchUrl
                val searchDeadline = System.currentTimeMillis() + 18_000L
                while (System.currentTimeMillis() < searchDeadline) {
                    sleepQuiet(750L)
                    val stateRaw = evalJsJson(CHECK_PAGE_STATE_JS)
                    if (stateRaw.isBlank()) continue
                    val st = try { JSONObject(stateRaw) } catch (_: Throwable) { continue }
                    val state = st.optString("state", "loading")
                    currentUrl = st.optString("url", currentUrl)
                    when (state) {
                        "blocked" -> {
                            runOnMainSync(5L) { sharedWebView?.loadUrl("about:blank") }
                            return JSONObject()
                                .put("ok", false)
                                .put("outcome", "blocked")
                                .put("listings", JSONArray())
                                .toString()
                        }
                        "list", "single", "empty" -> {
                            outcome = state
                            break
                        }
                        "consent_clicked" -> {
                            sleepQuiet(1500L)
                        }
                    }
                }

                val results = JSONArray()
                if (outcome == "single") {
                    val card = extractPlaceSync(currentUrl, cleanQuery)
                    if (card != null && !card.optBoolean("blocked", false)) {
                        results.put(card)
                    }
                    runOnMainSync(5L) { sharedWebView?.loadUrl("about:blank") }
                    return JSONObject()
                        .put("ok", true)
                        .put("outcome", if (results.length() > 0) "ok" else "empty")
                        .put("listings", results)
                        .toString()
                }

                if (outcome != "list") {
                    runOnMainSync(5L) { sharedWebView?.loadUrl("about:blank") }
                    return JSONObject()
                        .put("ok", true)
                        .put("outcome", "empty")
                        .put("listings", results)
                        .toString()
                }

                // Scroll feed to collect candidate place URLs
                val collected = LinkedHashMap<String, String>()
                var stagnant = 0
                for (round in 0 until 18) {
                    val raw = evalJsJson(HARVEST_AND_SCROLL_JS)
                    var added = 0
                    var reachedEnd = false
                    if (raw.isNotBlank()) {
                        try {
                            val obj = JSONObject(raw)
                            reachedEnd = obj.optBoolean("reachedEnd", false)
                            val arr = obj.optJSONArray("items") ?: JSONArray()
                            for (i in 0 until arr.length()) {
                                val item = arr.optJSONObject(i) ?: continue
                                val u = item.optString("url").trim()
                                val n = item.optString("name").trim()
                                if (u.isNotEmpty() && !collected.containsKey(u)) {
                                    collected[u] = n.ifBlank { "Unnamed business" }
                                    added++
                                }
                            }
                        } catch (_: Throwable) {
                        }
                    }
                    stagnant = if (added > 0) 0 else stagnant + 1
                    if (collected.size >= maxItems || reachedEnd || stagnant >= 4) {
                        break
                    }
                    sleepQuiet(1350L)
                }

                Log.i(TAG, "Collected ${collected.size} Maps place URLs for '$cleanQuery'; extracting details...")
                var finalOutcome = "ok"
                var count = 0
                for ((placeUrl, fallbackName) in collected) {
                    if (count >= maxItems) break
                    val card = extractPlaceSync(placeUrl, fallbackName)
                    if (card == null) continue
                    if (card.optBoolean("blocked", false)) {
                        finalOutcome = "blocked"
                        break
                    }
                    results.put(card)
                    count++
                    sleepQuiet(900L)
                }

                runOnMainSync(5L) { sharedWebView?.loadUrl("about:blank") }
                JSONObject()
                    .put("ok", finalOutcome != "blocked")
                    .put("outcome", finalOutcome)
                    .put("listings", results)
                    .toString()
            } catch (t: Throwable) {
                Log.e(TAG, "scrapeMapsQuery error", t)
                try {
                    runOnMainSync(5L) { sharedWebView?.loadUrl("about:blank") }
                } catch (_: Throwable) {
                }
                JSONObject()
                    .put("ok", false)
                    .put("outcome", "error")
                    .put("error", t.message ?: "error")
                    .put("listings", JSONArray())
                    .toString()
            }
        }
    }
}
