/*
 * argo-fast.c — Zero-dependency native UDS fast client for argo daemon.
 * Eliminates Python interpreter startup + import overhead (~60-180ms -> <1.5ms).
 * Falls back transparently to bin/argo via execv on any error or unsupported subcommand.
 */
#include <errno.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <sys/un.h>
#include <unistd.h>
#ifdef __APPLE__
#include <mach-o/dyld.h>
#endif

static int resolve_self_path(const char *argv0, char out[PATH_MAX]) {
#ifdef __APPLE__
    char raw[PATH_MAX];
    uint32_t sz = (uint32_t)sizeof(raw);
    if (_NSGetExecutablePath(raw, &sz) == 0 && realpath(raw, out)) return 1;
#elif defined(__linux__)
    char raw[PATH_MAX];
    ssize_t n = readlink("/proc/self/exe", raw, sizeof(raw) - 1);
    if (n > 0) { raw[n] = '\0'; if (realpath(raw, out)) return 1; }
#endif
    return realpath(argv0, out) != NULL;
}

static void fallback_exec(const char *self_path, int argc, char **argv) {
    (void)argc;
    char resolved[PATH_MAX];
    char target[PATH_MAX];
    const char *base = resolve_self_path(self_path, resolved) ? resolved : self_path;
    const char *slash = strrchr(base, '/');
    if (slash) {
        size_t dlen = (size_t)(slash - base);
        if (dlen + 6 < sizeof(target)) {
            memcpy(target, base, dlen);
            memcpy(target + dlen, "/argo", 6);
            argv[0] = target;
            execv(target, argv);
        }
    }
    _exit(127);
}

/* Minimal SHA-1 (first 6 bytes -> 12 hex chars) matching bin/argo _tree_tag() */
#define ROL(x,n) (((x)<<(n))|((x)>>(32-(n))))

static void sha1_tag12(const char *s, char out[13]) {
    unsigned int h0=0x67452301, h1=0xEFCDAB89, h2=0x98BADCFE, h3=0x10325476, h4=0xC3D2E1F0;
    size_t len = strlen(s);
    size_t total = ((len + 9 + 63) / 64) * 64;
    unsigned char *buf = calloc(1, total);
    if (!buf) { out[0] = 0; return; }
    memcpy(buf, s, len);
    buf[len] = 0x80;
    unsigned long long bits = (unsigned long long)len * 8ULL;
    for (int i = 0; i < 8; i++) buf[total - 1 - i] = (unsigned char)(bits >> (8 * i));
    for (size_t off = 0; off < total; off += 64) {
        unsigned int w[80];
        for (int i = 0; i < 16; i++)
            w[i] = ((unsigned int)buf[off+i*4]<<24)|((unsigned int)buf[off+i*4+1]<<16)|((unsigned int)buf[off+i*4+2]<<8)|buf[off+i*4+3];
        for (int i = 16; i < 80; i++)
            w[i] = ROL(w[i-3] ^ w[i-8] ^ w[i-14] ^ w[i-16], 1);
        unsigned int a=h0, b=h1, c=h2, d=h3, e=h4;
        for (int i = 0; i < 80; i++) {
            unsigned int f, k;
            if (i < 20)      { f = (b & c) | ((~b) & d); k = 0x5A827999; }
            else if (i < 40) { f = b ^ c ^ d;            k = 0x6ED9EBA1; }
            else if (i < 60) { f = (b & c) | (b & d) | (c & d); k = 0x8F1BBCDC; }
            else             { f = b ^ c ^ d;            k = 0xCA62C1D6; }
            unsigned int temp = ROL(a, 5) + f + e + k + w[i];
            e = d; d = c; c = ROL(b, 30); b = a; a = temp;
        }
        h0 += a; h1 += b; h2 += c; h3 += d; h4 += e;
    }
    free(buf);
    snprintf(out, 13, "%08x%04x", h0, (h1 >> 16) & 0xffff);
}

typedef struct { char *data; size_t len, cap; } Str;
static void str_add(Str *b, const char *s, size_t n) {
    if (b->len + n + 1 > b->cap) {
        size_t nc = b->cap ? b->cap * 2 : 4096;
        while (nc < b->len + n + 1) nc *= 2;
        b->data = realloc(b->data, nc);
        b->cap = nc;
    }
    memcpy(b->data + b->len, s, n);
    b->len += n;
    b->data[b->len] = '\0';
}
static void str_adds(Str *b, const char *s) { str_add(b, s, strlen(s)); }
static void str_json(Str *b, const char *s) {
    str_add(b, "\"", 1);
    for (const unsigned char *p = (const unsigned char *)s; *p; p++) {
        if (*p == '"') str_adds(b, "\\\"");
        else if (*p == '\\') str_adds(b, "\\\\");
        else if (*p == '\n') str_adds(b, "\\n");
        else if (*p == '\r') str_adds(b, "\\r");
        else if (*p == '\t') str_adds(b, "\\t");
        else if (*p < 0x20) { char esc[7]; snprintf(esc, sizeof(esc), "\\u%04x", *p); str_adds(b, esc); }
        else str_add(b, (const char *)p, 1);
    }
    str_add(b, "\"", 1);
}

/* Find top-level JSON object key value start (skips string contents & nested objects) */
static const char *find_top_level_key(const char *json, const char *key) {
    size_t klen = strlen(key);
    const char *p = json;
    int depth = 0;
    while (*p) {
        if (*p == '{' || *p == '[') { depth++; p++; continue; }
        if (*p == '}' || *p == ']') { depth--; p++; continue; }
        if (*p == '"') {
            const char *ks = p + 1;
            p++;
            while (*p && *p != '"') {
                if (*p == '\\' && p[1]) p += 2;
                else p++;
            }
            if (!*p) return NULL;
            size_t len = (size_t)(p - ks);
            p++;
            if (depth == 1 && len == klen && memcmp(ks, key, klen) == 0) {
                const char *q = p;
                while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
                if (*q == ':') {
                    q++;
                    while (*q == ' ' || *q == '\t' || *q == '\r' || *q == '\n') q++;
                    return q;
                }
            }
            continue;
        }
        p++;
    }
    return NULL;
}

/* Extract JSON string field value into newly allocated unescaped buffer */
static char *extract_json_str(const char *json, const char *key, size_t *out_len) {
    const char *p = find_top_level_key(json, key);
    if (!p || *p != '"') return NULL;
    p++;
    Str out = {0};
    while (*p && *p != '"') {
        if (*p == '\\' && p[1]) {
            p++;
            if (*p == 'n') str_add(&out, "\n", 1);
            else if (*p == 'r') str_add(&out, "\r", 1);
            else if (*p == 't') str_add(&out, "\t", 1);
            else if (*p == '"' || *p == '\\' || *p == '/') str_add(&out, p, 1);
            else if (*p == 'u' && p[1] && p[2] && p[3] && p[4]) {
                char hex[5] = {p[1], p[2], p[3], p[4], 0};
                unsigned int cp = (unsigned int)strtoul(hex, NULL, 16);
                p += 4;
                if (cp >= 0xD800 && cp <= 0xDBFF && p[1] == '\\' && p[2] == 'u' &&
                    p[3] && p[4] && p[5] && p[6]) {
                    char hex2[5] = {p[3], p[4], p[5], p[6], 0};
                    unsigned int cp2 = (unsigned int)strtoul(hex2, NULL, 16);
                    if (cp2 >= 0xDC00 && cp2 <= 0xDFFF) {
                        cp = 0x10000 + ((cp - 0xD800) << 10) + (cp2 - 0xDC00);
                        p += 6;
                    }
                }
                if (cp < 0x80) { char c = (char)cp; str_add(&out, &c, 1); }
                else if (cp < 0x800) {
                    char u[2] = {(char)(0xC0|(cp>>6)), (char)(0x80|(cp&0x3F))};
                    str_add(&out, u, 2);
                } else if (cp < 0x10000) {
                    char u[3] = {(char)(0xE0|(cp>>12)), (char)(0x80|((cp>>6)&0x3F)), (char)(0x80|(cp&0x3F))};
                    str_add(&out, u, 3);
                } else {
                    char u[4] = {(char)(0xF0|(cp>>18)), (char)(0x80|((cp>>12)&0x3F)), (char)(0x80|((cp>>6)&0x3F)), (char)(0x80|(cp&0x3F))};
                    str_add(&out, u, 4);
                }
            } else str_add(&out, p, 1);
        } else {
            str_add(&out, p, 1);
        }
        p++;
    }
    if (out_len) *out_len = out.len;
    return out.data;
}

/* 与 bin/argo _daemon_env 同一挑选：ARGO_*、UNIFIED_SEARCH_*、标准代理、密钥后缀。 */
static int env_key_kept(const char *k, size_t n) {
    if (n >= 5 && memcmp(k, "ARGO_", 5) == 0) return 1;
    if (n >= 15 && memcmp(k, "UNIFIED_SEARCH_", 15) == 0) return 1;
    static const char *proxies[] = {
        "HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY",
        "http_proxy", "https_proxy", "all_proxy", "no_proxy",
    };
    for (size_t i = 0; i < sizeof(proxies) / sizeof(proxies[0]); i++) {
        size_t pl = strlen(proxies[i]);
        if (n == pl && memcmp(k, proxies[i], n) == 0) return 1;
    }
    static const char *suffixes[] = {"_KEY", "_TOKEN", "_SECRET", "_PASSWORD", "_APIKEY"};
    for (size_t i = 0; i < sizeof(suffixes) / sizeof(suffixes[0]); i++) {
        size_t sl = strlen(suffixes[i]);
        if (n >= sl && memcmp(k + n - sl, suffixes[i], sl) == 0) return 1;
    }
    return 0;
}

extern char **environ;

int main(int argc, char **argv) {
    if (argc < 2) fallback_exec(argv[0], argc, argv);
    const char *no_d = getenv("ARGO_NO_DAEMON");
    if (no_d && (strcmp(no_d,"1")==0 || strcmp(no_d,"true")==0 || strcmp(no_d,"yes")==0))
        fallback_exec(argv[0], argc, argv);

    const char *sub = argv[1];
    int default_json = 0;
    const char *prepend_arg = NULL;
    if (strcmp(sub, "list-engines") == 0 || strcmp(sub, "--list-engines") == 0) {
        sub = "search";
        prepend_arg = "--list-engines";
        default_json = 1;
    } else if (strcmp(sub, "search") == 0 || strcmp(sub, "clarify") == 0 || strcmp(sub, "stats") == 0 || strcmp(sub, "research") == 0)
        default_json = 1;
    else if (strcmp(sub, "paths") != 0 && strcmp(sub, "doctor") != 0 &&
             strcmp(sub, "budget") != 0 && strcmp(sub, "cite") != 0 &&
             strcmp(sub, "fetch") != 0 && strcmp(sub, "extract") != 0 &&
             strcmp(sub, "preflight") != 0 && strcmp(sub, "seek") != 0 &&
             strcmp(sub, "wide-research") != 0)
        fallback_exec(argv[0], argc, argv);

    int wants_yaml = 0;
    for (int i = 2; i < argc; i++) {
        if (strcmp(argv[i], "-h") == 0 || strcmp(argv[i], "--help") == 0 || strcmp(argv[i], "--schema") == 0)
            fallback_exec(argv[0], argc, argv);
        if (strcmp(argv[i], "--explain") == 0 || strcmp(argv[i], "--yaml") == 0 ||
            strcmp(argv[i], "--format=yaml") == 0 ||
            (strcmp(argv[i], "--format") == 0 && i + 1 < argc && strcmp(argv[i + 1], "yaml") == 0))
            wants_yaml = 1;
    }

    char resolved[PATH_MAX];
    if (!resolve_self_path(argv[0], resolved)) fallback_exec(argv[0], argc, argv);
    /* ARGO_HOME = dirname(dirname(resolved)) */
    char *s1 = strrchr(resolved, '/'); if (!s1) fallback_exec(argv[0], argc, argv); *s1 = 0;
    char *s2 = strrchr(resolved, '/'); if (!s2) fallback_exec(argv[0], argc, argv); *s2 = 0;
    char tag[13];
    sha1_tag12(resolved, tag);

    char ptr_path[PATH_MAX];
    const char *sdir = getenv("ARGO_STATE_DIR");
    if (sdir && *sdir) {
        snprintf(ptr_path, sizeof(ptr_path), "%s/.daemon_sock-%s", sdir, tag);
    } else {
        const char *xdg = getenv("XDG_CACHE_HOME");
        const char *home = getenv("HOME");
        if (xdg && *xdg) snprintf(ptr_path, sizeof(ptr_path), "%s/unified-search/.daemon_sock-%s", xdg, tag);
        else snprintf(ptr_path, sizeof(ptr_path), "%s/.cache/unified-search/.daemon_sock-%s", home ? home : "", tag);
    }

    FILE *fp = fopen(ptr_path, "r");
    if (!fp) fallback_exec(argv[0], argc, argv);
    char sock_path[256] = {0};
    if (!fgets(sock_path, sizeof(sock_path), fp)) { fclose(fp); fallback_exec(argv[0], argc, argv); }
    fclose(fp);
    size_t slen = strlen(sock_path);
    while (slen && (sock_path[slen-1] == '\n' || sock_path[slen-1] == '\r' || sock_path[slen-1] == ' '))
        sock_path[--slen] = 0;
    if (!slen) fallback_exec(argv[0], argc, argv);

    int fd = socket(AF_UNIX, SOCK_STREAM, 0);
    if (fd < 0) fallback_exec(argv[0], argc, argv);
    struct sockaddr_un addr;
    memset(&addr, 0, sizeof(addr));
    addr.sun_family = AF_UNIX;
    strncpy(addr.sun_path, sock_path, sizeof(addr.sun_path) - 1);
    if (connect(fd, (struct sockaddr *)&addr, sizeof(addr)) != 0) {
        close(fd);
        fallback_exec(argv[0], argc, argv);
    }

    Str req = {0};
    str_adds(&req, "{\"op\":\"run\",\"script\":");
    str_json(&req, sub);
    str_adds(&req, ",\"args\":[");
    int first = 1;
    if (default_json && !wants_yaml) {
        str_adds(&req, "\"--json\"");
        first = 0;
    }
    if (prepend_arg) {
        if (!first) str_add(&req, ",", 1);
        str_json(&req, prepend_arg);
        first = 0;
    }
    for (int i = 2; i < argc; i++) {
        if (!first) str_add(&req, ",", 1);
        str_json(&req, argv[i]);
        first = 0;
    }
    char cwd[PATH_MAX];
    if (!getcwd(cwd, sizeof(cwd))) strcpy(cwd, ".");
    str_adds(&req, "],\"cwd\":");
    str_json(&req, cwd);
    str_adds(&req, ",\"env\":{");
    /* 与 bin/argo _daemon_env 同口径：超 32KB 整包丢弃（空对象），不发送截断子集。
       标准代理变量要带上，否则快路径在需要代理的网络里会空转到超时。 */
    size_t env_mark = req.len;
    size_t env_bytes = 0;
    int env_too_big = 0;
    int efirst = 1;
    for (char **ep = environ; ep && *ep; ep++) {
        const char *eq0 = strchr(*ep, '=');
        if (!eq0) continue;
        size_t klen0 = (size_t)(eq0 - *ep);
        if (!env_key_kept(*ep, klen0)) continue;
        env_bytes += klen0 + strlen(eq0 + 1);
        if (env_bytes > 32768) { env_too_big = 1; break; }
        if (!efirst) str_add(&req, ",", 1);
        char kbuf[128];
        size_t kl = klen0;
        if (kl >= sizeof(kbuf)) kl = sizeof(kbuf) - 1;
        memcpy(kbuf, *ep, kl); kbuf[kl] = 0;
        str_json(&req, kbuf);
        str_add(&req, ":", 1);
        str_json(&req, eq0 + 1);
        efirst = 0;
    }
    if (env_too_big) {
        req.len = env_mark;
        if (req.data) req.data[req.len] = '\0';
    }
    /* send_timeout 读 ARGO_DAEMON_TIMEOUT（与 py 侧 120+5 同口径），未设默认 125 */
    long tmo = 125;
    {
        const char *te = getenv("ARGO_DAEMON_TIMEOUT");
        if (te && *te) {
            char *endp = NULL;
            long v = strtol(te, &endp, 10);
            if (endp && endp != te && v > 0 && v < 100000) tmo = v + 5;
        }
    }
    struct timeval tv;
    tv.tv_sec = tmo;
    tv.tv_usec = 0;
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    char tbuf[32];
    snprintf(tbuf, sizeof(tbuf), "},\"send_timeout\":%ld}\n", tmo);
    str_adds(&req, tbuf);

    size_t sent = 0;
    while (sent < req.len) {
        ssize_t n = write(fd, req.data + sent, req.len - sent);
        if (n <= 0) { close(fd); free(req.data); fallback_exec(argv[0], argc, argv); }
        sent += (size_t)n;
    }
    free(req.data);

    Str resp = {0};
    char chunk[65536];
    for (;;) {
        ssize_t n = read(fd, chunk, sizeof(chunk));
        if (n <= 0) break;
        str_add(&resp, chunk, (size_t)n);
        if (resp.len > 0 && resp.data[resp.len - 1] == '\n') break;
    }
    close(fd);
    const char *ok_val = resp.data ? find_top_level_key(resp.data, "ok") : NULL;
    if (!ok_val || strncmp(ok_val, "true", 4) != 0) {
        /* daemon returns busy (serial lock held): fall back to the cold path,
           same contract as the Python client (daemon is an accelerator, not a dependency). */
        free(resp.data);
        fallback_exec(argv[0], argc, argv);
    }

    size_t out_len = 0, err_len = 0;
    char *out = extract_json_str(resp.data, "stdout", &out_len);
    char *err = extract_json_str(resp.data, "stderr", &err_len);
    if (out && out_len) (void)fwrite(out, 1, out_len, stdout);
    if (err && err_len) (void)fwrite(err, 1, err_len, stderr);
    int code = 0;
    const char *ec = find_top_level_key(resp.data, "exit_code");
    if (ec) code = atoi(ec);
    free(out); free(err); free(resp.data);
    return code;
}
