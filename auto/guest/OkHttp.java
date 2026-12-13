package com.github.catvod.net;

import okhttp3.OkHttpClient;
import java.util.concurrent.TimeUnit;

/** Network client provided by the test application for the CatVod SDK. */
public final class OkHttp {
    private static final OkDns DNS = new OkDns();
    private static final OkHttpClient CLIENT = new OkHttpClient.Builder()
        .dns(DNS)
        .connectTimeout(6, TimeUnit.SECONDS).readTimeout(8, TimeUnit.SECONDS)
        .callTimeout(12, TimeUnit.SECONDS).build();
    public static OkHttpClient client() { return CLIENT; }
    public static OkDns dns() { return DNS; }
    public static OkHttpClient.Builder noRedirectBuilder(OkHttpClient.Builder builder) {
        return builder.followRedirects(false).followSslRedirects(false);
    }
}
