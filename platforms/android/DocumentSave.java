package org.tvd.client;

import android.app.Activity;
import android.content.Intent;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.util.Base64;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;
import android.widget.Toast;
import java.io.IOException;
import java.io.OutputStream;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import org.json.JSONObject;

/** Only an explicit system document selection authorizes a write. No storage permission. */
final class DocumentSave {
    static final int REQUEST = 704;
    private static final int CHUNK = 192 * 1024;
    private static final int LIMIT = 256 * 1024 * 1024;
    private final Activity activity;
    private final WebView page;
    private final ServerOrigin origin;
    private final Handler ui = new Handler(Looper.getMainLooper());
    private final ExecutorService writer = Executors.newSingleThreadExecutor();
    private final Runnable timeout = () -> finish(R.string.save_error);
    private WebMessagePort port;
    private OutputStream stream; // writer thread only
    private int remaining;
    private boolean header;
    private boolean choosing;
    private boolean receiving;
    private boolean closed;

    DocumentSave(Activity activity, WebView page, ServerOrigin origin) {
        this.activity = activity;
        this.page = page;
        this.origin = origin;
    }

    void start(String url) {
        if (closed || port != null) return;
        String prefix = "blob:" + origin.address + "/";
        if (!origin.allows(page.getUrl()) || url == null || !url.startsWith(prefix)
                || !url.substring(prefix.length()).matches("[a-fA-F0-9-]{36}")) {
            toast(R.string.save_error);
            return;
        }
        // Acquire the blob before the page revokes its temporary URL. Only the
        // paired top-level origin receives the private port, never a subframe.
        String script = "(function(url){"
                + "const onMessage=e=>{if(e.data!==url||e.ports.length!==1)return;"
                + "removeEventListener('message',onMessage);const port=e.ports[0];"
                + "const fail=()=>port.postMessage('error');"
                + "fetch(url).then(r=>r.blob()).then(blob=>{let pos=0;"
                + "port.onmessage=()=>{const reader=new FileReader();reader.onerror=fail;"
                + "const end=Math.min(blob.size,pos+" + CHUNK + ");"
                + "reader.onload=()=>port.postMessage(reader.result.split(',')[1]);"
                + "reader.readAsDataURL(blob.slice(pos,end));pos=end;};"
                + "port.postMessage(blob.type+':'+blob.size);}).catch(fail);};"
                + "addEventListener('message',onMessage);return true;})(" + JSONObject.quote(url) + ")";
        WebMessagePort[] pair = page.createWebMessageChannel();
        port = pair[0];
        header = true;
        port.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override public void onMessage(WebMessagePort from, WebMessage message) {
                if (from == port) receive(message.getData());
            }
        });
        ui.postDelayed(timeout, 30000);
        page.evaluateJavascript(script, result -> {
            if (pair[0] != port) { pair[1].close(); return; }
            if (!"true".equals(result) || !origin.allows(page.getUrl())) {
                pair[1].close();
                finish(R.string.save_error);
                return;
            }
            page.postWebMessage(new WebMessage(url, new WebMessagePort[]{pair[1]}),
                    Uri.parse(origin.address));
        });
    }

    private void receive(String value) {
        if (!origin.allows(page.getUrl()) || value == null || choosing) {
            finish(R.string.save_error);
            return;
        }
        ui.removeCallbacks(timeout);
        if (header && value.matches("(video/mp4|application/json):[1-9][0-9]{0,8}")) {
            header = false;
            String[] fields = value.split(":");
            remaining = Integer.parseInt(fields[1]);
            if (remaining <= LIMIT) {
                boolean movie = fields[0].equals("video/mp4");
                Intent save = new Intent(Intent.ACTION_CREATE_DOCUMENT)
                        .addCategory(Intent.CATEGORY_OPENABLE).setType(fields[0])
                        .putExtra(Intent.EXTRA_TITLE, movie ? "TVD.2x.mp4" : "TVD-tasks.json");
                choosing = true;
                try {
                    activity.startActivityForResult(save, REQUEST);
                    return;
                } catch (RuntimeException unavailable) {
                    finish(R.string.save_error);
                    return;
                }
            }
        }
        int size = Math.min(remaining, CHUNK);
        if (!receiving || value.length() != 4 * ((size + 2) / 3)) {
            finish(R.string.save_error);
            return;
        }
        receiving = false;
        remaining -= size;
        boolean last = remaining == 0;
        WebMessagePort current = port;
        writer.execute(() -> {
            try {
                byte[] bytes = Base64.decode(value, Base64.NO_WRAP);
                if (bytes.length != size) throw new IOException();
                stream.write(bytes);
                if (last) { stream.close(); stream = null; }
                ui.post(() -> {
                    if (port != current) return;
                    if (last) finish(R.string.save_success);
                    else next();
                });
            } catch (IOException | RuntimeException failure) {
                ui.post(() -> { if (current == port) finish(R.string.save_error); });
            }
        });
    }

    void selected(int result, Intent data) {
        if (!choosing || port == null) return;
        choosing = false;
        if (result != Activity.RESULT_OK) { finish(0); return; }
        Uri uri = data == null ? null : data.getData();
        if (uri == null || !"content".equals(uri.getScheme()) || !origin.allows(page.getUrl())) {
            finish(R.string.save_error);
            return;
        }
        WebMessagePort current = port;
        writer.execute(() -> {
            try {
                stream = activity.getContentResolver().openOutputStream(uri, "wt");
                if (stream == null) throw new IOException();
                ui.post(() -> { if (port == current) next(); });
            } catch (IOException | RuntimeException failure) {
                ui.post(() -> { if (port == current) finish(R.string.save_error); });
            }
        });
    }

    private void next() {
        receiving = true;
        ui.postDelayed(timeout, 30000);
        port.postMessage(new WebMessage("next"));
    }

    private void toast(int id) {
        Toast.makeText(activity, id, Toast.LENGTH_LONG).show();
    }

    void finish(int notice) {
        if (port == null) return;
        ui.removeCallbacks(timeout);
        port.close();
        port = null;
        remaining = 0;
        receiving = choosing = false;
        writer.execute(() -> {
            try { if (stream != null) stream.close(); }
            catch (IOException | RuntimeException ignored) { }
            stream = null;
        });
        if (notice != 0) toast(notice);
    }

    void close() {
        closed = true;
        finish(0);
        writer.shutdown();
    }
}
