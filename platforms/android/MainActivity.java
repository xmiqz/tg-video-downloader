package org.tvd.client;

import android.app.Activity;
import android.app.AlertDialog;
import android.content.SharedPreferences;
import android.content.res.Configuration;
import android.graphics.Bitmap;
import android.graphics.Color;
import android.graphics.Typeface;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.StateListDrawable;
import android.os.Build;
import android.os.Bundle;
import android.text.Editable;
import android.text.InputType;
import android.text.TextWatcher;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowManager;
import android.view.inputmethod.EditorInfo;
import android.view.inputmethod.InputMethodManager;
import android.webkit.CookieManager;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebStorage;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.CheckBox;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.ImageView;
import android.widget.LinearLayout;
import android.widget.ScrollView;
import android.widget.TextView;

import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.InputStream;
import java.net.URL;
import java.nio.charset.StandardCharsets;
import java.util.concurrent.ArrayBlockingQueue;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadPoolExecutor;
import java.util.concurrent.TimeUnit;
import java.net.HttpURLConnection;
import org.json.JSONObject;

/** Native pairing and navigation for phones, tablets and remote controls. */
public final class MainActivity extends Activity {
    private static final int MATCH = ViewGroup.LayoutParams.MATCH_PARENT;
    private static final int AUTO = ViewGroup.LayoutParams.WRAP_CONTENT;
    private static final int INK = 0xff17263b;
    private static final int BLUE = 0xff174dcc;
    private static final int CANVAS = 0xfff5f8fc;
    private static final String SAVED = "server_origin";
    // A cancelled TLS connect may still be waiting on the platform's socket
    // timeout. Retain at most the most recent pending check.
    private final ExecutorService worker = new ThreadPoolExecutor(
            1, 1, 0, TimeUnit.MILLISECONDS, new ArrayBlockingQueue<>(1),
            new ThreadPoolExecutor.DiscardOldestPolicy());
    private Future<?> pending;
    private int generation;
    private FrameLayout root;
    private SharedPreferences prefs;
    private WebView browser;
    private DocumentSave documentSave;
    private EditText field;
    private TextView notice;
    private CheckBox https;
    private Button connect;
    private Button forget;
    private boolean tv;
    private boolean phone;
    private int safeTop;
    private int safeBottom;
    private int keyboardBottom;
    private static final int EDGE_FLAGS = View.SYSTEM_UI_FLAG_LAYOUT_FULLSCREEN
            | View.SYSTEM_UI_FLAG_LAYOUT_HIDE_NAVIGATION | View.SYSTEM_UI_FLAG_LAYOUT_STABLE;
    private View shade;
    private ScrollView pairingView;

    @Override public void onCreate(Bundle saved) {
        super.onCreate(saved);
        tv = (getResources().getConfiguration().uiMode & Configuration.UI_MODE_TYPE_MASK)
                == Configuration.UI_MODE_TYPE_TELEVISION;
        prefs = getSharedPreferences("pairing", MODE_PRIVATE);
        root = new FrameLayout(this);
        phone = !tv && getResources().getConfiguration().smallestScreenWidthDp < 600;
        root.setBackgroundColor(CANVAS);
        if (phone) {
            getWindow().setStatusBarColor(Color.TRANSPARENT);
            getWindow().setNavigationBarColor(Color.TRANSPARENT);
            if (Build.VERSION.SDK_INT >= 29) {
                getWindow().setStatusBarContrastEnforced(false);
                getWindow().setNavigationBarContrastEnforced(false);
            }
        }
        root.setOnApplyWindowInsetsListener((v, insets) -> {
            v.setPadding(insets.getSystemWindowInsetLeft(), phone ? v.getPaddingTop() : insets.getSystemWindowInsetTop(),
                         insets.getSystemWindowInsetRight(), phone ? v.getPaddingBottom() : insets.getSystemWindowInsetBottom());
            if (!phone) return insets;
            safeTop = insets.getSystemWindowInsetTop();
            int bottom = insets.getSystemWindowInsetBottom();
            boolean typing = Build.VERSION.SDK_INT >= 30
                    ? insets.isVisible(android.view.WindowInsets.Type.ime())
                    : bottom > insets.getStableInsetBottom() + dp(80);
            keyboardBottom = typing ? bottom : 0;
            safeBottom = typing ? 0 : bottom;
            if (Build.VERSION.SDK_INT >= 28 && insets.getDisplayCutout() != null) {
                safeTop = Math.max(safeTop, insets.getDisplayCutout().getSafeInsetTop());
                if (!typing) safeBottom = Math.max(safeBottom, insets.getDisplayCutout().getSafeInsetBottom());
                insets = insets.consumeDisplayCutout();
            }
            positionContent();
            // The root already reserves system bars. Do not inset WebView twice.
            return insets.replaceSystemWindowInsets(0, 0, 0, 0);
        });
        root.addOnLayoutChangeListener((view, left, top, right, bottom, oldLeft, oldTop,
                                        oldRight, oldBottom) -> resizePairing());
        getWindow().addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        getWindow().getDecorView().setSystemUiVisibility(View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR
                | (phone ? EDGE_FLAGS : 0));
        setContentView(root);
        pairing();
    }

    private void positionContent() {
        if (!phone) return;
        root.setPadding(root.getPaddingLeft(), browser == null ? safeTop : 0,
                        root.getPaddingRight(), keyboardBottom + (browser == null ? safeBottom : 0));
        if (shade != null && shade.getLayoutParams().height != safeTop + dp(12)) {
            shade.getLayoutParams().height = safeTop + dp(12);
            shade.requestLayout();
        }
        if (browser != null) applySafeArea(browser);
    }

    // Keep the backdrop behind the transparent status bar. Only the content
    // moves down. No JavaScript interface or native credentials are exposed.
    private void applySafeArea(WebView view) {
        if (!phone || view != browser) return;
        view.evaluateJavascript("(()=>{const el=document.documentElement;if(!el)return;"
            + "let s=document.getElementById('tvd-phone-safe');"
            + "if(!s){s=document.createElement('style');s.id='tvd-phone-safe';el.appendChild(s)}"
            + "let h=" + safeTop + "/(window.devicePixelRatio||1);"
            + "let b=" + safeBottom + "/(window.devicePixelRatio||1);"
            + "s.textContent='#sh-root{top:'+h+'px;bottom:'+b+'px}"
            + " .setup-shell{padding-top:max(16px,'+h+'px);padding-bottom:max(24px,'+b+'px)}"
            + " .sh-scroll{padding-top:14px} .sh-bottombar{bottom:'+(10+b)+'px}"
            + " .u-overlay-panel{padding-bottom:calc(var(--space-5) + '+b+'px)}"
            + " .u-overlay.tk-sheet-ov{padding-top:calc(8px + '+h+'px);"
            + "padding-bottom:calc(8px + '+b+'px)}"
            + " .u-overlay.tk-sheet-ov .u-overlay-panel{height:100%}"
            + " @media(max-width:639.98px){.sh-jobdock{bottom:'+(84+b)+'px}"
            + " .u-actionbar{bottom:'+(72+b)+'px}}';})()", null);
    }

    private int dp(int size) {
        return Math.round(size * getResources().getDisplayMetrics().density);
    }

    private void resizePairing() {
        if (pairingView == null) return;
        int available = root.getWidth() - root.getPaddingLeft() - root.getPaddingRight();
        if (available <= 0) return;
        ViewGroup.LayoutParams layout = pairingView.getLayoutParams();
        int width = Math.min(available, dp(584));
        if (layout.width != width) {
            layout.width = width;
            pairingView.setLayoutParams(layout);
        }
    }

    private GradientDrawable box(int fill, int stroke) {
        GradientDrawable drawable = new GradientDrawable();
        drawable.setColor(fill);
        drawable.setCornerRadius(dp(12));
        drawable.setStroke(dp(2), stroke);
        return drawable;
    }

    private Button action(int label, boolean primary, View.OnClickListener listener) {
        Button button = new Button(this);
        button.setText(label);
        button.setTextSize(tv ? 18 : 16);
        button.setAllCaps(false);
        button.setPadding(dp(14), dp(8), dp(14), dp(8));
        button.setMinHeight(dp(tv ? 52 : 48));
        button.setTextColor(primary ? Color.WHITE : BLUE);
        button.setOnClickListener(listener);
        StateListDrawable background = new StateListDrawable();
        background.addState(new int[]{android.R.attr.state_pressed},
                box(primary ? 0xff0b338f : 0xffc6d9ff, BLUE));
        background.addState(new int[]{android.R.attr.state_focused},
                box(primary ? 0xff103799 : 0xffe5efff, 0xffd78213));
        background.addState(new int[]{}, box(primary ? BLUE : CANVAS, Color.TRANSPARENT));
        button.setBackground(background);
        return button;
    }

    private TextView label(CharSequence value, int size, int color) {
        TextView text = new TextView(this);
        text.setText(value);
        text.setTextSize(size);
        text.setTextColor(color);
        text.setPadding(0, dp(7), 0, dp(7));
        return text;
    }

    private void pairing() {
        cancelRequest();
        destroyBrowser();
        shade = null;
        positionContent();
        if (phone) {
            root.setBackground(new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                    new int[]{0xffdceaff, CANVAS, 0xffedf3ff}));
            getWindow().getDecorView().setSystemUiVisibility(EDGE_FLAGS
                    | View.SYSTEM_UI_FLAG_LIGHT_STATUS_BAR | View.SYSTEM_UI_FLAG_LIGHT_NAVIGATION_BAR);
        }
        root.removeAllViews();
        ScrollView scroll = new ScrollView(this);
        scroll.setFillViewport(true);
        LinearLayout form = new LinearLayout(this);
        form.setGravity(phone ? Gravity.TOP : Gravity.CENTER_VERTICAL);
        form.setOrientation(LinearLayout.VERTICAL);
        int padding = dp(tv ? 32 : 22);
        form.setPadding(padding, padding, padding, padding);
        ImageView logo = new ImageView(this);
        logo.setImageResource(R.drawable.icon);

        TextView title = label(getString(R.string.title), tv ? 31 : 26, INK);
        title.setTypeface(Typeface.DEFAULT_BOLD);
        if (phone) {
            LinearLayout brand = new LinearLayout(this);
            brand.setGravity(Gravity.CENTER_VERTICAL);
            brand.addView(logo, dp(44), dp(44));
            title.setPaddingRelative(dp(12), 0, 0, 0);
            brand.addView(title, new LinearLayout.LayoutParams(0, AUTO, 1));
            form.addView(brand, MATCH, AUTO);
        } else {
            form.addView(logo, dp(56), dp(56));
            form.addView(title);
        }
        form.addView(label(getString(R.string.help), 16, 0xff465a74));
        TextView caption = label(getString(R.string.server), 15, INK);
        form.addView(caption);
        field = new EditText(this);
        field.setId(View.generateViewId());
        caption.setLabelFor(field.getId());
        field.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI
                           | InputType.TYPE_TEXT_FLAG_NO_SUGGESTIONS);
        field.setSingleLine(true);
        field.setTextSize(17);
        field.setImportantForAutofill(View.IMPORTANT_FOR_AUTOFILL_NO);
        field.setSaveEnabled(false);
        field.setHint("nas.local:8787");
        https = new CheckBox(this);
        https.setText(R.string.use_https);
        https.setTextColor(INK);
        https.setMinHeight(dp(48));
        field.addTextChangedListener(new TextWatcher() {
            public void beforeTextChanged(CharSequence s, int start, int count, int after) {}
            public void onTextChanged(CharSequence s, int start, int before, int count) {}
            public void afterTextChanged(Editable value) {
                String scheme = ServerOrigin.scheme(value.toString());
                if (!scheme.isEmpty()) https.setChecked("https".equals(scheme));
            }
        });
        https.setOnCheckedChangeListener((button, checked) -> {
            String value = field.getText().toString().trim();
            String scheme = ServerOrigin.scheme(value);
            String selected = checked ? "https" : "http";
            if (!scheme.isEmpty() && !scheme.equals(selected)) {
                field.setText(selected + value.substring(scheme.length()));
                field.setSelection(field.length());
            }
        });
        field.setText(prefs.getString(SAVED, ""));
        field.setTextColor(INK);
        field.setPadding(dp(14), dp(10), dp(14), dp(10));
        field.setBackground(box(Color.WHITE, 0xffcbd5e4));
        field.setOnFocusChangeListener((v, focused) ->
                v.setBackground(box(Color.WHITE, focused ? BLUE : 0xffcbd5e4)));
        field.setImeOptions(EditorInfo.IME_ACTION_GO | EditorInfo.IME_FLAG_NO_PERSONALIZED_LEARNING);
        field.setOnEditorActionListener((v, action, event) -> {
            if (action != EditorInfo.IME_ACTION_GO) return false;
            check();
            return true;
        });
        form.addView(field, MATCH, dp(56));
        form.addView(https, MATCH, AUTO);
        notice = label("", 15, INK);
        notice.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        form.addView(notice);
        connect = action(R.string.connect, true, v -> {
            if (pending == null) {
                check();
            } else {
                cancelRequest();
                result(0);
            }
        });
        form.addView(connect, MATCH, AUTO);
        forget = action(R.string.forget, false, v -> new AlertDialog.Builder(this)
                .setTitle(R.string.forget).setMessage(R.string.forget_confirm)
                .setNegativeButton(R.string.cancel, null)
                .setPositiveButton(R.string.remove, (d, which) -> forgetServer()).show());
        forget.setVisibility(prefs.contains(SAVED) ? View.VISIBLE : View.GONE);
        form.addView(forget, MATCH, AUTO);
        scroll.addView(form, MATCH, AUTO);
        root.addView(scroll, new FrameLayout.LayoutParams(MATCH, MATCH, Gravity.CENTER_HORIZONTAL));
        pairingView = scroll;
        resizePairing();
        if (tv && prefs.contains(SAVED)) connect.requestFocus();
    }

    private void cancelRequest() {
        generation++;
        if (pending != null) pending.cancel(true);
        pending = null;
    }

    private void result(int error) {
        pending = null;
        field.setEnabled(true);
        https.setEnabled(true);
        connect.setText(error == 0 ? R.string.connect : R.string.retry);
        forget.setEnabled(true);
        notice.setTextColor(0xffad231f);
        notice.setText(error == 0 ? "" : getString(error));
    }

    private void check() {
        if (pending != null || !connect.isEnabled()) return;
        final ServerOrigin origin;
        try {
            origin = ServerOrigin.fromField(field.getText().toString(), https.isChecked());
        } catch (IllegalArgumentException invalid) {
            result(R.string.invalid);
            return;
        }
        if (origin.address.startsWith("http://") && !origin.address.equals(prefs.getString(SAVED, ""))) {
            new AlertDialog.Builder(this)
                    .setTitle(R.string.http_title)
                    .setMessage(getString(R.string.http_warning, origin.address))
                    .setNegativeButton(R.string.cancel, null)
                    .setPositiveButton(R.string.connect, (dialog, which) -> connectTo(origin))
                    .show();
            return;
        }
        connectTo(origin);
    }

    private void connectTo(ServerOrigin origin) {
        if (pending != null || !connect.isEnabled() || isDestroyed()) return;
        https.setEnabled(false);
        getSystemService(InputMethodManager.class).hideSoftInputFromWindow(field.getWindowToken(), 0);
        field.setEnabled(false);
        forget.setEnabled(false);
        connect.setText(R.string.abort);
        connect.requestFocus();
        notice.setTextColor(INK);
        notice.setText(R.string.checking);
        final int request = ++generation;
        pending = worker.submit(() -> {
            int status = health(origin);
            runOnUiThread(() -> {
                if (request != generation || isFinishing() || isDestroyed()) return;
                result(status);
                if (status == 0) open(origin);
            });
        });
    }

    private int health(ServerOrigin origin) {
        HttpURLConnection connection = null;
        try {
            connection = (HttpURLConnection) new URL(origin.address + "/healthz").openConnection();
            connection.setInstanceFollowRedirects(false);
            connection.setConnectTimeout(6000);
            connection.setReadTimeout(6000);
            connection.setUseCaches(false);
            connection.setRequestProperty("Accept", "application/json");
            if (connection.getResponseCode() != 200) return R.string.unreachable;
            ByteArrayOutputStream out = new ByteArrayOutputStream();
            try (InputStream stream = connection.getInputStream()) {
                byte[] buffer = new byte[1024];
                int read;
                long deadline = android.os.SystemClock.elapsedRealtime() + 6000;
                while ((read = stream.read(buffer)) != -1) {
                    if (out.size() + read > 8192 || Thread.currentThread().isInterrupted()
                            || android.os.SystemClock.elapsedRealtime() > deadline) {
                        return R.string.unreachable;
                    }
                    out.write(buffer, 0, read);
                }
            }
            JSONObject body = new JSONObject(new String(out.toByteArray(), StandardCharsets.UTF_8));
            if (!Boolean.TRUE.equals(body.opt("ok"))
                    || !"tg-video-downloader".equals(body.opt("service"))) {
                return R.string.unreachable;
            }
            return ServerOrigin.supports(body.optString("version")) ? 0 : R.string.mismatch;
        } catch (Exception unavailable) {
            return R.string.unreachable;
        } finally {
            if (connection != null) connection.disconnect();
        }
    }

    private void open(ServerOrigin origin) {
        try {
            browser = new WebView(this);
        } catch (RuntimeException unavailable) {
            result(R.string.no_webview);
            return;
        }
        prefs.edit().putString(SAVED, origin.address).apply();
        WebSettings settings = browser.getSettings();
        if (phone) settings.setUserAgentString(settings.getUserAgentString() + " TVDPhone/3.2");
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setAllowFileAccessFromFileURLs(false);
        settings.setAllowUniversalAccessFromFileURLs(false);
        settings.setJavaScriptCanOpenWindowsAutomatically(false);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        settings.setDomStorageEnabled(true);
        settings.setJavaScriptEnabled(true);
        CookieManager.getInstance().setAcceptThirdPartyCookies(browser, false);
        DocumentSave save = new DocumentSave(this, browser, origin);
        documentSave = save;
        browser.setWebViewClient(new WebViewClient() {
            @Override public void onPageStarted(WebView view, String url, Bitmap icon) {
                save.reset();
                // Main-frame redirects may bypass shouldInterceptRequest.
                if (view == browser && !origin.allows(url)) {
                    view.stopLoading();
                    failPage(view);
                }
            }
            @Override public void onPageFinished(WebView view, String url) {
                if (!origin.allows(url) || view != browser) return;
                if (phone && url.equals(origin.address + "/login#device-logout")) {
                    view.post(() -> { if (view == browser) pairing(); });
                    return;
                }
                save.bind();
                applySafeArea(view);
                if (phone && (url.equals(origin.address + "/login") || url.equals(origin.address + "/setup"))) {
                    view.evaluateJavascript("(()=>{let f=document.querySelector('.setup-foot');"
                            + "if(!f||f.querySelector('#tvd-switch'))return;"
                            + "let a=document.createElement('a');a.id='tvd-switch';a.className='setup-foot-link';"
                            + "a.href='tvd://switch';a.textContent=" + JSONObject.quote(getString(R.string.switch_server))
                            + ";f.prepend(a)})()", null);
                }
            }
            @Override public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest req) {
                if (phone && view == browser && req.isForMainFrame() && req.hasGesture()
                        && "tvd://switch".equals(req.getUrl().toString())) {
                    view.post(() -> { if (view == browser) pairing(); });
                    return true;
                }
                return !origin.allows(req.getUrl().toString());
            }
            @Override public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest req) {
                if (origin.allows(req.getUrl().toString()) || "data".equals(req.getUrl().getScheme())) {
                    return null;
                }
                return new WebResourceResponse("text/plain", "UTF-8", new ByteArrayInputStream(new byte[0]));
            }
            @Override public void onReceivedError(WebView view, WebResourceRequest req, WebResourceError e) {
                if (req.isForMainFrame() && view == browser) failPage(view);
            }
            private void failPage(WebView view) {
                view.post(() -> {
                    if (view != browser) return;
                    pairing();
                    result(R.string.load_error);
                });
            }
        });
        LinearLayout page = new LinearLayout(this);
        page.setOrientation(LinearLayout.VERTICAL);
        if (!phone) {
            LinearLayout header = new LinearLayout(this);
            header.setGravity(Gravity.CENTER_VERTICAL);
            header.addView(action(R.string.switch_server, false, v -> pairing()));
            TextView host = label(origin.address, 14, INK);
            host.setSingleLine(true);
            host.setEllipsize(android.text.TextUtils.TruncateAt.MIDDLE);
            header.addView(host, new LinearLayout.LayoutParams(0, AUTO, 1));
            header.addView(action(R.string.back, false, v -> onBackPressed()));
            page.addView(header, MATCH, AUTO);
        }
        page.addView(browser, new LinearLayout.LayoutParams(MATCH, 0, 1));
        pairingView = null;
        root.removeAllViews();
        root.addView(page);
        if (phone) {
            root.setBackgroundColor(CANVAS);
            positionContent();
            // Maintain contrast over both dark and light page themes.
            getWindow().getDecorView().setSystemUiVisibility(EDGE_FLAGS);
            shade = new View(this);
            shade.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
            shade.setBackground(new GradientDrawable(GradientDrawable.Orientation.TOP_BOTTOM,
                    new int[]{0x99101b30, 0x82101b30, 0x00101b30}));
            root.addView(shade, new FrameLayout.LayoutParams(MATCH, safeTop + dp(12)));
        }
        browser.loadUrl(origin.address + "/");
        browser.requestFocus();
    }

    private void forgetServer() {
        cancelRequest();
        prefs.edit().remove(SAVED).apply();
        field.setText("");
        https.setChecked(false);
        forget.setVisibility(View.GONE);
        connect.setEnabled(false);
        field.setEnabled(false);
        int request = generation;
        try {
            WebView temporary = new WebView(this);
            temporary.clearCache(true);
            temporary.clearHistory();
            temporary.destroy();
            WebStorage.getInstance().deleteAllData();
            CookieManager.getInstance().removeAllCookies(removed -> {
                if (generation != request || isDestroyed()) return;
                field.setEnabled(true);
                connect.setEnabled(true);
                notice.setTextColor(INK);
                notice.setText(R.string.forgot);
            });
        } catch (RuntimeException unavailable) {
            connect.setEnabled(true);
            result(R.string.no_webview);
        }
    }

    @Override protected void onActivityResult(int request, int result, android.content.Intent data) {
        super.onActivityResult(request, result, data);
        if (request == DocumentSave.REQUEST && documentSave != null) {
            documentSave.selected(result, data);
        }
    }

    private void destroyBrowser() {
        if (documentSave != null) {
            documentSave.close();
            documentSave = null;
        }
        if (browser == null) return;
        WebView old = browser;
        browser = null;
        old.stopLoading();
        if (old.getParent() != null) ((ViewGroup) old.getParent()).removeView(old);
        old.destroy();
    }

    private static String pageRoute(String address) {
        if (address == null) return "";
        android.net.Uri url = android.net.Uri.parse(address);
        String fragment = url.getFragment();
        if (fragment != null && fragment.startsWith("/")) {
            return fragment.split("[?&]", 2)[0];
        }
        return url.getPath() == null ? "" : url.getPath();
    }

    @Override public void onBackPressed() {
        if (pending != null) {
            cancelRequest();
            result(0);
        } else if (browser == null) {
            super.onBackPressed();
        } else if (phone) {
            android.webkit.WebBackForwardList history = browser.copyBackForwardList();
            int index = history.getCurrentIndex();
            String previous = index > 0 ? history.getItemAtIndex(index - 1).getUrl() : null;
            String home = prefs.getString(SAVED, "") + "/";
            String current = pageRoute(browser.getUrl());
            String prior = pageRoute(previous);
            // Guest mode may leave the sign-in overlay in the history stack.
            if (!"/tasks".equals(current) && !"/".equals(current)
                    && previous != null && previous.startsWith(home)
                    && !"/login".equals(prior) && !"/setup".equals(prior)) {
                browser.goBack();
            } else {
                moveTaskToBack(true);
            }
        } else if (browser.canGoBack()) {
            browser.goBack();
        } else {
            pairing();
        }
    }

    @Override protected void onDestroy() {
        cancelRequest();
        destroyBrowser();
        worker.shutdownNow();
        super.onDestroy();
    }
}
