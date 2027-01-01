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
    private final List<String> flags = new ArrayList<>();
    private final ExecutorService workers = Executors.newFixedThreadPool(7);
    private final ScheduledExecutorService clock = Executors.newScheduledThreadPool(1);
    private static final ThreadLocal<String> issue = new ThreadLocal<>();
    private final Map<String, ClassLoader> loaders = new HashMap<>();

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

    private void loadJar(Context app, String file) throws Exception {
        if (loaders.containsKey(file)) return;
        if (!file.matches("(?:spider|[0-9a-f]{64})[.]jar")) throw new IOException();
        File jar = new File(getFilesDir(), file);
        try (InputStream in = getAssets().open(file); OutputStream out = new FileOutputStream(jar)) {
            byte[] buf = new byte[16384]; int n;
            while ((n = in.read(buf)) > 0) out.write(buf, 0, n);
        }
        if (!jar.setReadOnly()) throw new IOException();
        ClassLoader loader = new DexClassLoader(jar.getPath(), getCodeCacheDir().getPath(), null, getClassLoader());
        try {
            loader.loadClass("com.github.catvod.spider.Init").getMethod("init", Context.class)
                    .invoke(null, app);
        } catch (Throwable ignored) {}
        loaders.put(file, loader);
    }

    private void runAll() throws Exception {
        Context app = getApplicationContext();
        com.github.catvod.Runtime.set(app);
        com.github.catvod.Runtime.setActivity(() -> this);
        com.github.catvod.Runtime.setToast(s -> {});
        JSONArray sites;
        try (InputStream in = getAssets().open("player-flags.json");
             Scanner scan = new Scanner(in, "UTF-8").useDelimiter("\\A")) {
            JSONArray names = new JSONArray(scan.next());
            for (int i=0; i<names.length(); i++) flags.add(names.getString(i));
        }
        try (InputStream in = getAssets().open("sites.json");
             Scanner scan = new Scanner(in, "UTF-8").useDelimiter("\\A")) {
            sites = new JSONArray(scan.next());
        }
        for (int i=0; i<sites.length(); i++)
            loadJar(app, sites.getJSONObject(i).optString("_probeJar", "spider.jar"));
        CountDownLatch done = new CountDownLatch(sites.length());
        for (int i=0; i<sites.length(); i++) {
            JSONObject item = sites.getJSONObject(i);
            String key = item.getString("key");
            workers.submit(() -> {
                issue.remove();
                Thread t = Thread.currentThread();
                ScheduledFuture<?> timer = clock.schedule(() -> {
                    record(key, failure("timeout")); t.interrupt();
                }, 70, TimeUnit.SECONDS);
                try { record(key, open(item)); }
                catch (Throwable e) { note(e); record(key, failure("runtimeError")); }
                finally { timer.cancel(false); done.countDown(); Thread.interrupted(); }
            });
        }
        done.await(getIntent().getBooleanExtra("localWeekly", false) ? 28 : 8, TimeUnit.MINUTES);
        workers.shutdownNow();
        clock.shutdownNow();
        save("done", "yes");
    }

    private JSONObject open(JSONObject site) throws Exception {
        String key = site.getString("key");
        Spider spider;
        try {
            String name = "com.github.catvod.spider." + site.getString("api").substring(4);
            ClassLoader loader = loaders.get(site.optString("_probeJar", "spider.jar"));
            spider = (Spider)loader.loadClass(name).getConstructor().newInstance();
        } catch (Throwable e) { note(e); return failure("loadError"); }
        try {
            spider.siteKey = key;
            try { spider.net = new Net(null, key); } catch (Throwable ignored) {}
            try { spider.local = new Local(key); } catch (Throwable ignored) {}
            JSONObject ext = site.optJSONObject("ext");
            if (ext != null && ext.optString("cookie","").startsWith("http://127.0.0.1:9978/")) {
                // No account or cookie service is available inside this test guest.
                ext.remove("cookie");
            }
            try { spider.init(getApplicationContext(), site.optString("ext", "")); }
            catch (Throwable e) { note(e); return failure("initError"); }
            return new Trial(spider, flags).explore();
        } finally {
            try { spider.destroy(); } catch (Throwable ignored) {}
            try { spider.close(); } catch (Throwable ignored) {}
        }
    }

    private interface Get { String get() throws Exception; }

    private static JSONObject read(Get get) {
        try {
            if (!Thread.currentThread().isInterrupted()) {
                String raw = get.get();
                if (raw == null || raw.trim().isEmpty()) return new JSONObject();
                if (raw.trim().startsWith("[")) return new JSONObject().put("list", new JSONArray(raw));
                return new JSONObject(raw);
            }
        } catch (Throwable e) { note(e); }
        return new JSONObject();
    }

    /** Anonymous client walk. Only public media candidates leave the guest. */
    private static final class Trial {
        final Spider spider;
        final List<String> playerFlags;
        final Set<String> seen = new LinkedHashSet<>(), folders = new LinkedHashSet<>();
        final Set<String> issues = new HashSet<>();
        final JSONArray examples = new JSONArray();
        final long until = android.os.SystemClock.elapsedRealtime() + 53000;
        int detailCount, playerCalls;
        Trial(Spider s, List<String> flags) { spider = s; playerFlags = flags; }

        private boolean active() {
            return !Thread.currentThread().isInterrupted() && examples.length()<3 &&
                    detailCount<8 && playerCalls<16 && android.os.SystemClock.elapsedRealtime()<until;
        }

        private static Object unpack(Object raw) {
            if (raw instanceof String) {
                String value = ((String)raw).trim();
                try {
                    if (value.startsWith("[")) return new JSONArray(value);
                    if (value.startsWith("{")) return new JSONObject(value);
                } catch (JSONException ignored) {}
            }
            return raw;
        }

        private static JSONArray array(Object value) {
            Object parsed = unpack(value);
            if (parsed instanceof JSONArray) return (JSONArray)parsed;
            if (parsed instanceof JSONObject) return new JSONArray().put(parsed);
            return new JSONArray();
        }

        private static JSONObject header(Object raw) throws Exception {
            JSONObject safe = new JSONObject();
            Object parsed = unpack(raw);
            if (parsed instanceof JSONObject) {
                JSONObject h = (JSONObject)parsed;
                Iterator<String> fields = h.keys();
                while (fields.hasNext()) {
                    String k = fields.next();
                    if (k.equalsIgnoreCase("User-Agent") || k.equalsIgnoreCase("Referer"))
                        safe.put(k, h.optString(k));
                }
            }
            return safe;
        }

        private void urls(Object raw, JSONObject headers, Map<String, JSONObject> out, int depth) throws Exception {
            if (depth>3 || out.size()>=2) return;
            Object value = unpack(raw);
            if (value instanceof JSONArray) {
                JSONArray sources = (JSONArray)value;
                // Players may offer [quality label, URL, quality label, URL].
                for (int i=0; i<Math.min(32,sources.length()) && out.size()<2; i++)
                    urls(sources.opt(i), headers, out, depth+1);
            } else if (value instanceof JSONObject) {
                JSONObject v = (JSONObject)value;
                if (!v.isNull("drm")) { issues.add("protected"); return; }
                JSONObject h = header(v.opt("header"));
                if (h.length()==0) h = headers;
                if (v.has("url")) urls(v.opt("url"), h, out, depth+1);
                else if (v.has("urls")) urls(v.opt("urls"), h, out, depth+1);
                else {
                    Iterator<String> keys = v.keys();
                    for (int j=0; j<16 && keys.hasNext(); j++) {
                        String key = keys.next();
                        if (key.matches("(?i).*([0-9]{3,4}|[248]K|高清|标清|流畅|超清|蓝光|原画|默认|线路).*"))
                            urls(v.opt(key), h, out, depth+1);
                    }
                }
            } else if (value instanceof String) {
                String u = ((String)value).trim();
                if (u.isEmpty() || u.length()>4096) return;
                if (u.matches("(?i)^(proxy://|https?://(localhost|127\\.[0-9.]+|0\\.0\\.0\\.0|\\[::1\\])[:/]).*")) {
                    issues.add("localPlayer"); return;
                }
                if (!u.matches("https?://.+")) { if (u.contains("://")) issues.add("nonHttp"); return; }
                out.putIfAbsent(u, headers);
            }
        }

        private void play(String flag, String argument, Map<String, JSONObject> out) throws Exception {
            if (argument.isEmpty() || !active()) return;
            playerCalls++;
            JSONObject p = read(() -> spider.playerContent(flag, argument, new ArrayList<>(playerFlags)));
            if (!p.isNull("drm") && !p.optString("drm").isEmpty()) { issues.add("protected"); return; }
            if (p.optInt("parse",0)!=0 || p.optInt("jx",0)!=0 || !p.optString("playUrl","").isEmpty()) {
                issues.add("needsParser"); return;
            }
            JSONObject h = header(p.opt("header"));
            if (h.length()==0) h = header(p.opt("headers"));
            urls(p.opt("url"), h, out, 0);
            urls(p.opt("urls"), h, out, 0);
            if (p.length()==0 && argument.matches("(?i)https?://.+\\.(m3u8|mp4|mpd|flv)(\\?.*)?"))
                urls(argument, h, out, 0);
            if (out.isEmpty()) issues.add("emptyPlayer");
        }

        private void title(JSONObject entry) throws Exception {
            String id = entry.optString("vod_id","");
            if (id.isEmpty() || id.length()>4096) return;
            if ("folder".equalsIgnoreCase(entry.optString("vod_tag"))) { folders.add(id); return; }
            if (!seen.add(id)) return;
            JSONObject movie = entry;
            if (entry.optString("vod_play_url","").isEmpty()) {
                JSONObject result = read(() -> spider.detailContent(new ArrayList<>(Collections.singletonList(id))));
                movie = array(result.opt("list")).optJSONObject(0);
                if (movie == null && result.has("vod_play_url")) movie = result;
            }
            if (movie == null) { issues.add("noDetails"); return; }
            String raw = movie.optString("vod_play_url", "");
            if (raw.isEmpty()) { issues.add("noEpisodes"); return; }
            String[] values = raw.split("\\$\\$\\$",9);
            String[] flags = movie.optString("vod_play_from","").split("\\$\\$\\$",9);
            Map<String, JSONObject> out = new LinkedHashMap<>();
            Set<String> tried = new HashSet<>();
            for (int j=0; j<Math.min(6,values.length) && out.size()<2 && active(); j++) {
                String flag = j<flags.length ? flags[j] : "";
                for (String ep : values[j].split("#",4)) {
                    String v = ep.substring(ep.indexOf('$')+1).trim();
                    if (v.isEmpty() || !tried.add(flag+"\n"+v)) continue;
                    play(flag, v, out);
                    break;
                }
            }
            if (!out.isEmpty()) {
                JSONArray choices = new JSONArray();
                for (Map.Entry<String, JSONObject> c : out.entrySet())
                    choices.put(new JSONObject().put("url",c.getKey()).put("headers",c.getValue()));
                examples.put(choices);
            }
        }

        private void visit(JSONObject result, int limit) throws Exception {
            JSONArray rows = array(result.opt("list"));
            int initial = seen.size();
            for (int i=0; i<Math.min(30,rows.length()) && active() && seen.size()-initial<limit; i++) {
                JSONObject entry = rows.optJSONObject(i);
                if (entry == null) continue;
                try { title(entry); } catch (Throwable e) { note(e); }
                detailCount = seen.size();
            }
        }

        JSONObject explore() throws Exception {
            JSONObject home = read(() -> spider.homeContent(false));
            visit(home, 4);
            if (active()) visit(read(spider::homeVideoContent), 4);
            if (active() && home.optJSONArray("class")==null && seen.isEmpty()) {
                home = read(() -> spider.homeContent(true)); visit(home, 3);
            }
            JSONArray types = array(home.opt("class"));
            for (int i=0; i<Math.min(3,types.length()) && active(); i++) {
                JSONObject type = types.optJSONObject(i);
                if (type == null) continue;
                String category = type.optString("type_id", "");
                if (category.isEmpty()) continue;
                visit(read(() -> spider.categoryContent(category,"1",false,new HashMap<>())), 3);
            }
            if (active() && seen.isEmpty() && types.length()>0) {
                JSONObject withFilters = read(() -> spider.homeContent(true));
                JSONObject filters = withFilters.optJSONObject("filters");
                JSONObject first = types.optJSONObject(0);
                String id = first == null ? "" : first.optString("type_id","");
                HashMap<String,String> defaults = new HashMap<>();
                JSONArray choices = array(filters == null ? null : filters.opt(id));
                for (int i=0; i<Math.min(12,choices.length()); i++) {
                    JSONObject option = choices.optJSONObject(i);
                    if (option == null || !option.has("key")) continue;
                    JSONObject choice = array(option.opt("value")).optJSONObject(0);
                    if (choice != null) defaults.put(option.optString("key"),choice.optString("v",""));
                }
                if (!id.isEmpty()) visit(read(() -> spider.categoryContent(id,"1",true,defaults)),3);
            }
            for (String folder : new ArrayList<>(folders).subList(0,Math.min(2,folders.size()))) {
                if (!active()) break;
                visit(read(() -> spider.categoryContent(folder,"1",false,new HashMap<>())),3);
            }
            if (active() && examples.length()==0) {
                visit(read(() -> spider.searchContent("纪录片",false,"1")),3);
                if (active() && seen.isEmpty()) visit(read(() -> spider.searchContent("电影",false)),3);
            }
            if (examples.length()>0) return new JSONObject().put("examples",examples);
            for (String reason : Arrays.asList("protected","needsParser","localPlayer","nonHttp",
                    "emptyPlayer","noEpisodes","noDetails"))
                if (issues.contains(reason)) return failure(reason);
            if (!folders.isEmpty()) return failure("folderOnly");
            return failure(types.length()>0 ? "emptyCategory" : "noCatalog");
        }
    }
}
