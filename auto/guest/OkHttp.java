package com.github.catvod.net;

import okhttp3.OkHttpClient;
import okhttp3.Dns;
import java.util.concurrent.TimeUnit;

/** Network client provided by the test application for the CatVod SDK. */
public final class OkHttp {
    private static final OkHttpClient CLIENT = new OkHttpClient.Builder()
        .connectTimeout(6, TimeUnit.SECONDS).readTimeout(8, TimeUnit.SECONDS)
        .callTimeout(12, TimeUnit.SECONDS).build();
    public static OkHttpClient client() { return CLIENT; }
    public static Dns dns() { return Dns.SYSTEM; }
}
