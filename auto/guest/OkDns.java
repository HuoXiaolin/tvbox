package com.github.catvod.net;

import java.net.InetAddress;
import java.net.UnknownHostException;
import java.util.List;
import okhttp3.Dns;

/** The SDK's Spider.safeDns() expects this concrete return type. */
public final class OkDns implements Dns {
    @Override public List<InetAddress> lookup(String host) throws UnknownHostException {
        return Dns.SYSTEM.lookup(host);
    }
}
