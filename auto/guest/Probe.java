package tvbox.check;

import android.app.Activity;
import android.os.Bundle;
import android.content.Context;
import com.github.catvod.crawler.Spider;
import com.github.catvod.net.Net;
import com.github.catvod.utils.Local;
import dalvik.system.DexClassLoader;
import java.io.*;
import java.util.*;
import java.util.concurrent.*;
import org.json.*;

public final class Probe extends Activity {
    private final JSONObject answers = new JSONObject();
    private final ExecutorService workers = Executors.newFixedThreadPool(7);
    private final ScheduledExecutorService clock = Executors.newScheduledThreadPool(1);
    private static final ThreadLocal<String> issue = new ThreadLocal<>();
    private ClassLoader loader;

    @Override public void onCreate(Bundle bundle) {
        super.onCreate(bundle);
        new Thread(() -> {
            try { runAll(); } catch (Throwable e) { save("error", e.getClass().getSimpleName()); }
        }).start();
    }

    private void save(String file, String value) {
        try (OutputStream out = openFileOutput(file, MODE_PRIVATE)) {
            out.write(value.getBytes("UTF-8"));
        } catch (IOException ignored) {}
    }

    private synchronized void record(String key, JSONObject result) {
        try {
            if (answers.has(key)) return;
            if (issue.get() != null && result.has("reason")) result.put("issue", issue.get());
            answers.put(key, result);
            save("results", answers.toString());
        } catch (Exception ignored) {}
    }

    // Retain only a dependency or error class, never request URLs or exception text.
    private static void note(Throwable error) {
        for (int depth=0; error!=null && depth<5; depth++, error=error.getCause()) {
            if (error instanceof LinkageError || error instanceof ClassNotFoundException) {
                String detail = String.valueOf(error.getMessage());
                java.util.regex.Matcher m = java.util.regex.Pattern.compile(
                    "L((?:com/|org/|androidx/|okhttp3/|okio/|kotlin/)[A-Za-z0-9/$_]{1,110});").matcher(detail);
                issue.set(error.getClass().getSimpleName() + (m.find() ? "." + m.group(1).replace('/','.') : ""));
                return;
            }
            if (issue.get() == null && !(error instanceof JSONException))
                issue.set(error.getClass().getSimpleName());
        }
    }

    private static JSONObject failure(String reason) {
        try { return new JSONObject().put("reason", reason); }
        catch (JSONException ignored) { return new JSONObject(); }
    }

    private void runAll() throws Exception {
        Context app = getApplicationContext();
        com.github.catvod.Runtime.set(app);
        com.github.catvod.Runtime.setActivity(() -> this);
        com.github.catvod.Runtime.setToast(s -> {});
        File jar = new File(getFilesDir(), "spider.jar");
        try (InputStream in = getAssets().open("spider.jar"); OutputStream out = new FileOutputStream(jar)) {
            byte[] buf = new byte[16384]; int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        }
        if (!jar.setReadOnly()) throw new IOException();
        loader = new DexClassLoader(jar.getPath(), getCodeCacheDir().getPath(), null, getClassLoader());
        try {
            loader.loadClass("com.github.catvod.spider.Init").getMethod("init", Context.class)
                    .invoke(null, app);
        } catch (Throwable ignored) {}
        JSONArray sites;
        try (InputStream in = getAssets().open("sites.json");
             Scanner scan = new Scanner(in, "UTF-8").useDelimiter("\\A")) {
            sites = new JSONArray(scan.next());
        }
        CountDownLatch done = new CountDownLatch(sites.length());
        for (int i=0; i<sites.length(); i++) {
            JSONObject item = sites.getJSONObject(i);
            String key = item.getString("key");
            workers.submit(() -> {
                issue.remove();
                Thread t = Thread.currentThread();
                ScheduledFuture<?> timer = clock.schedule(() -> {
                    record(key, failure("timeout")); t.interrupt();
                }, 35, TimeUnit.SECONDS);
                try { record(key, open(item)); }
                catch (Throwable e) { note(e); record(key, failure("runtimeError")); }
                finally { timer.cancel(false); done.countDown(); Thread.interrupted(); }
            });
        }
        done.await(8, TimeUnit.MINUTES);
        workers.shutdownNow();
        clock.shutdownNow();
        save("done", "yes");
    }

    private JSONObject open(JSONObject site) throws Exception {
        String key = site.getString("key");
        Spider spider;
        try {
            String name = "com.github.catvod.spider." + site.getString("api").substring(4);
            spider = (Spider)loader.loadClass(name).getConstructor().newInstance();
        } catch (Throwable e) { note(e); return failure("loadError"); }
        try {
            spider.siteKey = key;
            try { spider.net = new Net(null, key); } catch (Throwable ignored) {}
            try { spider.local = new Local(key); } catch (Throwable ignored) {}
            try { spider.init(getApplicationContext(), site.optString("ext", "")); }
            catch (Throwable e) { note(e); return failure("initError"); }
            return explore(spider);
        } finally {
            try { spider.destroy(); } catch (Throwable ignored) {}
            try { spider.close(); } catch (Throwable ignored) {}
        }
    }

    private interface Get { String get() throws Exception; }

    private static JSONObject read(Get get) {
        try {
            if (!Thread.currentThread().isInterrupted()) return new JSONObject(get.get());
        } catch (Throwable e) { note(e); }
        return new JSONObject();
    }

    private static void collect(LinkedHashSet<String> ids, JSONObject source) {
        JSONArray arr = source.optJSONArray("list");
        if (arr == null) return;
        for (int i=0; i<arr.length() && ids.size()<5; i++) {
            JSONObject v = arr.optJSONObject(i);
            if (v == null) continue;
            String id = v.optString("vod_id", "");
            if (!id.isEmpty() && id.length()<4096) ids.add(id);
        }
    }

    private JSONObject explore(Spider s) throws Exception {
        LinkedHashSet<String> ids = new LinkedHashSet<>();
        JSONObject home = read(() -> s.homeContent(false));
        collect(ids, home);
        if (ids.size()<3) collect(ids, read(s::homeVideoContent));
        JSONArray types = home.optJSONArray("class");
        if (ids.size()<3 && types != null && types.length()>0) {
            String category = types.getJSONObject(0).optString("type_id");
            collect(ids, read(() -> s.categoryContent(category, "1", false, new HashMap<>())));
        }
        if (ids.isEmpty()) collect(ids, read(() -> s.searchContent("纪录片", false, "1")));
        if (ids.isEmpty()) collect(ids, read(() -> s.searchContent("纪录片", false)));
        if (ids.isEmpty()) return failure("noCatalog");
        JSONArray examples = new JSONArray();
        for (String id : ids) {
            if (Thread.currentThread().isInterrupted() || examples.length()>=3) break;
            JSONArray list = read(() -> s.detailContent(Collections.singletonList(id))).optJSONArray("list");
            if (list == null || list.length()==0) continue;
            JSONObject movie = list.getJSONObject(0);
            String[] values = movie.optString("vod_play_url", "").split("\\$\\$\\$");
            String[] flags = movie.optString("vod_play_from", "").split("\\$\\$\\$");
            JSONArray choices = new JSONArray();
            for (int j=0; j<Math.min(2, values.length); j++) {
                String first = values[j].split("#",2)[0];
                String val = first.substring(first.indexOf('$')+1).trim();
                if (val.isEmpty()) continue;
                String flag = j<flags.length ? flags[j] : "";
                JSONObject player = read(() -> s.playerContent(flag, val, Collections.emptyList()));
                if (player.optInt("parse", 0)!=0 || player.optInt("jx", 0)!=0 || player.has("drm")) continue;
                String url = player.optString("url", "");
                if (url.isEmpty() && val.matches("https?://.+\\.(m3u8|mp4|mpd)(\\?.*)?")) url = val;
                if (!url.matches("https?://.+") || url.length()>4096) continue;
                JSONObject headers = new JSONObject();
                JSONObject h = player.optJSONObject("header");
                if (h != null) for (String f : Arrays.asList("User-Agent","Referer"))
                    if (h.has(f)) headers.put(f,h.optString(f));
                choices.put(new JSONObject().put("url",url).put("headers",headers));
            }
            if (choices.length()>0) examples.put(choices);
        }
        return examples.length()==0 ? failure("noDirectMedia") : new JSONObject().put("examples",examples);
    }
}
