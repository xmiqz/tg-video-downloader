package org.tvd.client;

import java.net.URI;
import java.util.Locale;
import java.util.regex.Pattern;

/** One approved HTTPS origin. Pairing is local and contains no login material. */
final class ServerOrigin {
    private static final Pattern VERSION = Pattern.compile(
        "v?3\\.2\\.\\d+(?:-[A-Za-z0-9]+(?:[.-][A-Za-z0-9]+)*)?(?:\\+[A-Za-z0-9.-]+)?");
    final String address;

    private ServerOrigin(String value) {
        address = value;
    }

    static ServerOrigin parse(String text) {
        if (text == null || text.length() > 512) throw new IllegalArgumentException();
        URI url = URI.create(text.trim());
        if (!("".equals(url.getRawPath()) || "/".equals(url.getRawPath()))
                || url.getRawQuery() != null || url.getRawFragment() != null) {
            throw new IllegalArgumentException();
        }
        return new ServerOrigin(origin(url));
    }

    private static String origin(URI url) {
        String host = url.getHost();
        int port = url.getPort();
        if (!"https".equalsIgnoreCase(url.getScheme()) || host == null
                || host.length() > 253 || host.endsWith(".") || host.contains("%")
                || url.getRawUserInfo() != null || port == 0 || port > 65535) {
            throw new IllegalArgumentException();
        }
        String authority = host + (port == -1 ? "" : ":" + port);
        if (!authority.equalsIgnoreCase(url.getRawAuthority())) throw new IllegalArgumentException();
        // Reject legacy octal, hexadecimal and short numeric IPv4 spellings:
        // platform networking and Chromium can interpret them differently.
        if (host.matches("(?i)(?:0x[0-9a-f]+|[0-9]+)(?:\\.(?:0x[0-9a-f]+|[0-9]+))*")) {
            String[] parts = host.split("\\.");
            if (parts.length != 4) throw new IllegalArgumentException();
            for (String part : parts) {
                if (!part.matches("0|[1-9][0-9]{0,2}") || Integer.parseInt(part) > 255) {
                    throw new IllegalArgumentException();
                }
            }
        }
        return "https://" + host.toLowerCase(Locale.ROOT)
                + ((port == -1 || port == 443) ? "" : ":" + port);
    }

    boolean allows(String url) {
        try {
            return url != null && address.equals(origin(URI.create(url)));
        } catch (IllegalArgumentException invalid) {
            return false;
        }
    }

    static boolean supports(String version) {
        return version != null && version.length() <= 80 && VERSION.matcher(version).matches();
    }
}
