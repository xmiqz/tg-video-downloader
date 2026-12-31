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

    // One origin-scoped port per transfer. WebView can supply a different
    // Java wrapper for a port to the callback, so retain the original pair.
    void bind() {
        if (closed || port != null || !origin.allows(page.getUrl())) return;
        String script = "(()=>{"
                + "const bind=e=>{if(e.data!=='tvd-save-v1'||e.ports.length!==1)return;"
                + "removeEventListener('message',bind);const port=e.ports[0];"
                + "let busy=false;window.tvdSaveDocument=blob=>{if(busy)return;busy=true;"
                + "let pos=0;port.onmessage=()=>{const reader=new FileReader();"
                + "reader.onerror=()=>port.postMessage('error');"
                + "const end=Math.min(blob.size,pos+" + CHUNK + ");"
                + "reader.onload=()=>port.postMessage(reader.result.split(',')[1]);"
                + "reader.readAsDataURL(blob.slice(pos,end));pos=end;};"
                + "port.postMessage(blob.type+':'+blob.size);};};"
                + "addEventListener('message',bind);return true;})()";
        WebMessagePort[] pair = page.createWebMessageChannel();
        port = pair[0];
        header = true;
        port.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
            @Override public void onMessage(WebMessagePort from, WebMessage message) {
                if (pair[0] == port) receive(message.getData());
            }
        });
        page.evaluateJavascript(script, result -> {
            if (pair[0] != port) { pair[1].close(); return; }
            if (!"true".equals(result) || !origin.allows(page.getUrl())) {
                pair[1].close();
                reset();
                return;
            }
            page.postWebMessage(new WebMessage("tvd-save-v1", new WebMessagePort[]{pair[1]}),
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

    private void finish(int notice) {
        reset();
        if (notice != 0) toast(notice);
        bind();
    }

    void reset() {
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
    }

    void close() {
        closed = true;
        reset();
        writer.shutdown();
    }
}
